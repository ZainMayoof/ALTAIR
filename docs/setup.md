# Setup and operation

## Nano sketches

Use Arduino IDE with the Arduino AVR Boards package and select Arduino Nano / ATmega328P. Some Nano clones require the old bootloader processor option; match the actual board. Each `.ino` stays in a folder with the same name.

Install the following dependencies:

| Library | Provider / selection |
| --- | --- |
| Adafruit BMP085 Library | Adafruit; used for BMP180 |
| MPU6050 and I2Cdev | Jeff Rowberg's I2Cdevlib Arduino implementations; avoid unrelated libraries with the same header name |
| LoRa | Sandeep Mistry |
| TinyGPSPlus | Mikal Hart (`TinyGPS++.h`) |
| DHT sensor library | Adafruit, with its Adafruit Unified Sensor dependency |
| Wire, SPI, SoftwareSerial | Included with the AVR board package |

See [I2Cdevlib](https://github.com/jrowberg/i2cdevlib/tree/master/Arduino) for the MPU6050 and I2Cdev library directories. Compile with the selected versions and record them with the results; no version combination has been build-verified in this repository update.

1. Inspect [power and logic levels](hardware.md) and attach both radio antennas.
2. Upload `firmware/CANSAT/CANSAT.ino` to the flight Nano.
3. Upload `firmware/GROUND_STATION/GROUND_STATION.ino` to the receiver board after confirming its pin map.
4. Keep the flight board still for the first two seconds after power-up. Inspect USB output at 9600 baud.
5. Check the receiver gets 14-field lines. Compare pressure, temperature and humidity with independent measurements and obtain a fresh outdoor GPS fix.
6. Save a raw receiver log and note the board revision, library versions and power source. Hardware tests must precede flight use.

## Diagnostics

| Sketch | Purpose |
| --- | --- |
| `Dht11` | DHT11 temperature and humidity on D6, 9600 baud |
| `TEST_DHT` | Scans possible DHT pins; use only with isolated test wiring |
| `TEST_IMU` | Prints device ID and uncalibrated motion readings, 9600 baud |
| `TEST_LoRaReceiver` | Human-readable packets and RSSI, 9600 baud |
| `TEST_sensors_wired` | Two-second sensor records, relative altitude and GPS freshness status |

The DHT pin scan actively drives candidate pins. Disconnect other devices from those pins before using it. Diagnostic CSV layouts differ from flight telemetry and should not be sent directly to Mission Control.

## Mission Control

This procedure follows the supplied Mission Control guide Rev 1.0, sections 3, 5 and 9. Use the dashboard address and mission key provided by the team; neither is stored here.

1. Connect the receiver with a USB data cable. If its CH340 port is missing, check the cable, driver and device list.
2. Close Arduino Serial Monitor so the browser can open the port.
3. On the receiver laptop, open the dashboard in Chrome or Edge, sign in and unlock the mission.
4. Choose Connect and select the receiver's serial device. Use View frame to compare the incoming fields with [the packet definition](telemetry.md).
5. Keep that laptop online, awake and connected to power, with the dashboard tab open. The guide describes session termination after roughly ten seconds of connection loss.
6. Record the session code. After the run, disconnect through the dashboard and export CSV/ZIP promptly; the guide states a 14-day retention period.

The guide describes demo data, orientation, RSSI/SNR and camera viewing. These are dashboard features, not proof that this repository supplies all required data or camera firmware. Dashboard access and live compatibility have not been tested here.

## Camera experiment

Use the Espressif Arduino ESP32 board package with an AI-Thinker ESP32-CAM configuration matching the sketch's pin map and fitted board. Camera, WiFi and WebServer headers come from that package. PSRAM is optional in this sketch's allocation choice, but the fallback still needs adequate available memory.

1. Copy `experiments/TEST_ESP/secrets.example.h` to `secrets.h` in the same directory and enter your local Wi-Fi details. `secrets.h` is ignored by Git.
2. Compile and upload `TEST_ESP.ino` using the board's documented programming and power connections. Open serial output at 115200 baud.
3. The sketch joins your existing Wi-Fi network and prints its assigned address. Open that address from a device on the same trusted network for a refreshed QVGA JPEG preview.

This is a local bench preview with no HTTP authentication. It does not create the Hexstar camera access point described in the Mission Control guide, save images to SD, capture MLX90640 data or exchange telemetry with the Nano. `TEST_CAM` is empty; `TEST_PSRAM` only reports memory information. Use a separate device for the vendor camera workflow so the ground laptop keeps its internet link.
