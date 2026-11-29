#include <Wire.h>
#include <Adafruit_BMP085.h>
#include <MPU6050.h>
#include <SPI.h>
#include <LoRa.h>
#include <TinyGPS++.h>
#include <SoftwareSerial.h>
#include <DHT.h>

const uint8_t imuAddress = 0x68;
const uint8_t whoAmIRegister = 0x75;

Adafruit_BMP085 bmp;
MPU6050 mpu(imuAddress);
DHT dht(6, DHT11);
SoftwareSerial gpsSerial(4, 3);  // Nano RX, TX
TinyGPSPlus gps;

bool bmpReady = false;
bool mpuReady = false;
float offsets[6] = {};
float motion[6] = {};
double latitude = 0;
double longitude = 0;

float readSupplyVoltage() {
  ADMUX = _BV(REFS0) | _BV(MUX3) | _BV(MUX2);
  delay(2);
  ADCSRA |= _BV(ADSC);

  while (ADCSRA & _BV(ADSC)) {}

  uint8_t low = ADCL;
  uint8_t high = ADCH;
  uint16_t reading = (uint16_t(high) << 8) | low;
  return reading ? 1125.3f / reading : NAN;
}

int readImuId() {
  Wire.beginTransmission(imuAddress);
  Wire.write(whoAmIRegister);

  if (Wire.endTransmission(false) != 0 ||
      Wire.requestFrom(imuAddress, (uint8_t)1) != 1) {
    return -1;
  }

  return Wire.read();
}

void readMotion(int16_t readings[6]) {
  mpu.getMotion6(&readings[0], &readings[1], &readings[2],
                 &readings[3], &readings[4], &readings[5]);
}

void printTelemetry(Print &output, float temperature, float pressure,
                    float altitude, float humidity, float voltage) {
  output.print(temperature, 2);
  output.print(',');
  output.print(pressure, 2);
  output.print(',');
  output.print(altitude, 2);

  for (uint8_t i = 3; i < 6; i++) {
    output.print(',');
    output.print(motion[i] / 131.0f, 2);
  }

  for (uint8_t i = 0; i < 3; i++) {
    output.print(',');
    output.print(motion[i] / 16384.0f, 2);
  }

  output.print(',');
  output.print(latitude, 6);
  output.print(',');
  output.print(longitude, 6);
  output.print(',');
  output.print(humidity, 2);
  output.print(',');
  output.print(voltage, 2);
}

void setup() {
  Serial.begin(9600);
  Wire.begin();
  dht.begin();
  bmpReady = bmp.begin();

  int imuId = readImuId();
  mpuReady = (imuId == 0x68 || imuId == 0x70);

  if (mpuReady) {
    mpu.initialize();

    int32_t sums[6] = {};
    for (uint8_t sample = 0; sample < 100; sample++) {
      int16_t readings[6];
      readMotion(readings);

      for (uint8_t i = 0; i < 6; i++) {
        sums[i] += readings[i];
      }

      delay(10);
    }

    for (uint8_t i = 0; i < 6; i++) {
      offsets[i] = sums[i] / 100.0f;
    }
  }

  gpsSerial.begin(9600);
  LoRa.setPins(10, 9, 2);  // CS, reset, DIO0

  if (!LoRa.begin(433E6)) {
    Serial.println(F("Flight LoRa init failed"));
    while (true) {
      delay(1000);
    }
  }

  Serial.println(F("Setup Complete"));
}

void loop() {
  static unsigned long lastSample = 0;

  while (gpsSerial.available()) {
    gps.encode(gpsSerial.read());
  }

  if (gps.location.isUpdated() && gps.location.isValid()) {
    latitude = gps.location.lat();
    longitude = gps.location.lng();
  }

  if (millis() - lastSample < 1000) {
    return;
  }
  lastSample = millis();

  float temperature = NAN;
  float pressure = NAN;
  float altitude = NAN;

  if (bmpReady) {
    temperature = bmp.readTemperature();
    pressure = bmp.readPressure() / 100.0f;
    altitude = bmp.readAltitude();
  }

  if (mpuReady) {
    int16_t readings[6];
    readMotion(readings);

    for (uint8_t i = 0; i < 6; i++) {
      motion[i] = 0.3f * (readings[i] - offsets[i]) + 0.7f * motion[i];
      float threshold = i < 3 ? 200.0f : 20.0f;

      if (abs(motion[i]) < threshold) {
        motion[i] = 0;
      }
    }
  }

  float humidity = dht.readHumidity();
  float voltage = readSupplyVoltage();

  printTelemetry(Serial, temperature, pressure, altitude, humidity, voltage);
  Serial.println();

  LoRa.beginPacket();
  printTelemetry(LoRa, temperature, pressure, altitude, humidity, voltage);
  LoRa.print(F(",9"));
  LoRa.endPacket();
}