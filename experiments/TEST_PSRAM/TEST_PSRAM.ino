
#include <Arduino.h>
#include "esp_heap_caps.h"

#include <Arduino.h>

void setup() {
  Serial.begin(115200);
  delay(2000);

  Serial.println("=== PSRAM CHECK ===");

  Serial.printf("Chip: %s\n", ESP.getChipModel());
  Serial.printf("Flash: %u MB\n",
                ESP.getFlashChipSize() / 1048576);

  Serial.printf("PSRAM detected: %s\n",
                psramFound() ? "YES" : "NO");

  Serial.printf("PSRAM size: %u bytes\n",
                ESP.getPsramSize());

  Serial.println("=== TEST COMPLETE ===");
}

void loop() {}
