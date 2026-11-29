#include <SPI.h>
#include <LoRa.h>

void setup() {
  Serial.begin(9600);
  Serial.println("Checking ground station radio...");
  LoRa.setPins(10, 9, 2);  // NSS, RESET, DIO0
  if (!LoRa.begin(433E6)) {
    Serial.println("LoRa startup failed. Check radio power and pin assignments.");
    while (true) {
      delay(1000);
    }
  }
  Serial.println("LoRa radio detected. Waiting for packets at 433 MHz...");
}

void loop() {
  int packetSize = LoRa.parsePacket();
  if (packetSize == 0) {
    return;
  }
  Serial.print("Received: ");
  while (LoRa.available()) {
    Serial.write(LoRa.read());
  }
  Serial.print(" | RSSI: ");
  Serial.print(LoRa.packetRssi());
  Serial.println(" dBm");
}