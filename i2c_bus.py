import threading

import smbus

I2C_BUS = 1

# Held for the whole of any multi-step bus operation (mux select + write, LED read-modify-write)
# so threads sharing the bus can't interleave in the middle of one. Re-entrant so helpers can nest.
LOCK = threading.RLock()

_bus = None


def get_bus():
    """Return the process-wide SMBus handle for the Pi's main I2C bus, opening it on first use"""
    global _bus
    with LOCK:
        if _bus is None:
            _bus = smbus.SMBus(I2C_BUS)
        return _bus
