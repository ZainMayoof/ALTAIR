#include <Wire.h>
#include <SoftwareSerial.h>
#include <Adafruit_BMP085.h>
#include <DHT.h>
#include <MPU6050.h>
#include <TinyGPS++.h>
#include <math.h>

const uint8_t DHT_PIN = 6;
const uint8_t GPS_RX_PIN = 4;  // Nano D4 receives from GPS TX
const uint8_t GPS_TX_PIN = 3;  // Nano D3 connects to GPS RX
const unsigned long SAMPLE_INTERVAL_MS = 2000;

Adafruit_BMP085 bmp;
DHT dht(DHT_PIN, DHT11);
MPU6050 mpu(0x68);
SoftwareSerial gpsSerial(GPS_RX_PIN, GPS_TX_PIN);
TinyGPSPlus gps;

bool bmpReady = false;
bool mpuReady = false;
float referencePressurePa = 0.0;
unsigned long lastSampleMs = 0;

void printValue(float value, uint8_t decimals) {
  if (isnan(value)) {
    Serial.print(F("NA"));
  } else {
    Serial.print(value, decimals);
  }
}

void setup() {
  Serial.begin(9600);
  Wire.begin();
  dht.begin();

  bmpReady = bmp.begin();
  mpuReady = mpu.testConnection();

  if (mpuReady) {
    mpu.initialize();  // Default ranges are ±2 g and ±250 degrees/s
  }

  gpsSerial.begin(9600);

  Serial.print(F("# BMP180: "));
  Serial.println(bmpReady ? F("OK") : F("NOT DETECTED"));
  Serial.print(F("# MPU6050: "));
  Serial.println(mpuReady ? F("OK") : F("NOT DETECTED"));

  Serial.println(F(
    "elapsed_ms,temp_c,pressure_hpa,relative_alt_m,humidity_pct,"
    "ax_g,ay_g,az_g,gx_dps,gy_dps,gz_dps,gps_status,latitude,longitude"));

  lastSampleMs = millis();
}

void loop() {
  while (gpsSerial.available() > 0) {
    gps.encode(gpsSerial.read());
  }

  unsigned long now = millis();
  if (now - lastSampleMs < SAMPLE_INTERVAL_MS) {
    return;
  }
  lastSampleMs = now;

  float temperatureC = NAN;
  float pressureHpa = NAN;
  float relativeAltitudeM = NAN;

  if (bmpReady) {
    temperatureC = bmp.readTemperature();
    float pressurePa = bmp.readPressure();

    if (pressurePa > 0.0) {
      if (referencePressurePa == 0.0) {
        referencePressurePa = pressurePa;
      }

      pressureHpa = pressurePa / 100.0;
      relativeAltitudeM = 44330.0 * (1.0 - pow(pressurePa / referencePressurePa, 0.190295));
    }
  }

  float humidity = dht.readHumidity();

  Serial.print(now);
  Serial.print(',');
  printValue(temperatureC, 2);
  Serial.print(',');
  printValue(pressureHpa, 2);
  Serial.print(',');
  printValue(relativeAltitudeM, 2);
  Serial.print(',');
  printValue(humidity, 1);

  if (mpuReady) {
    int16_t ax, ay, az, gx, gy, gz;
    mpu.getMotion6(&ax, &ay, &az, &gx, &gy, &gz);

    Serial.print(',');
    Serial.print(ax / 16384.0, 3);
    Serial.print(',');
    Serial.print(ay / 16384.0, 3);
    Serial.print(',');
    Serial.print(az / 16384.0, 3);
    Serial.print(',');
    Serial.print(gx / 131.0, 2);
    Serial.print(',');
    Serial.print(gy / 131.0, 2);
    Serial.print(',');
    Serial.print(gz / 131.0, 2);
  } else {
    Serial.print(F(",NA,NA,NA,NA,NA,NA"));
  }

  bool freshFix = gps.location.isValid() && gps.location.age() < 5000;
  if (freshFix) {
    Serial.print(F(",FIX,"));
    Serial.print(gps.location.lat(), 6);
    Serial.print(',');
    Serial.println(gps.location.lng(), 6);
  } else if (gps.charsProcessed() == 0) {
    Serial.println(F(",NO_DATA,NA,NA"));
  } else {
    Serial.println(F(",NO_FIX,NA,NA"));
  }
}