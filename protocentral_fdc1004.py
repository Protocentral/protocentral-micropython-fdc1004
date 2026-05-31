###############################################################################
#
#    MicroPython library for the FDC1004 capacitance sensor breakout board
#
#    Author: Ashwin Whitchurch
#    Copyright (c) 2018-2025 Protocentral Electronics
#
#    Based on the Arduino library Protocentral_FDC1004. Register map and capacitance
#    math follow the TI FDC1004 datasheet (SNOSCY5). The register addresses and the
#    conversion constants below are the shared source of truth for the sibling
#    CircuitPython and CPython drivers.
#
#    Dependency-free: uses only the MicroPython standard library (machine.I2C is
#    passed in by the caller). Importable under desktop CPython for unit testing.
#
#    This software is licensed under the MIT License(http://opensource.org/licenses/MIT).
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT
#   NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
#   IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
#   WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
#   SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
#
#   For information on how to use, visit https://github.com/Protocentral/protocentral-micropython-fdc1004
#
###############################################################################

try:
    import ustruct as struct
except ImportError:  # desktop CPython
    import struct

try:
    # MicroPython monotonic millisecond clock with wrap-safe diff.
    from time import sleep_ms, ticks_diff, ticks_ms
except ImportError:  # desktop CPython
    import time as _time

    def sleep_ms(ms):
        _time.sleep(ms / 1000)

    def ticks_ms():
        return int(_time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b


# --- Register map (datasheet 7.6) -------------------------------------------------

_REG_MEAS_MSB = (0x00, 0x02, 0x04, 0x06)  # MEAS{n} most-significant word, by slot
_REG_MEAS_LSB = (0x01, 0x03, 0x05, 0x07)  # MEAS{n} least-significant word, by slot
_REG_CONF_MEAS = (0x08, 0x09, 0x0A, 0x0B)  # CONF_MEAS{n}, by slot
_REG_FDC_CONF = 0x0C
_REG_MANUFACTURER_ID = 0xFE
_REG_DEVICE_ID = 0xFF

_MANUFACTURER_ID = 0x5449  # "TI"
_DEVICE_ID = 0x1004

# CONF_MEAS bit layout: [15:13] CHA, [12:10] CHB, [9:5] CAPDAC, [4:0] reserved.
_CONF_CHA_SHIFT = 13
_CONF_CHB_SHIFT = 10
_CONF_CAPDAC_SHIFT = 5
_CHB_CAPDAC = 0x4  # CHB selects the CAPDAC as the negative input
_CHB_DISABLED = 0x7  # CHB disabled (plain single-ended measurement)

# FDC_CONF bit layout: [15] RST, [11:10] RATE, [8] REPEAT,
# [7:4] MEAS_{n} enable, [3:0] MEAS_{n} DONE (read-only).
_FDC_CONF_RATE_SHIFT = 10
_FDC_CONF_RST = 1 << 15

_CAPDAC_MAX = 0x1F  # 31; 3.125 pF/step -> ~96.9 pF max offset

# --- Conversion constants: SHARED SOURCE OF TRUTH (datasheet 8) -------------------
# Capacitance of a single-ended measurement, in picofarads:
#     C_pF = raw24 / 2**19 + CAPDAC * 3.125
# raw24 is the signed 24-bit result (MSB_reg << 8) | (LSB_reg >> 8).
# NOTE: the legacy Arduino library used 457 aF/LSB (of the upper word) and
# 3.028 pF/step, which read ~6.8% low versus the datasheet. These datasheet values
# are authoritative; the CircuitPython and CPython siblings must use them too.
_PF_PER_LSB = 1.0 / (1 << 19)
_CAPDAC_PF_PER_STEP = 3.125

# Default poll timeout for read_capacitance(), in milliseconds. The slowest
# conversion (100 S/s) completes in ~11 ms; 100 ms is a generous margin.
_DONE_TIMEOUT_MS = 100


class FDC1004:
    """Driver for the FDC1004 4-channel capacitance-to-digital converter.

    The caller constructs and passes a ``machine.I2C`` instance; the driver never
    creates the bus itself (board pinouts differ).

        from machine import Pin, I2C
        from protocentral_fdc1004 import FDC1004
        i2c = I2C(0, scl=Pin(7), sda=Pin(6))
        fdc = FDC1004(i2c)
        fdc.configure_single(0)
        print(fdc.read_capacitance(0), "pF")
    """

    RATE_100_SPS = 1
    RATE_200_SPS = 2
    RATE_400_SPS = 3

    def __init__(self, i2c, address=0x50):
        self._i2c = i2c
        self._addr = address
        self._buf = bytearray(2)  # reused for every 16-bit register write
        self._capdac = [0, 0, 0, 0]  # last CAPDAC set per channel, for conversion
        dev_id = self._read16(_REG_DEVICE_ID)
        if dev_id != _DEVICE_ID:
            raise ValueError(
                "FDC1004 not found at 0x{:02X}: device id 0x{:04X} != 0x{:04X}".format(
                    address, dev_id, _DEVICE_ID
                )
            )

    # --- Configuration -----------------------------------------------------------

    def configure_single(self, channel, capdac=0):
        """Configure measurement slot ``channel`` for a single-ended read of CIN(channel).

        ``capdac`` (0-31) subtracts an offset of ``capdac * 3.125`` pF in hardware,
        extending the effective range. The value is remembered so read_capacitance()
        can add it back into the reported picofarads.
        """
        self._check_channel(channel)
        if not 0 <= capdac <= _CAPDAC_MAX:
            raise ValueError("capdac must be 0..31")
        chb = _CHB_CAPDAC if capdac else _CHB_DISABLED
        word = (channel << _CONF_CHA_SHIFT) | (chb << _CONF_CHB_SHIFT) | (
            capdac << _CONF_CAPDAC_SHIFT
        )
        self._write16(_REG_CONF_MEAS[channel], word)
        self._capdac[channel] = capdac

    # --- Triggering & polling ----------------------------------------------------

    def trigger_single(self, channel, rate=RATE_100_SPS):
        """Start one (non-repeating) conversion on measurement slot ``channel``."""
        self._check_channel(channel)
        word = (rate << _FDC_CONF_RATE_SHIFT) | (1 << (7 - channel))
        self._write16(_REG_FDC_CONF, word)

    def measurement_done(self, channel):
        """Return True if slot ``channel`` has a completed, unread measurement."""
        self._check_channel(channel)
        return bool(self._read16(_REG_FDC_CONF) & (1 << (3 - channel)))

    # --- Reading -----------------------------------------------------------------

    def read_raw(self, channel):
        """Return the signed 24-bit raw measurement for slot ``channel``."""
        self._check_channel(channel)
        msb = self._read16(_REG_MEAS_MSB[channel])
        lsb = self._read16(_REG_MEAS_LSB[channel])
        raw = (msb << 8) | (lsb >> 8)
        if raw >= 1 << 23:  # sign-extend 24-bit two's complement
            raw -= 1 << 24
        return raw

    def read_capacitance(self, channel, rate=RATE_100_SPS):
        """Trigger, wait for completion, and return the capacitance in picofarads.

        Raises OSError if the measurement does not complete within the timeout.
        """
        self.trigger_single(channel, rate)
        deadline = ticks_ms()
        while not self.measurement_done(channel):
            if ticks_diff(ticks_ms(), deadline) > _DONE_TIMEOUT_MS:
                raise OSError("FDC1004 measurement timeout on channel {}".format(channel))
            sleep_ms(1)
        return self.read_raw(channel) * _PF_PER_LSB + self._capdac[channel] * _CAPDAC_PF_PER_STEP

    def read_all(self):
        """Read all four channels and return ``[pF, pF, pF, pF]``."""
        result = []
        for channel in range(4):
            self.configure_single(channel, self._capdac[channel])
            result.append(self.read_capacitance(channel))
        return result

    # --- Control -----------------------------------------------------------------

    def reset(self):
        """Issue a software reset and clear cached CAPDAC state."""
        self._write16(_REG_FDC_CONF, _FDC_CONF_RST)
        self._capdac = [0, 0, 0, 0]

    # --- Advanced calibration (out of scope for v1.0; see README) ----------------

    def set_offset_calibration(self, channel, value):
        # TODO: write OFFSET_CAL_CIN{n} registers (0x0D-0x10), CAPDAC fine offset.
        raise NotImplementedError("offset calibration not implemented")

    def set_gain_calibration(self, channel, value):
        # TODO: write GAIN_CAL_CIN{n} registers (0x11-0x14), gain correction factor.
        raise NotImplementedError("gain calibration not implemented")

    # --- I2C helpers -------------------------------------------------------------

    @staticmethod
    def _check_channel(channel):
        if not 0 <= channel <= 3:
            raise ValueError("channel must be 0..3")

    def _read16(self, reg):
        data = self._i2c.readfrom_mem(self._addr, reg, 2)
        return struct.unpack(">H", data)[0]

    def _write16(self, reg, val):
        struct.pack_into(">H", self._buf, 0, val)
        self._i2c.writeto_mem(self._addr, reg, self._buf)
