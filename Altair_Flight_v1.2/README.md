# Altair flight firmware: SD-only camera

- `Altair_Flight_Nano`: flight Nano firmware.
- `Altair_Ground_Station`: ground receiver firmware.
- `Altair_ESP32_CAM`: standalone camera capture to microSD. This build disables Wi-Fi startup.

The ESP records automatically while powered. There is no camera dashboard, live preview, or wireless ZIP download in this build. After the mission, switch the ESP off before removing its microSD card. Copy the latest `MISSION_###` folder to a computer and keep the card originals until the copy is checked.

Upload the ESP sketch for Wi-Fi to turn off on the actual board. This power change has not yet been tested on the PCB. The Nano sketches do not need changing for this camera choice.
