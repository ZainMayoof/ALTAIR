#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include "esp_camera.h"

#include "secrets.h"

WebServer server(80);

const char previewPage[] = R"HTML(
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Altair Camera Test</title>
</head>
<body>
  <h1>Altair Camera Test</h1>
  <img id="preview" alt="Camera preview" width="320" height="240">
  <script>
    const preview = document.getElementById("preview");
    function refreshFrame() {
      preview.src = "/frame.jpg?t=" + Date.now();
    }
    preview.onload = preview.onerror = () => setTimeout(refreshFrame, 1000);
    refreshFrame();
  </script>
</body>
</html>
)HTML";

void sendFrame() {
  camera_fb_t *frame = esp_camera_fb_get();

  if (frame == nullptr) {
    Serial.println("Capture failed");
    server.send(503, "text/plain", "Camera capture failed");
    return;
  }

  server.sendHeader("Cache-Control", "no-store");
  server.send_P(200, "image/jpeg",
                reinterpret_cast<const char *>(frame->buf), frame->len);
  esp_camera_fb_return(frame);
}

void setup() {
  Serial.begin(115200);

  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;

  config.pin_d0 = 5;
  config.pin_d1 = 18;
  config.pin_d2 = 19;
  config.pin_d3 = 21;
  config.pin_d4 = 36;
  config.pin_d5 = 39;
  config.pin_d6 = 34;
  config.pin_d7 = 35;
  config.pin_xclk = 0;
  config.pin_pclk = 22;
  config.pin_vsync = 25;
  config.pin_href = 23;
  config.pin_sccb_sda = 26;
  config.pin_sccb_scl = 27;
  config.pin_pwdn = 32;
  config.pin_reset = -1;

  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_QVGA;
  config.jpeg_quality = 12;
  config.fb_count = 1;
  config.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;

  esp_err_t result = esp_camera_init(&config);
  if (result != ESP_OK) {
    Serial.printf("Camera initialization failed (0x%X)\n",
                  static_cast<unsigned int>(result));
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(wifiName, wifiPassword);
  Serial.print("Connecting to Wi-Fi");

  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - start >= 30000) {
      Serial.println("\nWi-Fi connection timed out. Check the settings and reset.");
      return;
    }
    delay(500);
    Serial.print('.');
  }

  server.on("/", HTTP_GET, []() {
    server.send_P(200, "text/html", previewPage);
  });
  server.on("/frame.jpg", HTTP_GET, sendFrame);
  server.begin();

  Serial.print("\nOpen http://");
  Serial.println(WiFi.localIP());
}

void loop() {
  server.handleClient();
  delay(2);
}