# Telemetry

The flight sketch sends comma-separated ASCII values over LoRa. `GROUND_STATION` forwards the payload unchanged and adds a newline. Its serial port runs at 9600 baud.

| Position | Value | Unit / meaning |
| --- | --- | --- |
| 1 | Temperature | BMP180, degrees C |
| 2 | Pressure | BMP180, hPa |
| 3 | Altitude | BMP180, metres using the library's standard sea-level reference |
| 4-6 | Gyroscope X, Y, Z | Degrees/s, startup-offset corrected and filtered |
| 7-9 | Acceleration X, Y, Z | g, startup-offset corrected and filtered |
| 10-11 | Latitude, longitude | Decimal degrees, six decimal places |
| 12 | Humidity | DHT11, percent RH |
| 13 | Supply voltage | Estimated Nano supply rail in volts; not the 9 V battery terminal voltage |
| 14 | CanSat ID | Fixed literal `9`, appended only to LoRa output |

All fields except coordinates and the ID use two decimal places. The flight USB stream has fields 1-13 only, plus a startup message. It is not interchangeable with the ground receiver stream.

## Interpretation

- GPS starts at zero and retains the last valid fix indefinitely. A plausible coordinate is not proof of a fresh fix. There is no timestamp, fix age or validity flag in the packet.
- Failed BMP initialization produces `nan` for its fields; a failed DHT read can also produce `nan`. An unavailable IMU leaves motion at zero, which is indistinguishable from rest in this format.
- All six IMU offsets are averaged at startup. Acceleration therefore approaches zero in the calibration pose, including the gravity component. This is not orientation-independent gravity compensation and is not raw acceleration. The Mission Control guide's approximately 1 g at rest description does not match this flight sketch.
- Motion uses alpha 0.3 filtering and raw-count thresholds of 200 for acceleration and 20 for angular rate. Values are divided by 16384 and 131 respectively, assuming library default ranges of +/-2 g and +/-250 degrees/s.
- The sketch accepts IMU identification values 0x68 and 0x70. Acceptance does not establish that every device with those IDs is compatible with the selected MPU6050 driver.
- Barometric altitude is not automatically zeroed at launch. Record and subtract the launch-site reading. The combined sensor diagnostic instead calculates relative altitude from its first valid pressure reading.
- Supply voltage uses an assumed internal reference and needs calibration against a meter. A dashboard percentage derived from the 5 V rail is not battery state of charge.
- The loop schedules samples at nominal one-second intervals; sensor reads and blocking radio transmission affect timing. Do not copy the manual's approximately 1.2-second timing or duty-cycle estimate as a measurement of this version.
- There is no sequence number, timestamp, acknowledgment or command parser. Ground firmware does not append RSSI or SNR, even though the dashboard guide describes these displays. `TEST_LoRaReceiver` prints RSSI with diagnostic labels and is not a drop-in dashboard CSV feed.

## Radio settings

The sketches explicitly set 433 MHz. Flight and diagnostic receiver select NSS D10, RESET D9 and DIO0 D2; the ground sketch relies on the LoRa library defaults for those pins. The manual describes SF7, 125 kHz bandwidth, coding rate 4/5, sync word 0x12, explicit headers, eight-symbol preamble, CRC off and 17 dBm transmit power as library defaults. Record the installed library version and verify matching settings on both radios. No range or regulatory compliance is established by successful compilation.
