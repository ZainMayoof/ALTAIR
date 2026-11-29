
#include <DHT.h>

#define DHTPIN 6
#define DHTTYPE DHT11

DHT dht(DHTPIN, DHTTYPE);

void setup() {
  Serial.begin(9600);

  Serial.println("=== DHT11 Sensor Test ===");
  Serial.println("Initializing sensor...");

  dht.begin();
  delay(2000);
}

void loop() {
  float humidity = dht.readHumidity();
  float temperature = dht.readTemperature();

  if (isnan(humidity) || isnan(temperature)) {
    Serial.println("ERROR: DHT11 not responding!");
    Serial.println("Check VCC, DATA, GND and wiring.");
  } else {
    Serial.println("DHT11 working!");

    Serial.print("Temperature: ");
    Serial.print(temperature);
    Serial.println(" C");

    Serial.print("Humidity: ");
    Serial.print(humidity);
    Serial.println(" %");

    Serial.println("--------------------");
  }

  delay(2500);
}
