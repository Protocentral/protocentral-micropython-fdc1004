###############################################################################
#
#    Simple multi-channel demo for the FDC1004 capacitance sensor breakout board
#
#    Author: Ashwin Whitchurch
#    Copyright (c) 2018-2025 Protocentral Electronics
#
#    This example sequentially measures all 4 channels (CIN1..CIN4) and prints
#    them in a simple tabular format. Unconnected channels read near zero / float.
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

# Initialize I2C interface. Change the pins to match your board's Qwiic / I2C bus.
i2c = I2C(0, scl=Pin(7), sda=Pin(6))

print("FDC1004 Multi-Channel Capacitance Measurement")
print("=============================================")

try:
    fdc = FDC1004(i2c)
    print("FDC1004 sensor initialized successfully")
except (OSError, ValueError):
    print("Failed to initialize FDC1004 sensor")
    print("Check wiring and reset the board")
    raise

# Configure each slot once for a plain single-ended read (CAPDAC = 0).
for channel in range(4):
    fdc.configure_single(channel)

print()
print("Starting multi-channel measurements...")
print("CH0(pF)\tCH1(pF)\tCH2(pF)\tCH3(pF)")
print("----------------------------------------")

while True:
    values = fdc.read_all()
    print("{:.2f}\t{:.2f}\t{:.2f}\t{:.2f}".format(*values))
    time.sleep(0.5)
