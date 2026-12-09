# Altair flight firmware

- `Altair_Flight_Nano/Altair_Flight_Nano.ino`: flight Nano.
- `Altair_Ground_Station/Altair_Ground_Station.ino`: ground receiver for Altair Mission Control at 115200 baud.
- `Altair_ESP32_CAM/Altair_ESP32_CAM.ino`: standalone camera v1.3 with Wi-Fi dashboard and SD recording.

Both Nano `Protocol.h` files use team ID 2 and 433.8 MHz. Upload both Nano sketches for these settings to take effect. The ESP camera uses Wi-Fi independently of LoRa.

Before compiling the ESP sketch, copy `Altair_ESP32_CAM/secrets.example.h` to `Altair_ESP32_CAM/secrets.h`, replace the placeholder with your camera Wi-Fi password, and keep `secrets.h` local. It is ignored by Git. The ESP must be uploaded again only if you want this source change on the board; an already working v1.3 board can continue running its existing firmware.

Bench-test the complete power setup before permanent soldering. Large camera ZIP downloads may fail; the SD card retains the originals.
