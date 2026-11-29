# Wiring and power review

The Nano connections below agree with the supplied flight sketch and Hexstar CanSat manual Rev 1.1, pages 9-10. They describe signal assignments, not confirmation of the fitted boards' voltage tolerance.

| Nano pin | Connection |
| --- | --- |
| D2 | LoRa DIO0 |
| D3 (TX) | GPS RX |
| D4 (RX) | GPS TX |
| D6 | DHT11 data |
| D9 | LoRa RESET |
| D10 | LoRa NSS / CS |
| D11 / D12 / D13 | LoRa MOSI / MISO / SCK |
| A4 / A5 | BMP180 and MPU6050 SDA / SCL |
| VIN | Switched 9 V supply in the base kit |
| GND | Common reference for the interconnected boards |

## Supplied proposal

![Supplied proposed wiring diagram](images/proposed-wiring.png)

This image is preserved as supplied. Its ESP32-CAM, microSD, MLX90640 and Nano-camera UART connections are proposed extensions. Do not treat the diagram's shared supply or missing level converters as verified hardware design.

## Checks required before assembly

1. **Shared 5 V supply:** the base manual describes a 9 V battery feeding Nano VIN. It does not establish spare current or thermal capacity for a camera, Wi-Fi, SD card and thermal sensor. At 9 V input, a linear 5 V regulator dissipates roughly `(9 - 5) * load current` watts. Measure peak demand and regulator temperature, and design a suitably rated regulated supply before adding the imaging load. A 9 V source must not feed a 5 V or 3.3 V pin directly.
2. **Radio power and logic:** a bare Ra-02 is a 3.3 V device. The LoRa library's hardware notes require an external 3.3 V supply capable of at least 120 mA for Nano/SX127x use and level conversion from 5 V logic. The diagram's supply regulator does not level-shift SPI. Verify the fitted PCB's protection for NSS, SCK, MOSI and RESET; do not assume a bare module tolerates Nano outputs.
3. **Sensor breakout differences:** verify the actual GPS, BMP180, MPU6050 and MLX90640 boards, their regulator inputs and their I/O limits. A breakout accepting 5 V power does not necessarily accept 5 V data. Check GPS RX and I2C pull-up voltages; use appropriate level translation where required. Inspect the assembled bus for pull-ups to both rails.
4. **UART proposal:** D1 TX to ESP32 GPIO3 RX needs 5 V-to-3.3 V translation. Confirm the return signal meets the Nano's input thresholds. Nano D0/D1 and ESP32 GPIO1/GPIO3 are also programming/debug serial lines; disconnect or isolate the cross-link for uploads to avoid contention. The current sketches do not implement this link, and their serial speeds differ (9600 and 115200).
5. **SD and thermal pins:** the proposed GPIO14/15/2 SD connections correspond to CLK/CMD/D0 in one-bit SDMMC mode. Four-bit mode also uses GPIO4 and GPIO13, conflicting with the proposed MLX90640 SCL/SDA. One-bit mode must be selected explicitly in future firmware, with the actual board's pull-ups and attached circuitry checked. GPIO4 is also tied to the flash LED on common AI-Thinker ESP32-CAM boards. One-bit mode alone does not prove the thermal wiring is usable.
6. **Startup and supply paths:** verify ESP32 boot-strapping pins and SD loading, common ground, decoupling, polarity and USB/external-supply interaction for the exact board revisions. Measure rail droop during simultaneous radio transmission, Wi-Fi capture and SD writes before approving a combined design.
7. **Radio operation:** fit the correct antenna before transmitting. Confirm allowed frequency, radiated power and duty cycle with the event organiser for the operating location. The manual's India-specific discussion is not a Bahrain operating approval. No field range has been established here.

## Source basis

- Hexstar CanSat manual Rev 1.1, pages 9-15 and 19-22: base wiring, supply, telemetry and operation.
- [Arduino Nano datasheet](https://docs.arduino.cc/resources/datasheets/A000005-datasheet.pdf): board power and interfaces; confirm clone differences.
- [Arduino LoRa hardware notes](https://github.com/sandeepmistry/arduino-LoRa#compatible-hardware): 3.3 V radio supply and 5 V logic conversion.
- [Espressif SDMMC pin mapping](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/peripherals/sdmmc_host.html): SD bus pin conflicts.

These are documentation and source checks. No current, temperature, continuity or voltage measurements were performed.
