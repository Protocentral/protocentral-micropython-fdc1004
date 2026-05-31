# SPDX-License-Identifier: MIT
#
# Unit tests for the FDC1004 MicroPython driver, run on desktop CPython with a mocked
# I2C bus (no hardware). Run with: python -m unittest discover tests

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from protocentral_fdc1004 import FDC1004  # noqa: E402

# Register addresses mirrored here so the tests are independent of the driver's
# private constants.
REG_MEAS_MSB = (0x00, 0x02, 0x04, 0x06)
REG_MEAS_LSB = (0x01, 0x03, 0x05, 0x07)
REG_CONF_MEAS = (0x08, 0x09, 0x0A, 0x0B)
REG_FDC_CONF = 0x0C
REG_DEVICE_ID = 0xFF


class FakeI2C:
    """Minimal mock of machine.I2C backed by a dict of 16-bit registers.

    When auto_done is True, writing an enable bit to FDC_CONF immediately sets the
    matching DONE bit, simulating an instant conversion. With auto_done False the
    DONE bit never sets, which exercises the read_capacitance() timeout path.
    """

    def __init__(self, addr=0x50, device_id=0x1004, auto_done=True, fail=False):
        self.addr = addr
        self.auto_done = auto_done
        self.fail = fail
        self.regs = {REG_DEVICE_ID: device_id}
        self.writes = []  # (reg, value) history for assertions

    def scan(self):
        return [self.addr]

    def readfrom_mem(self, addr, reg, nbytes):
        if self.fail:
            raise OSError("simulated bus failure")
        assert addr == self.addr and nbytes == 2
        return struct.pack(">H", self.regs.get(reg, 0))

    def writeto_mem(self, addr, reg, buf):
        if self.fail:
            raise OSError("simulated bus failure")
        assert addr == self.addr
        value = struct.unpack(">H", bytes(buf))[0]
        self.regs[reg] = value
        self.writes.append((reg, value))
        if reg == REG_FDC_CONF and self.auto_done:
            # For each enabled MEAS_{n} (bits 7..4), set its DONE bit (bits 3..0).
            for n in range(4):
                if value & (1 << (7 - n)):
                    self.regs[reg] = self.regs[reg] | (1 << (3 - n))

    # Test helper: load a signed 24-bit raw value into a measurement slot.
    def set_raw(self, slot, raw24):
        raw24 &= 0xFFFFFF
        self.regs[REG_MEAS_MSB[slot]] = (raw24 >> 8) & 0xFFFF
        self.regs[REG_MEAS_LSB[slot]] = (raw24 << 8) & 0xFF00


class DeviceIdTests(unittest.TestCase):
    def test_correct_id_constructs(self):
        FDC1004(FakeI2C(device_id=0x1004))  # should not raise

    def test_wrong_id_raises_value_error(self):
        with self.assertRaises(ValueError):
            FDC1004(FakeI2C(device_id=0x1234))

    def test_bus_error_raises_oserror(self):
        with self.assertRaises(OSError):
            FDC1004(FakeI2C(fail=True))


class ConfigWordTests(unittest.TestCase):
    def setUp(self):
        self.bus = FakeI2C()
        self.fdc = FDC1004(self.bus)

    def test_channel0_no_capdac(self):
        # CHA=0, CHB=0x7 (disabled), CAPDAC=0 -> 0x7 << 10 = 0x1C00
        self.fdc.configure_single(0, 0)
        self.assertEqual(self.bus.regs[REG_CONF_MEAS[0]], 0x1C00)

    def test_channel1_with_capdac(self):
        # CHA=1 (<<13=0x2000), CHB=0x4 (<<10=0x1000), CAPDAC=5 (<<5=0xA0) -> 0x30A0
        self.fdc.configure_single(1, 5)
        self.assertEqual(self.bus.regs[REG_CONF_MEAS[1]], 0x30A0)

    def test_invalid_channel(self):
        with self.assertRaises(ValueError):
            self.fdc.configure_single(4, 0)

    def test_invalid_capdac(self):
        with self.assertRaises(ValueError):
            self.fdc.configure_single(0, 32)


class TriggerTests(unittest.TestCase):
    def setUp(self):
        self.bus = FakeI2C(auto_done=False)
        self.fdc = FDC1004(self.bus)

    def test_trigger_word(self):
        # rate=RATE_400_SPS (3) <<10 = 0x0C00, enable MEAS_1 (channel 0) = 1<<7 = 0x80
        self.fdc.trigger_single(0, FDC1004.RATE_400_SPS)
        self.assertEqual(self.bus.regs[REG_FDC_CONF], 0x0C80)

    def test_enable_bit_per_channel(self):
        self.fdc.trigger_single(3, FDC1004.RATE_100_SPS)
        # rate 1 <<10 = 0x400, enable MEAS_4 (channel 3) = 1<<4 = 0x10
        self.assertEqual(self.bus.regs[REG_FDC_CONF], 0x0410)


class ConversionTests(unittest.TestCase):
    def setUp(self):
        self.bus = FakeI2C()
        self.fdc = FDC1004(self.bus)

    def test_one_picofarad(self):
        # raw24 = 2**19 -> exactly 1.0 pF, no CAPDAC
        self.bus.set_raw(0, 1 << 19)
        self.fdc.configure_single(0, 0)
        self.assertAlmostEqual(self.fdc.read_capacitance(0), 1.0, places=6)

    def test_zero(self):
        self.bus.set_raw(0, 0)
        self.fdc.configure_single(0, 0)
        self.assertAlmostEqual(self.fdc.read_capacitance(0), 0.0, places=6)

    def test_negative_raw(self):
        # raw24 = -(2**19) -> -1.0 pF (sign extension)
        self.bus.set_raw(0, -(1 << 19))
        self.fdc.configure_single(0, 0)
        self.assertAlmostEqual(self.fdc.read_capacitance(0), -1.0, places=6)
        self.assertEqual(self.fdc.read_raw(0), -(1 << 19))

    def test_capdac_offset_added(self):
        # raw24 = 2**19 (1.0 pF) + CAPDAC 4 (4 * 3.125 = 12.5 pF) -> 13.5 pF
        self.bus.set_raw(0, 1 << 19)
        self.fdc.configure_single(0, 4)
        self.assertAlmostEqual(self.fdc.read_capacitance(0), 13.5, places=6)

    def test_read_all_returns_four(self):
        for slot in range(4):
            self.bus.set_raw(slot, 1 << 19)
        result = self.fdc.read_all()
        self.assertEqual(len(result), 4)
        for value in result:
            self.assertAlmostEqual(value, 1.0, places=6)


class TimeoutTests(unittest.TestCase):
    def test_never_done_raises(self):
        bus = FakeI2C(auto_done=False)
        fdc = FDC1004(bus)
        fdc.configure_single(0, 0)
        with self.assertRaises(OSError):
            fdc.read_capacitance(0)


class StubTests(unittest.TestCase):
    def setUp(self):
        self.fdc = FDC1004(FakeI2C())

    def test_offset_calibration_not_implemented(self):
        with self.assertRaises(NotImplementedError):
            self.fdc.set_offset_calibration(0, 0)

    def test_gain_calibration_not_implemented(self):
        with self.assertRaises(NotImplementedError):
            self.fdc.set_gain_calibration(0, 0)


class ResetTests(unittest.TestCase):
    def test_reset_sets_rst_bit_and_clears_capdac(self):
        bus = FakeI2C()
        fdc = FDC1004(bus)
        fdc.configure_single(0, 7)
        fdc.reset()
        self.assertEqual(bus.regs[REG_FDC_CONF], 1 << 15)
        # CAPDAC cache cleared: a subsequent read adds no offset.
        bus.set_raw(0, 0)
        fdc.configure_single(0, 0)
        self.assertAlmostEqual(fdc.read_capacitance(0), 0.0, places=6)


if __name__ == "__main__":
    unittest.main()
