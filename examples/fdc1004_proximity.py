###############################################################################
#
#    Proximity / touch demo for the FDC1004 capacitance sensor breakout board
#
#    Author: Ashwin Whitchurch
#    Copyright (c) 2018-2025 Protocentral Electronics
#
#    A CAPDAC offset nulls out the baseline capacitance of the electrode and wiring
#    so small changes from an approaching hand are easy to see. The sketch picks a
#    CAPDAC step at startup, then flags readings that rise above a threshold. This
#    is the basis of the non-contact proximity and liquid-level projects on our
#    Hackster page.
#
#    Qwiic / I2C connections:
#
#    Board            FDC1004 board
#    -------------    -------------
#    3V3           -> Vin
#    GND           -> GND
#    SDA (GP6*)    -> SDA
#    SCL (GP7*)    -> SCL
#
#    *Pin numbers vary by board. On a Raspberry Pi Pico / Thing Plus RP2040 the
#    Qwiic bus is I2C0 (GP6 SDA / GP7 SCL). On a plain ESP32 try
#    I2C(0, scl=Pin(22), sda=Pin(21)).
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

import time

from machine import I2C, Pin

from protocentral_fdc1004 import FDC1004

CHANNEL = 0
THRESHOLD_PF = 1.0  # how far above baseline counts as "near"; tune for your electrode

# Initialize I2C interface. Change the pins to match your board's Qwiic / I2C bus.
i2c = I2C(0, scl=Pin(7), sda=Pin(6))

print("FDC1004 Proximity / Touch Demo")
print("==============================")

try:
    fdc = FDC1004(i2c)
    print("FDC1004 sensor initialized successfully")
except (OSError, ValueError):
    print("Failed to initialize FDC1004 sensor")
    print("Check wiring and reset the board")
    raise


def pick_capdac(channel):
    """Raise CAPDAC until the live reading drops below the threshold, so the
    electrode reports near zero at rest. CAPDAC step is ~3.125 pF."""
    for capdac in range(0, 32):
        fdc.configure_single(channel, capdac)
        if abs(fdc.read_capacitance(channel)) < THRESHOLD_PF:
            return capdac
    return 31


capdac = pick_capdac(CHANNEL)
print("Using CAPDAC step {} (~{:.1f} pF offset). Move your hand toward the sensor.".format(
    capdac, capdac * 3.125
))
print()
print("Delta(pF)\tStatus")
print("------------------")

while True:
    fdc.configure_single(CHANNEL, capdac)
    delta_pf = fdc.read_capacitance(CHANNEL)
    status = "NEAR" if delta_pf > THRESHOLD_PF else "OK"
    print("{:+.3f}\t\t{}".format(delta_pf, status))
    time.sleep(0.2)
