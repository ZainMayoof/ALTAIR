#include <Wire.h>
#include <MPU6050.h>

const uint8_t imuAddress = 0x68;
const uint8_t whoAmIRegister = 0x75;
MPU6050 mpu(imuAddress);

int readImuId() {
  Wire.beginTransmission(imuAddress);
  Wire.write(whoAmIRegister);

  if (Wire.endTransmission(false) != 0 ||
      Wire.requestFrom(imuAddress, (uint8_t)1) != 1) {
    return -1;
  }

  return Wire.read();
}

void setup() {
  Serial.begin(9600);
  Wire.begin();

  int deviceId = readImuId();
  if (deviceId < 0) {
    Serial.println(F("Could not read the IMU device ID."));
  } else {
    Serial.print(F("WHO_AM_I = 0x"));
    Serial.println(deviceId, HEX);
  }

  if (deviceId != 0x68 && deviceId != 0x70) {
    Serial.println(F("IMU test stopped. Expected ID 0x68 or 0x70."));
    while (true) {
      delay(1000);
    }
  }

  mpu.initialize();
  delay(100);
  Serial.println(F("ax_g,ay_g,az_g,gx_deg_s,gy_deg_s,gz_deg_s"));
}

void loop() {
  int16_t ax, ay, az, gx, gy, gz;
  mpu.getMotion6(&ax, &ay, &az, &gx, &gy, &gz);

  Serial.print(ax / 16384.0f, 3);
  Serial.print(',');
  Serial.print(ay / 16384.0f, 3);
  Serial.print(',');
  Serial.print(az / 16384.0f, 3);
  Serial.print(',');
  Serial.print(gx / 131.0f, 2);
  Serial.print(',');
  Serial.print(gy / 131.0f, 2);
  Serial.print(',');
  Serial.println(gz / 131.0f, 2);

  delay(100);
}