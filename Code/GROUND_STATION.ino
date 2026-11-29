#include <SPI.h>
#include <LoRa.h>

void setup() {
  Serial.begin(9600);

  if (!LoRa.begin(433E6)) {
    Serial.println(F("Ground LoRa init failed"));
    while (true) {
      delay(1000);
    }
  }
}

void loop() {
  if (LoRa.parsePacket() == 0) {
    return;
  }

  while (LoRa.available()) {
    Serial.write(LoRa.read());
  }
  Serial.println();
}