#include <DHT.h>

const uint8_t testPins[] = {6, 5, 7, 8, A0, A1, A2, A3};
const char *const pinNames[] = {"D6", "D5", "D7", "D8", "A0", "A1", "A2", "A3"};
const uint8_t pinCount = sizeof(testPins) / sizeof(testPins[0]);

void setup() {
  Serial.begin(9600);
  Serial.println(F("U2 humidity pin test"));
  delay(2500);
}

void loop() {
  Serial.println(F("--- New scan ---"));

  for (uint8_t i = 0; i < pinCount; i++) {
    DHT sensor(testPins[i], DHT11);
    sensor.begin();
    float humidity = sensor.readHumidity();
    pinMode(testPins[i], INPUT);

    Serial.print(pinNames[i]);
    Serial.print(F(": "));

    if (isnan(humidity)) {
      Serial.println(F("no reading"));
    } else {
      Serial.print(humidity, 1);
      Serial.println(F(" %RH"));
    }
  }

  delay(2500);
}