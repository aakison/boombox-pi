import time

import smbus

from oled_display import (
    CONTROL_COMMAND,
    CONTROL_DATA,
    I2C_ADDRESS,
    I2C_BUS,
    MAX_I2C_BLOCK,
    PAGES,
    WIDTH,
    _build_init_sequence,
)


def _clear_display(bus):
    bus.write_i2c_block_data(I2C_ADDRESS, CONTROL_COMMAND, [0x21, 0, WIDTH - 1])
    bus.write_i2c_block_data(I2C_ADDRESS, CONTROL_COMMAND, [0x22, 0, PAGES - 1])
    for _ in range((WIDTH * PAGES) // MAX_I2C_BLOCK):
        bus.write_i2c_block_data(
            I2C_ADDRESS, CONTROL_DATA, [0x00] * MAX_I2C_BLOCK
        )


def main():
    bus = smbus.SMBus(I2C_BUS)
    try:
        bus.write_i2c_block_data(
            I2C_ADDRESS, CONTROL_COMMAND, _build_init_sequence(False)
        )
        _clear_display(bus)
        print(
            f"Blinking OLED at 0x{I2C_ADDRESS:02X} on I2C bus {I2C_BUS} "
            "(Ctrl+C to stop)"
        )
        while True:
            bus.write_i2c_block_data(I2C_ADDRESS, CONTROL_COMMAND, [0xAF])
            time.sleep(1)
            bus.write_i2c_block_data(I2C_ADDRESS, CONTROL_COMMAND, [0xAE])
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nDisplay test stopped.")
    finally:
        try:
            bus.write_i2c_block_data(I2C_ADDRESS, CONTROL_COMMAND, [0xAE])
        finally:
            bus.close()


if __name__ == "__main__":
    main()
