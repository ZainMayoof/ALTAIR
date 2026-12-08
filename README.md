## Current software

- [Mission Control GUI](Altair_Mission_Control/README.md)
- [Flight v1.2](Altair_Flight_v1.2): Nano, ESP32-CAM and ground station sketches with their accompanying Protocol.h files.
- [Previous Arduino code and setup](https://github.com/ZainMayoof/ALTAIR/tree/legacy) are preserved on `legacy`.

The flight sources are uploaded as supplied. Their existing offline checks currently pass 6/8: the three Protocol.h files differ, and source checks expect disabled RF transmission while the supplied Nano/ground headers enable it. Hardware validation is still required.

The project overview below describes the previous code and hardware setup; consult `legacy` for its referenced sketches.

<p align="center">
  <img src=".github/altair-logo.png" alt="ALTAIR team logo" width="240">
</p>

# ALTAIR

ALTAIR is a CanSat project combining atmospheric telemetry with a planned study of coastal land-cover change and surface-temperature patterns in Bahrain. The current code runs on the Hexstar Arduino Nano platform and sends sensor readings to a LoRa ground station.

## Missions

### Primary mission: atmospheric measurements and telemetry

Measure temperature and pressure during descent and transmit the readings to the ground station. The current sketch also reports barometric altitude, humidity, GPS coordinates, motion and the Nano supply voltage. The intended outcome is a usable record of the descent, supported by sensor checks and a reliable radio link.

### Secondary mission: Bahrain's changing coastline

Investigate how land reclamation has changed land cover in Bahrain Bay, using historical satellite imagery alongside proposed local RGB, thermal and atmospheric observations. Satellite records establish the historical changes; a CanSat descent would provide a short snapshot of present conditions.

The proposed imaging payload includes a visible-light camera, MLX90640 thermal sensor and microSD storage. These appear in the diagrams, but their firmware is not included in this version. Capture, storage, synchronization and thermal calibration remain integration work. A single descent cannot establish that reclamation caused heating, and air temperature, satellite land-surface temperature and apparent infrared target temperature must be interpreted separately.

## Design

### Exploded view

<p align="center">
  <img src="Images/exploded-view.png" alt="ALTAIR exploded view showing the enclosure, three PCB layers, battery and proposed imaging payload" width="560">
</p>

The illustration shows the Nano-based assembly and proposed imaging payload. It is a design view, not evidence of completed integration. CAD and STL files will be added later.

### Wiring diagram

![ALTAIR wiring diagram, including proposed imaging and thermal connections](Images/wiring-diagram.png)

The imaging connections and shared power supply are proposals. Review the power and interface notes below before using this diagram for assembly.

### Nano pin assignments

| Nano pin | Connected device / signal |
| --- | --- |
| D2 | LoRa DIO0 |
| D3, software TX | GPS RX |
| D4, software RX | GPS TX |
| D6 | DHT11 data |
| D9 | LoRa RESET |
| D10 | LoRa NSS / chip select |
| D11 | LoRa MOSI |
| D12 | LoRa MISO |
| D13 | LoRa SCK |
| A4 | BMP180 and MPU6050 SDA |
| A5 | BMP180 and MPU6050 SCL |
| VIN | Switched 9 V input in the base kit |
| GND | Common ground |

The flight sketch selects radio pins D10/D9/D2 explicitly. The ground-station sketch uses the LoRa library defaults for those pins; confirm that the receiver PCB matches. D0/D1 are used by USB serial. Their connection to the imaging payload is not implemented.

### Power and interface notes

- The Nano's regulator supplies the base kit from its 9 V battery. Spare capacity for the proposed camera, Wi-Fi, SD and thermal loads has not been established. Measure peak current, rail droop and regulator temperature before approving a shared supply. At 9 V input, a linear 5 V regulator dissipates approximately `(9 - 5) × current` watts.
- A bare Ra-02 uses 3.3 V power and logic. A supply regulator does not convert the Nano's 5 V SPI signals. Check the fitted PCB's level conversion and regulator capacity. The [LoRa library hardware notes](https://github.com/sandeepmistry/arduino-LoRa#compatible-hardware) call for an external 3.3 V supply capable of at least 120 mA for Nano/SX127x use.
- Check the exact sensor breakout boards, GPS RX tolerance and I2C pull-up voltages. A board accepting 5 V power does not necessarily accept 5 V data. Never connect 9 V directly to a 5 V or 3.3 V pin.
- The proposed Nano TX to ESP32 RX link needs level translation. Both boards' programming serial pins must be isolated from conflicting drivers during uploads. No Nano-camera communication protocol is supplied here.
- The proposed SD pins GPIO14/15/2 correspond to CLK/CMD/D0. Four-bit SDMMC also uses GPIO4 and GPIO13, conflicting with the proposed thermal sensor. Future firmware would need explicit one-bit operation and verification of the board's pull-ups, boot pins and GPIO4 flash-LED circuitry. See [Espressif's SDMMC pin map](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/peripherals/sdmmc_host.html).
- Fit the radio antennas before transmitting. Confirm operating frequency, radiated power and duty cycle with the event organiser. The manual's India-specific radio discussion is not an operating approval for Bahrain.

## Code

| File | Purpose |
| --- | --- |
| [CANSAT.ino](https://github.com/ZainMayoof/ALTAIR/blob/legacy/Code/CANSAT.ino) | Flight sensor readings, startup motion calibration and LoRa telemetry |
| [GROUND_STATION.ino](https://github.com/ZainMayoof/ALTAIR/blob/legacy/Code/GROUND_STATION.ino) | Receives LoRa packets and forwards them unchanged to USB serial |
| [Dht11.ino](https://github.com/ZainMayoof/ALTAIR/blob/legacy/Code/Tests/Dht11.ino) | DHT11 temperature and humidity check on D6 |
| [TEST_IMU.ino](https://github.com/ZainMayoof/ALTAIR/blob/legacy/Code/Tests/TEST_IMU.ino) | MPU device identification and raw motion readings |
| [TEST_LoRaReceiver.ino](https://github.com/ZainMayoof/ALTAIR/blob/legacy/Code/Tests/TEST_LoRaReceiver.ino) | Radio reception check with human-readable output and RSSI |
| [TEST_sensors_wired.ino](https://github.com/ZainMayoof/ALTAIR/blob/legacy/Code/Tests/TEST_sensors_wired.ino) | Direct USB test: connect the CanSat's Nano to a laptop and read all sensors without a ground receiver |

The direct USB test prints a two-second sensor record with relative altitude and GPS freshness status. It does not use LoRa. Its CSV layout differs from flight telemetry. The radio diagnostic adds labels and RSSI, so use `GROUND_STATION.ino` for the dashboard feed.

### Arduino libraries

Select **Arduino Nano / ATmega328P** from the **Arduino AVR Boards** package. Some Nano clones need the **ATmega328P (Old Bootloader)** option; match the fitted board.

| Library | Provider | Used for |
| --- | --- | --- |
| Adafruit BMP085 Library | Adafruit | BMP180 pressure and temperature |
| MPU6050 and I2Cdev | Jeff Rowberg / I2Cdevlib | Motion sensor |
| LoRa | Sandeep Mistry | SX127x radio |
| TinyGPSPlus | Mikal Hart | GPS NMEA decoding; header `TinyGPS++.h` |
| DHT sensor library | Adafruit | DHT11 |
| Adafruit Unified Sensor | Adafruit | DHT library dependency |
| Wire, SPI, SoftwareSerial | Included with Arduino AVR Boards | I2C, SPI and GPS serial |

Install the available libraries through Arduino Library Manager. For MPU6050 and I2Cdev, use the corresponding Arduino library directories in [Jeff Rowberg's I2Cdevlib](https://github.com/jrowberg/i2cdevlib/tree/master/Arduino); avoid unrelated libraries with the same header names. Record the versions used for each build. A tested version combination has not yet been recorded.

### Upload and operate

1. Download the sketch you need. The repository keeps files flat for browsing, but Arduino requires each sketch in its own matching folder: for example, `CANSAT/CANSAT.ino`. Place each test in its own matching folder too. Do not compile the whole `Code` or `Tests` directory as one sketch, because Arduino combines `.ino` files in a sketch folder.
2. Select the Nano board, processor and port, then compile. Upload `CANSAT.ino` to the flight board and `GROUND_STATION.ino` to the receiver separately.
3. Fit both antennas and check wiring and supply rails. Keep the CanSat still for the first two seconds after power-up while the motion sensor calibrates.
4. Open the relevant serial port at **9600 baud**. For a bench check without a receiver, upload `TEST_sensors_wired.ino` to the CanSat and read its USB output directly.
5. For a radio check, restore `CANSAT.ino` and confirm 14-field records at the ground station. Obtain an outdoor GPS fix and compare sensor readings against references before flight.

### Mission Control

Connect the ground station with a USB data cable, close Arduino Serial Monitor, then open the team's Hexstar dashboard in Chrome or Edge. Sign in, enter the team's mission key and select the receiver's CH340 serial port. Use **View frame** to inspect a packet. The dashboard address and access credentials are not stored here.

Keep the receiver laptop online and awake with the dashboard tab open. The supplied Mission Control guide describes session termination after roughly ten seconds of connection loss and a 14-day retention period. Record the session code and export CSV/ZIP promptly after the run. Live dashboard compatibility has not been verified in this repository update.

## Telemetry

The ground receiver forwards a comma-separated packet at 9600 baud:

| Field | Value | Units |
| --- | --- | --- |
| 1 | BMP180 temperature | degrees C |
| 2 | Pressure | hPa |
| 3 | Barometric altitude | m |
| 4-6 | Gyroscope X, Y, Z | degrees/s |
| 7-9 | Acceleration X, Y, Z | g |
| 10-11 | Latitude, longitude | decimal degrees |
| 12 | DHT11 humidity | % RH |
| 13 | Nano supply rail | V |
| 14 | CanSat ID | fixed value `9` |

The flight board's USB stream contains fields 1-13 and a startup message; the ID is appended only over LoRa. Coordinates have six decimal places, the other measured fields have two.

- GPS starts at zero, then holds its last valid position without a freshness flag. A plausible coordinate does not prove a current fix.
- Missing BMP or DHT data can appear as `nan`. An unavailable IMU leaves motion at zero, indistinguishable from rest in this packet.
- Startup calibration subtracts all six IMU offsets. Acceleration approaches zero in the calibration pose; this is not orientation-independent gravity compensation. The guide's raw 1 g at rest description does not apply to this processed flight output. The code accepts IDs 0x68 and 0x70; that alone does not prove driver compatibility.
- Altitude uses the standard sea-level pressure reference. Record the launch-site reading and subtract it for relative height. The direct USB diagnostic calculates its own relative altitude instead.
- Supply voltage estimates the Nano rail from an assumed internal reference. It is not the 9 V battery terminal voltage or a calibrated battery charge percentage.
- Sampling is nominally once per second; sensor reads and blocking transmission affect timing. There is no packet timestamp, sequence number or command parser. Ground firmware does not append RSSI/SNR despite those displays appearing in the dashboard guide.

The sketches explicitly set **433 MHz**. Other settings rely on the installed LoRa library defaults, described in the kit manual as SF7, 125 kHz bandwidth, coding rate 4/5, sync word 0x12, explicit headers, eight-symbol preamble, CRC off and 17 dBm transmit power. Verify matching settings at both ends and the permitted settings for the event.

## Bahrain research context and datasets

The planned analysis focuses on Bahrain Bay: compare historical land and water boundaries, estimate reclamation within a fixed study area, and examine current surface conditions. The [Amwaj Islands study, *Impact of urban heat islands on the thermal comfort and cooling energy demand of artificial islands*](https://www.sciencedirect.com/science/article/abs/pii/S2210670715300202), provides related Bahrain research context. Amwaj is a separate case study, not an ALTAIR measurement site or proof of conditions in Bahrain Bay.

| Source | Planned role | Interpretation |
| --- | --- | --- |
| [Landsat Collection 2](https://www.usgs.gov/landsat-missions/landsat-collection-2) and [surface temperature](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-temperature) | Historical land-cover comparison and surface-temperature context | Check cloud/quality masks and comparable dates; surface temperature is not ambient air temperature |
| [Copernicus Sentinel-2](https://sentiwiki.copernicus.eu/web/s2-mission) | Optical detail for land/water and surface-cover mapping | Optical multispectral observations, not a thermal temperature sensor |
| [NASA POWER](https://power.larc.nasa.gov/) | Regional meteorological and solar context | Regional context does not replace local ground or CanSat measurements |
| ALTAIR telemetry and proposed imagery | Local observations during a descent | No collected dataset or validated imaging output is included in this repository |

These are candidate sources, not a claim that data have already been downloaded or analysed. Record scene IDs, acquisition dates, coverage, processing choices and source attribution when assembling the study. Compare like-for-like conditions and report classification accuracy and measurement limitations.

## Current status

The Nano telemetry code, ground receiver and four checks are included. Their source has been reviewed against the supplied manuals. Test sketches are tools, not evidence that hardware tests have passed. No bench logs or flight results were supplied, and compilation, uploads, radio range and live dashboard operation have not been verified here.

The imaging and thermal payload remains proposed. ESP32 firmware is intentionally excluded from this version. CAD/STL files and measured results will be added when ready.

## Team

- Abdulaziz Alhamad
- Hamza Alkhaldi
- Hana Wahban
- Maryam AlBonni
- Zain Mayoof

### Supervision

Dr. Shazali Osman

### Acknowledgements

We thank Dr. Herbert Azuela for his assistance with aspects of the project.

## Manual references

- **Hexstar CanSat: Datasheet, User Manual and Integration Guide**, Rev 1.1, 25 October 2026. Pages 9-16 cover the pin map, supply, sensors and telemetry; pages 17-25 cover operation and reference firmware.
- **CanSat Mission Control: Dashboard User Guide**, Rev 1.0, 26 October 2026. Covers the browser connection, live data, session exports and retention.

The team-supplied manuals were checked against the actual sketches. The manuals and external dashboard are not redistributed here. The current code's behavior takes precedence where descriptions differ.
