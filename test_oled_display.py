import sys
import time

import smbus

from oled_display import (
    CONTROL_COMMAND,
    CONTROL_DATA,
    HEIGHT,
    I2C_ADDRESS,
    I2C_BUS,
    MAX_I2C_BLOCK,
    PAGES,
    WIDTH,
    _build_init_sequence,
)

BLINK_INTERVAL_S = 0.5
CANDIDATE_ADDRESSES = (0x3C, 0x3D)


def find_display(bus, preferred):
    """Return the first candidate address that acknowledges on the bus, else None"""
    candidates = [preferred] + [a for a in CANDIDATE_ADDRESSES if a != preferred]
    for address in candidates:
        try:
            bus.write_quick(address)
            return address
        except OSError:
            print(f"No ACK from 0x{address:02X}")
    return None


def write_command(bus, address, *commands):
    bus.write_i2c_block_data(address, CONTROL_COMMAND, list(commands))


def fill_screen(bus, address, on):
    """Turn every pixel of the 128x32 frame on or off"""
    write_command(bus, address, 0x21, 0, WIDTH - 1)  # Column address range
    write_command(bus, address, 0x22, 0, PAGES - 1)  # Page address range
    pattern = [0xFF if on else 0x00] * MAX_I2C_BLOCK
    for _ in range(WIDTH * PAGES // MAX_I2C_BLOCK):
        bus.write_i2c_block_data(address, CONTROL_DATA, pattern)


def main():
    preferred = int(sys.argv[1], 0) if len(sys.argv) > 1 else I2C_ADDRESS
    bus = smbus.SMBus(I2C_BUS)
    address = None
    try:
        address = find_display(bus, preferred)
        if address is None:
            print(
                f"No OLED found on I2C bus {I2C_BUS}. Run 'i2cdetect -y {I2C_BUS}' to see what is "
                "present. A display wired to the TCA9548A mux is not visible on the main bus "
                "until its mux channel is selected, so connect it directly to the Pi's SDA/SCL."
            )
            return

        write_command(bus, address, *_build_init_sequence(False))
        print(f"Blinking {WIDTH}x{HEIGHT} OLED at 0x{address:02X} on I2C bus {I2C_BUS} (Ctrl+C to stop)")
        on = True
        while True:
            fill_screen(bus, address, on)
            on = not on
            time.sleep(BLINK_INTERVAL_S)
    except KeyboardInterrupt:
        print("\nDisplay test stopped.")
    finally:
        if address is not None:
            try:
                fill_screen(bus, address, False)
                write_command(bus, address, 0xAE)
            except OSError as e:
                print(f"Could not blank display on exit: {e}")
        bus.close()


if __name__ == "__main__":
    main()
