import asyncio
import subprocess
import threading
import time
import traceback

from PIL import Image, ImageDraw, ImageFont

import i2c_bus
from boombox_function import IBoomboxFunction
from i2c_bus import I2C_BUS

MPD_HOST = "boombox"  # Hostname of the Pi running MPD when run standalone; None means the local MPD
POLL_INTERVAL_S = 1  # How often to poll MPC for the current artist/track

I2C_ADDRESS = 0x3C  # Default for these 0.91" SSD1306 clones; some boards reply on 0x3D instead

MUX_ADDRESS = 0x70  # Default TCA9548A address
MUX_CHANNEL_ARTIST = 0  # Display wired to the mux's SD0/SC0 pair
MUX_CHANNEL_TITLE = 1  # Display wired to the mux's SD1/SC1 pair

CONNECT_ATTEMPTS = 5  # Cold power-up can leave the mux/panels unresponsive for a moment
CONNECT_RETRY_S = 1

WIDTH = 128
HEIGHT = 32
PAGES = HEIGHT // 8  # SSD1306 GDDRAM is addressed in 8-pixel-tall pages

# Change these to try different installed fonts/sizes without touching any drawing code
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
# FONT_PATH = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
FONT_SIZE = 16  # Minimum size; text too wide for one line at this size is wrapped
FONT_SIZE_LARGE = 24  # Largest size tried
FONT_SIZE_STEP = 2

CONTROL_COMMAND = 0x00
CONTROL_DATA = 0x40
MAX_I2C_BLOCK = 32  # smbus write_i2c_block_data payload limit, so writes are sent in chunks

def _build_init_sequence(rotate_180):
    """Standard SSD1306 startup sequence for a 128x32 panel, optionally flipped 180 degrees"""
    segment_remap = 0xA0 if rotate_180 else 0xA1
    com_scan_direction = 0xC0 if rotate_180 else 0xC8
    return [
        0xAE,              # Display off
        0xD5, 0x80,        # Set display clock divide ratio/oscillator frequency
        0xA8, HEIGHT - 1,  # Set multiplex ratio
        0xD3, 0x00,        # Set display offset
        0x40,              # Set display start line = 0
        0x8D, 0x14,        # Enable charge pump
        0x20, 0x00,        # Memory addressing mode = horizontal
        segment_remap,
        com_scan_direction,
        0xDA, 0x02,        # COM pins hardware configuration
        0x81, 0x8F,        # Set contrast
        0xD9, 0xF1,        # Set pre-charge period
        0xDB, 0x40,        # Set VCOMH deselect level
        0xA4,              # Resume to RAM content display
        0xA6,              # Normal (not inverted) display
        0xAF,              # Display on
    ]


class I2CMultiplexer:
    """Thin wrapper around a TCA9548A that selects one downstream channel at a time on a shared bus"""

    def __init__(self, address=MUX_ADDRESS):
        self.bus = i2c_bus.get_bus()
        self.address = address

    def is_connected(self):
        """Return True if the mux itself acknowledges on the main I2C bus"""
        try:
            with i2c_bus.LOCK:
                self.bus.write_quick(self.address)
            return True
        except OSError as e:
            print(f"TCA9548A mux not responding at 0x{self.address:02X}: {e}")
            return False

    def select_channel(self, channel):
        """Enable only the given channel (0-7)

        Always written rather than cached: the mux powers up with every channel off and
        can be reset or re-pointed by another process, so a remembered channel can be stale.
        """
        with i2c_bus.LOCK:
            self.bus.write_byte(self.address, 1 << channel)

    def read_active_channel(self):
        """Read back the mux's channel-select register, for debugging whether a select actually took"""
        try:
            with i2c_bus.LOCK:
                return self.bus.read_byte(self.address)
        except OSError as e:
            print(f"Could not read back mux channel-select register at 0x{self.address:02X}: {e}")
            return None

    def scan_channel(self, channel):
        """Print every address that acks on the given channel, like running i2cdetect on it"""
        found = []
        with i2c_bus.LOCK:
            self.select_channel(channel)
            for addr in range(0x03, 0x78):
                try:
                    self.bus.write_quick(addr)
                    found.append(addr)
                except OSError:
                    pass
        addrs = ", ".join(f"0x{a:02X}" for a in found) if found else "none"
        print(f"Mux channel {channel}: devices found at {addrs}")


class OledDisplay:
    """Driver for a 0.91" 128x32 SSD1306-based I2C OLED module, reached through a TCA9548A mux channel"""

    def __init__(self, mux, channel, address=I2C_ADDRESS, rotate_180=False):
        self.mux = mux
        self.channel = channel
        self.address = address
        self.rotate_180 = rotate_180

    def is_connected(self):
        """Return True if the display acknowledges a write on the I2C bus

        Many cheap SSD1306 clones are write-only slaves that never ack a read,
        so a write_quick probe is used instead of reading a byte back.
        """
        try:
            with i2c_bus.LOCK:
                self.mux.select_channel(self.channel)
                self.mux.bus.write_quick(self.address)
            return True
        except OSError as e:
            print(f"OLED not responding at 0x{self.address:02X} on mux channel {self.channel}: {e}")
            self.mux.scan_channel(self.channel)
            return False

    def _write_command(self, *commands):
        """Send one or more command bytes"""
        with i2c_bus.LOCK:
            self.mux.select_channel(self.channel)
            self.mux.bus.write_i2c_block_data(self.address, CONTROL_COMMAND, list(commands))

    def _write_data(self, data):
        """Send raw pixel data to GDDRAM, chunked to fit the I2C block size limit"""
        for start in range(0, len(data), MAX_I2C_BLOCK):
            chunk = data[start:start + MAX_I2C_BLOCK]
            # Lock per chunk so LED updates on the shared bus aren't starved for a whole frame
            with i2c_bus.LOCK:
                self.mux.select_channel(self.channel)
                self.mux.bus.write_i2c_block_data(self.address, CONTROL_DATA, chunk)

    def init_display(self):
        """Run the SSD1306 startup sequence and blank the screen"""
        self._write_command(*_build_init_sequence(self.rotate_180))
        self.clear()
        print("OLED display initialised")

    def _set_addressing_window(self):
        """Point GDDRAM writes at the full 128x32 frame"""
        self._write_command(0x21, 0, WIDTH - 1)  # Column address range
        self._write_command(0x22, 0, PAGES - 1)  # Page address range

    def fill(self, on):
        """Turn every pixel on the panel on or off, useful as a simple connectivity test"""
        self._set_addressing_window()
        pattern = 0xFF if on else 0x00
        self._write_data([pattern] * (WIDTH * PAGES))

    def clear(self):
        """Turn off every pixel"""
        self.fill(False)

    def draw_text(self, text, offset, font):
        """Render text to the full frame in the given font, wrapping if it is wider than the panel"""
        image = Image.new("L", (WIDTH, HEIGHT), 0)
        draw = ImageDraw.Draw(image)
        lines = _wrap_text(draw, text, font, WIDTH)

        _, top, _, bottom = font.getbbox("Ay")
        line_height = bottom - top - 1  # Tighten slightly so 2 lines fit the 32px panel without clipping descenders
        y = offset
        for line in lines:
            draw.text((0, y), line, fill=255, font=font)
            y += line_height

        bitmap = image.convert("1", dither=Image.NONE)  # Hard threshold - no dithering on a 1-bit panel
        self._set_addressing_window()
        self._write_data(_image_to_gddram(bitmap))

    def set_power(self, on):
        """Turn the display panel on or off without touching GDDRAM contents"""
        self._write_command(0xAF if on else 0xAE)


def _fit_font(texts, font_path=FONT_PATH):
    """Return the largest font at which every text fits on one line, else the FONT_SIZE font"""
    for size in range(FONT_SIZE_LARGE, FONT_SIZE, -FONT_SIZE_STEP):
        font = ImageFont.truetype(font_path, size)
        if all(font.getlength(text) <= WIDTH for text in texts):
            return font
    return ImageFont.truetype(font_path, FONT_SIZE)


def _wrap_text(draw, text, font, max_width):
    """Greedily wrap text into lines that fit max_width pixels, measured with the given font"""
    lines = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _image_to_gddram(image):
    """Pack a 1-bit PIL image into SSD1306 paged GDDRAM byte layout (8 vertical pixels per byte, LSB on top)"""
    pixels = image.load()
    buffer = bytearray(WIDTH * PAGES)
    for page in range(PAGES):
        for x in range(WIDTH):
            byte = 0
            for bit in range(8):
                if pixels[x, page * 8 + bit]:
                    byte |= 1 << bit
            buffer[page * WIDTH + x] = byte
    return list(buffer)


def _get_current_track(mpd_host=MPD_HOST):
    """Query MPD for the currently playing artist and track title via MPC (local MPD if mpd_host is None)"""
    command = ["mpc"]
    if mpd_host:
        command += ["-h", mpd_host]
    command += ["current", "--format", "%artist%\t%title%"]
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        print(f"Error querying MPC (exit {e.returncode}): stdout={e.stdout!r} stderr={e.stderr!r}")
        return "", ""
    except FileNotFoundError:
        print("Error: MPC command not found. Please ensure MPD/MPC is installed.")
        return "", ""

    line = result.stdout.strip()
    if not line:
        return "", "Nothing playing"
    artist, _, title = line.partition("\t")
    return artist, title


class OledNowPlaying(IBoomboxFunction):
    """Polls MPD and shows the artist on one OLED and the track title on the other"""

    def __init__(self, mpd_host=MPD_HOST):
        self.mpd_host = mpd_host
        self._running = False
        self._task = None
        self._mux = None
        self._artist_display = None
        self._title_display = None
        # Serialises whole draw/clear operations, so stop() can't blank the panels mid-frame
        # when a cancelled draw is still finishing on its worker thread
        self._draw_lock = threading.Lock()

    def start(self):
        """Start polling MPD and updating the displays"""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run())

    def stop(self):
        """Stop polling and blank and power off the displays"""
        if not self._running:
            return
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        self._shutdown_displays()

    def is_running(self):
        """Return True if the OLED now-playing display is currently running"""
        return self._running

    def _connect_displays(self):
        """Try CONNECT_ATTEMPTS times, since the mux/panels may not respond yet right after a cold power-up"""
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            if self._connect_displays_once():
                return True
            if not self._running:
                return False
            if attempt < CONNECT_ATTEMPTS:
                print(f"OLED connect attempt {attempt}/{CONNECT_ATTEMPTS} failed, retrying in {CONNECT_RETRY_S}s")
                time.sleep(CONNECT_RETRY_S)
        return False

    def _connect_displays_once(self):
        """Detect the mux and both panels and initialise them, returning False (after logging why) if any are missing"""
        mux = I2CMultiplexer()
        if not mux.is_connected():
            print(f"No TCA9548A mux detected at 0x{MUX_ADDRESS:02X} on bus {I2C_BUS} - check wiring/address")
            return False

        artist_display = OledDisplay(mux, MUX_CHANNEL_ARTIST)
        title_display = OledDisplay(mux, MUX_CHANNEL_TITLE, rotate_180=True)

        displays_ok = True
        for display in (artist_display, title_display):
            if not display.is_connected():
                print(f"No OLED detected on mux channel {display.channel} (address 0x{I2C_ADDRESS:02X}) "
                      "- check wiring/address and try again")
                displays_ok = False
        if not displays_ok:
            return False

        try:
            for display in (artist_display, title_display):
                display.init_display()
        except OSError as e:
            print(f"Error initialising OLED displays: {e}")
            return False
        self._mux = mux
        self._artist_display = artist_display
        self._title_display = title_display
        return True

    def _show(self, artist, title):
        """Draw the given track on the panels, or blank them when nothing is playing"""
        with self._draw_lock:
            if self._artist_display is None:
                return
            if title == "Nothing playing":
                self._artist_display.clear()
                self._title_display.clear()
            else:
                font = _fit_font((artist, title))  # Shared so both panels match
                self._artist_display.draw_text(artist, 3, font)
                self._title_display.draw_text(title, 0, font)

    def _shutdown_displays(self):
        """Blank and power off the panels if they were initialised"""
        with self._draw_lock:
            if self._artist_display is None:
                return
            displays = (self._artist_display, self._title_display)
            self._artist_display = None
            self._title_display = None
            for display in displays:
                try:
                    display.clear()
                    display.set_power(False)
                except OSError as e:
                    print(f"Error shutting down OLED on mux channel {display.channel}: {e}")

    async def _run(self):
        """Poll MPD and redraw only when the artist/title actually changes"""
        try:
            connected = await asyncio.to_thread(self._connect_displays)
        except Exception:
            # Unhandled errors in a task are otherwise only reported at garbage collection, i.e. effectively never
            traceback.print_exc()
            connected = False
        if not self._running:
            # stop() ran while connecting, so it found nothing to shut down
            self._shutdown_displays()
            return
        if not connected:
            print("OLED now-playing disabled: displays not available")
            self._running = False
            return

        print("OLED now-playing started")
        last_track = None
        while self._running:
            track = await asyncio.to_thread(_get_current_track, self.mpd_host)
            if track != last_track and self._running:
                try:
                    await asyncio.to_thread(self._show, *track)
                    last_track = track
                    print(f"OLED now playing: {track!r}")
                except Exception:
                    print("Error updating OLED displays:")
                    traceback.print_exc()
            await asyncio.sleep(POLL_INTERVAL_S)


async def main():
    """Show MPD's now-playing artist and title on the OLEDs until interrupted"""
    oled = OledNowPlaying()
    oled.start()
    try:
        while oled.is_running():
            await asyncio.sleep(1)
    except (KeyboardInterrupt, asyncio.CancelledError):
        # Ctrl+C cancels the running task (raising CancelledError here), not KeyboardInterrupt directly
        print("\nProgram terminated by user.")
    finally:
        oled.stop()

if __name__ == "__main__":
    asyncio.run(main())

