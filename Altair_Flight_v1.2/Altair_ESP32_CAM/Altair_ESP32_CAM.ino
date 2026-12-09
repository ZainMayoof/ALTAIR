#include "esp_camera.h"
#include "FS.h"
#include "SD_MMC.h"
#include <WiFi.h>
#include <WebServer.h>
#include <vector>
#include <algorithm>
#include <cstring>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/semphr.h>

// =====================================================
// ALTAIR - ESP32-CAM FLIGHT CANDIDATE v1.3 (based on Hexstar Rev 3)
// AI-Thinker ESP32-CAM
// Mission timer + capture + SD gallery + downloads
// =====================================================

// Set this to the number written on the back of this ESP32-CAM (1, 2, 3, 4 ...).
// Camera number identifies the physical camera in mission logs. SSID is configured separately.
#define CAMERA_NUMBER 2

const String AP_SSID = "ALTAIR-CAM";
#include "secrets.h"  // Local file; excluded from GitHub.

WebServer server(80);
bool serverReady = false;


// ---------- AI-THINKER CAMERA PINOUT ----------
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22


// ---------- MISSION SETTINGS ----------
// Continuous acquisition after boot; no duration limit or remote stop.
const uint32_t AUTO_INTERVAL_MS = 500;
const uint32_t AUTO_START_DELAY_MS = 2000;
const uint32_t MIN_FREE_BYTES = 8UL * 1024 * 1024;
const uint32_t MAX_CONSECUTIVE_FAILURES = 5;
const size_t MAX_PREVIEW_BYTES = 160 * 1024;
String missionDir;
uint32_t imageNumber = 0;
uint32_t missionStartMs = 0;
SemaphoreHandle_t stateMutex = nullptr;
SemaphoreHandle_t sdMutex = nullptr;
// Serialize filesystem operations, never hold this lock during network writes.
struct SDGuard {
  SDGuard() { xSemaphoreTake(sdMutex, portMAX_DELAY); }
  ~SDGuard() { xSemaphoreGive(sdMutex); }
  SDGuard(const SDGuard&) = delete;
  SDGuard& operator=(const SDGuard&) = delete;
};
// State and preview are shared between camera task and HTTP loop.
// SD operations are serialized between capture and HTTP tasks.
enum Phase { WAITING, CAPTURING, COMPLETE, ERROR_STATE };
struct MissionStatus {
  Phase phase = WAITING;
  uint32_t saved = 0, failed = 0, manual = 0, elapsed = 0;
  uint32_t previewSeq = 0, unlogged = 0;
  char error[96] = "";
};
MissionStatus state;
uint8_t *previewData = nullptr;
size_t previewLength = 0;
String previewName;

void snapshot(MissionStatus &out);
void snapshot(MissionStatus &out) {
  xSemaphoreTake(stateMutex, portMAX_DELAY);
  out = state;
  xSemaphoreGive(stateMutex);
}
const char *phaseName(Phase p);
const char *phaseName(Phase p) {
  switch (p) {
    case WAITING: return "waiting";
    case CAPTURING: return "capturing";
    case COMPLETE: return "complete";
    default: return "error";
  }
}
bool captureBusy() {
  MissionStatus st; snapshot(st);
  return st.phase == WAITING || st.phase == CAPTURING;
}
void sendBusy() { server.send(409, "text/plain", "Automatic capture active; additional manual capture is disabled."); }
String basenameOf(String name) {
  int slash = name.lastIndexOf('/');
  return slash < 0 ? name : name.substring(slash + 1);
}
String joinPath(const String &dir, const String &name) {
  return dir == "/" ? "/" + name : dir + "/" + name;
}
bool digitsOnly(const String &s) {
  if (!s.length()) return false;
  for (size_t i=0; i<s.length(); ++i) if (s[i] < '0' || s[i] > '9') return false;
  return true;
}
bool validFilename(const String &name) {
  return name.startsWith("IMG_") && name.endsWith(".jpg") && name.length() <= 20 &&
         digitsOnly(name.substring(4, name.length()-4));
}
bool validMission(const String &name) {
  return name.startsWith("MISSION_") && name.length() <= 18 && digitsOnly(name.substring(8));
}
std::vector<String> getMissionList() {
  SDGuard lock;
  std::vector<String> names;
  File root = SD_MMC.open("/");
  if (!root) return names;
  for (File e = root.openNextFile(); e; e = root.openNextFile()) {
    String name = basenameOf(String(e.name()));
    if (e.isDirectory() && validMission(name)) names.push_back(name);
    e.close();
  }
  root.close();
  std::sort(names.begin(), names.end(), [](const String &a, const String &b) {
    return a.substring(8).toInt() < b.substring(8).toInt();
  });
  return names;
}
std::vector<String> getImageList(const String &dir) {
  SDGuard lock;
  std::vector<String> names;
  File root = SD_MMC.open(dir);
  if (!root || !root.isDirectory()) { if(root) root.close(); return names; }
  for (File e = root.openNextFile(); e; e = root.openNextFile()) {
    String name = basenameOf(String(e.name()));
    if (!e.isDirectory() && validFilename(name)) names.push_back(name);
    e.close();
  }
  root.close();
  std::sort(names.begin(), names.end(), [](const String &a, const String &b) {
    return a.substring(4,a.length()-4).toInt() < b.substring(4,b.length()-4).toInt();
  });
  return names;
}
bool requestedDirectory(String &dir) {
  String name = server.hasArg("mission") ? server.arg("mission") : basenameOf(missionDir);
  if (name == "legacy") { dir = "/"; return true; }
  if (!validMission(name)) { server.send(400,"text/plain","Invalid mission"); return false; }
  dir = "/" + name;
  bool ok;
  { SDGuard lock; File f = SD_MMC.open(dir); ok = f && f.isDirectory(); if (f) f.close(); }
  if (!ok) server.send(404,"text/plain","Mission not found");
  return ok;
}
bool appendTextLocked(const String &path, const String &line) {
  File f = SD_MMC.open(path, FILE_APPEND);
  if (!f) return false;
  size_t written = f.write((const uint8_t *)line.c_str(), line.length());
  f.flush(); f.close();
  return written == line.length();
}
bool appendText(const String &path, const String &line) {
  SDGuard lock;
  return appendTextLocked(path,line);
}
bool enoughSpace() {
  SDGuard lock;
  uint64_t total = SD_MMC.totalBytes(), used = SD_MMC.usedBytes();
  return total > used && total - used >= MIN_FREE_BYTES;
}
bool createMission() {
  auto names = getMissionList();
  uint32_t n = names.empty() ? 1 : (uint32_t)names.back().substring(8).toInt()+1;
  for (int attempt=0; attempt<100; ++attempt,++n) {
    char path[24]; snprintf(path,sizeof(path),"/MISSION_%03lu",(unsigned long)n);
    if (SD_MMC.exists(path)) continue;
    if (!SD_MMC.mkdir(path)) return false;
    missionDir = path;
    break;
  }
  if (!missionDir.length()) return false;
  if (!appendText(joinPath(missionDir,"metadata.csv"),"filename,boot_ms,mission_ms,size_bytes,mode\n")) return false;
  String log = "mission=" + basenameOf(missionDir) + "\n";
  log += "camera=" + String(CAMERA_NUMBER) + "\ninterval_ms=" + String(AUTO_INTERVAL_MS) +
         "\ncapture_mode=continuous\nstatus=STARTING\n";
  return appendText(joinPath(missionDir,"mission_log.txt"), log);
}
String nextFilename() {
  while (true) {
    char name[24]; snprintf(name,sizeof(name),"IMG_%04lu.jpg",(unsigned long)++imageNumber);
    String path = joinPath(missionDir, name);
    if (!SD_MMC.exists(path)) return path;
  }
}
uint8_t *allocatePreview(size_t n) {
  uint8_t *p = (uint8_t*)heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!p && n <= 48 * 1024) p = (uint8_t*)malloc(n);
  return p;
}
// Publish only fully written JPEGs. Slow network clients never hold the mutex.
void publishPreview(camera_fb_t *fb, const String &name) {
  if (fb->len > MAX_PREVIEW_BYTES) return;
  uint8_t *copy = allocatePreview(fb->len);
  if (!copy) return;
  memcpy(copy, fb->buf, fb->len);
  xSemaphoreTake(stateMutex, portMAX_DELAY);
  uint8_t *old = previewData;
  previewData = copy; previewLength = fb->len; previewName = name;
  ++state.previewSeq;
  xSemaphoreGive(stateMutex);
  free(old);
}
// Capture time is sampled at the request, not the sensor exposure or UTC.
// JPEG is retained if metadata append fails; error is reported and auto stops.
camera_fb_t *captureAndSave(String &filename, const char *&error, bool manual, bool &logged) {
  logged = false;
  const uint32_t bootMs = millis();
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb) { error = "Camera capture failed"; return nullptr; }
  if (fb->len < 4 || fb->buf[0] != 0xff || fb->buf[1] != 0xd8 ||
      fb->buf[fb->len-2] != 0xff || fb->buf[fb->len-1] != 0xd9) {
    esp_camera_fb_return(fb); error = "Invalid JPEG markers"; return nullptr;
  }
  { SDGuard lock;
  filename = nextFilename();
  String temp = filename + ".part";
  File f = SD_MMC.open(temp, FILE_WRITE);
  if (!f) { esp_camera_fb_return(fb); error = "Cannot create SD file"; return nullptr; }
  size_t written = f.write(fb->buf, fb->len);
  f.flush(); f.close();
  if (written != fb->len || !SD_MMC.rename(temp,filename)) {
    SD_MMC.remove(temp); esp_camera_fb_return(fb); error = "SD write or rename failed"; return nullptr;
  }
  String row = basenameOf(filename) + "," + String(bootMs) + "," + String(bootMs-missionStartMs) +
               "," + String((unsigned long)fb->len) + "," + (manual ? "manual\n" : "auto\n");
  logged = appendTextLocked(joinPath(missionDir,"metadata.csv"),row);
  }
  if (!logged) error = "JPEG saved but metadata write failed";
  publishPreview(fb, basenameOf(filename));
  Serial.printf("Saved %s (%u bytes) boot_ms=%lu mission_ms=%lu%s\n",filename.c_str(),(unsigned)fb->len,
    (unsigned long)bootMs,(unsigned long)(bootMs-missionStartMs),logged?"":" METADATA_ERROR");
  return fb;
}
void finishMission(const char *reason, bool failed) {
  MissionStatus st; snapshot(st);
  uint32_t elapsed = millis()-missionStartMs;
  float fps = elapsed ? st.saved*1000.0f/elapsed : 0;
  String log = "elapsed_ms=" + String(elapsed) + "\nauto_saved=" + String(st.saved) +
    "\nauto_failed=" + String(st.failed) + "\nunlogged=" + String(st.unlogged) +
    "\naverage_fps=" + String(fps,3) + "\nreason=" + String(reason) +
    "\nstatus=" + (failed ? "ERROR\n" : "COMPLETED\n");
  bool logOK = appendText(joinPath(missionDir,"mission_log.txt"), log);
  xSemaphoreTake(stateMutex, portMAX_DELAY);
  state.elapsed = elapsed;
  state.phase = failed || !logOK ? ERROR_STATE : COMPLETE;
  if (failed || !logOK) snprintf(state.error,sizeof(state.error),"%s",logOK?reason:"Mission log write failed");
  xSemaphoreGive(stateMutex);
  Serial.printf("ALTAIR: finished; saved=%lu failed=%lu elapsed_ms=%lu fps=%.3f reason=%s log=%s\n",
    (unsigned long)st.saved,(unsigned long)st.failed,(unsigned long)elapsed,fps,reason,logOK?"OK":"ERROR");
}
void captureTask(void *) {
  vTaskDelay(pdMS_TO_TICKS(AUTO_START_DELAY_MS));
  missionStartMs = millis();
  if (!appendText(joinPath(missionDir,"mission_log.txt"),"start_boot_ms="+String(missionStartMs)+"\nstatus=CAPTURING\n")) {
    finishMission("Cannot write mission start log",true); vTaskDelete(nullptr); return;
  }
  xSemaphoreTake(stateMutex,portMAX_DELAY); state.phase=CAPTURING; xSemaphoreGive(stateMutex);
  Serial.println("ALTAIR: automatic capture started");
  uint32_t last = missionStartMs-AUTO_INTERVAL_MS, attempts=0, consecutive=0;
  bool failed=false; const char *reason="Capture ended";
  while (true) {
    uint32_t now=millis();
    if (now-last < AUTO_INTERVAL_MS) { vTaskDelay(pdMS_TO_TICKS(5)+1); continue; }
    last=now; // No queued catch-up burst.
    if (attempts++ % 20 == 0 && !enoughSpace()) { failed=true; reason="Insufficient SD space or SD error"; break; }
    String file; const char *error=nullptr; bool logged=false;
    camera_fb_t *fb=captureAndSave(file,error,false,logged);
    if(fb) esp_camera_fb_return(fb);
    xSemaphoreTake(stateMutex,portMAX_DELAY);
    if(fb) { ++state.saved; if(!logged) ++state.unlogged; }
    else ++state.failed;
    state.elapsed=millis()-missionStartMs;
    if(error) snprintf(state.error,sizeof(state.error),"%s",error);
    xSemaphoreGive(stateMutex);
    if(fb && !logged) { failed=true; reason=error; break; }
    consecutive=fb?0:consecutive+1;
    if(!fb) Serial.printf("ERROR: %s\n",error);
    if(consecutive>=MAX_CONSECUTIVE_FAILURES) { failed=true; reason="Consecutive capture failures"; break; }
  }
  finishMission(reason,failed);
  vTaskDelete(nullptr);
}

// ---------- ZIP HELPERS ----------
bool writeAll(WiFiClient &c, const uint8_t *p, size_t len) {
  while (len && c.connected()) {
    size_t n=c.write(p,len);
    if (!n || n>len) return false;
    p+=n; len-=n;
  }
  return len==0;
}
bool write16(WiFiClient &c, uint16_t v) {
  uint8_t b[2]={(uint8_t)v,(uint8_t)(v>>8)};
  return writeAll(c,b,sizeof(b));
}
bool write32(WiFiClient &c, uint32_t v) {
  uint8_t b[4]={(uint8_t)v,(uint8_t)(v>>8),(uint8_t)(v>>16),(uint8_t)(v>>24)};
  return writeAll(c,b,sizeof(b));
}
bool writeText(WiFiClient &c, const String &s) {
  return writeAll(c,(const uint8_t*)s.c_str(),s.length());
}

struct ZipEntry {
  String name;
  uint32_t size;
  uint32_t crc;
  uint32_t offset;
};

// Callers own File handles; access to the SD bus is serialized per operation.
File openRead(const String &path) { SDGuard lock; return SD_MMC.open(path, FILE_READ); }
void closeRead(File &f) { SDGuard lock; if(f) f.close(); }
bool readInfo(File &f, size_t &size) { SDGuard lock; if(!f || f.isDirectory()) return false; size=f.size(); return true; }
size_t readChunk(File &f, uint8_t *buffer, size_t length) { SDGuard lock; return f.read(buffer,length); }
bool fileAvailable(File &f) { SDGuard lock; return f.available(); }
// CRC and data use exactly the snapshotted prefix, even if a text log grows.
bool calculateCRC(File &file, uint32_t length, uint32_t &out, WiFiClient &client) {
  uint32_t crc=0xffffffffUL;
  uint8_t buffer[1024];
  while (length) {
    if (!client.connected()) return false;
    size_t wanted=length<sizeof(buffer)?length:sizeof(buffer);
    size_t n=readChunk(file,buffer,wanted);
    if (n!=wanted) return false;
    for(size_t i=0;i<n;++i){
      crc^=buffer[i];
      for(int bit=0;bit<8;++bit)crc=(crc>>1)^((crc&1)?0xedb88320UL:0);
    }
    length-=n;
    delay(1);
  }
  out=crc^0xffffffffUL;
  return true;
}
bool writeFilePrefix(WiFiClient &client, File &file, uint32_t length) {
  uint8_t buffer[1024];
  while(length && client.connected()) {
    size_t wanted=length<sizeof(buffer)?length:sizeof(buffer);
    size_t n=readChunk(file,buffer,wanted);
    if(n!=wanted || !writeAll(client,buffer,n))return false;
    length-=n;
    delay(1);
  }
  return length==0;
}

bool writeFileBytes(WiFiClient &client, File &file) {
  uint8_t buffer[1024];

  while (fileAvailable(file) && client.connected()) {
    size_t n = readChunk(file, buffer, sizeof(buffer));
    if (n == 0 || n > sizeof(buffer)) return false;

    size_t sent = 0;

    while (sent < n && client.connected()) {
      size_t written = client.write(buffer + sent, n - sent);

      if (written == 0) return false;
      sent += written;
    }

    if (sent < n) return false;
    delay(0);
  }

  return !fileAvailable(file);
}

// A ZIP contains only files and byte lengths visible at the snapshot boundary.
// Capture publishes each JPEG by rename; metadata append uses the same SD lock.
// The lock is released before CRC calculation and all network transfers.
void handleDownloadAll() {
  String dir;
  if(!requestedDirectory(dir))return;
  std::vector<ZipEntry> entries;
  uint64_t totalLength=22, localLength=0, centralLength=0;
  int errorCode=0;
  const char *errorText=nullptr;
  {
    SDGuard lock;
    File root=SD_MMC.open(dir,FILE_READ);
    if(!root || !root.isDirectory()) { errorCode=404; errorText="Mission directory unavailable"; }
    else {
      for(File f=root.openNextFile();f;f=root.openNextFile()) {
        String name=basenameOf(String(f.name()));
        bool include=!f.isDirectory() && (validFilename(name) ||
          (dir!="/" && (name=="metadata.csv" || name=="mission_log.txt")));
        if(include) {
          uint64_t size=f.size();
          uint64_t nextLocal=localLength+30+name.length()+size;
          uint64_t nextCentral=centralLength+46+name.length();
          if(entries.size()>=65535 || size>0xffffffffULL || nextLocal+nextCentral+22>0xffffffffULL) {
            errorCode=413;errorText="Mission exceeds ZIP32 limits; download individual files or use the SD card";
          } else if (ESP.getFreeHeap()<32*1024 || (entries.size()==entries.capacity() &&
                     heap_caps_get_largest_free_block(MALLOC_CAP_8BIT)<(entries.size()*2+8)*sizeof(ZipEntry)+4096)) {
            errorCode=503;errorText="Not enough camera memory to build this ZIP; use individual downloads or the SD card";
          } else {
            ZipEntry e;e.name=name;e.size=(uint32_t)size;e.crc=0;e.offset=(uint32_t)localLength;
            entries.push_back(e);localLength=nextLocal;centralLength=nextCentral;
          }
        }
        f.close();if(errorCode)break;
      }
    }
    if(root)root.close();
  }
  if(errorCode){server.send(errorCode,"text/plain",errorText);return;}
  if(entries.empty()){server.send(404,"text/plain","No saved files");return;}
  totalLength+=localLength+centralLength;
  WiFiClient client=server.client();
  // CRC prepass: text files may append, but their captured prefixes are immutable.
  for(ZipEntry &e:entries){
    File f=openRead(joinPath(dir,e.name));size_t size=0;
    bool ok=readInfo(f,size) && (validFilename(e.name)?size==e.size:size>=e.size) && calculateCRC(f,e.size,e.crc,client);
    closeRead(f);
    if(!ok){if(client.connected())server.send(500,"text/plain","Cannot read ZIP snapshot");return;}
  }
  String archive=dir=="/"?"Legacy_Images":dir.substring(1);
  String header="HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\nContent-Disposition: attachment; filename=\"";
  header+=archive+".zip\"\r\nCache-Control: no-store\r\nContent-Length: "+String((uint32_t)totalLength)+"\r\nConnection: close\r\n\r\n";
  if(!writeText(client,header)){client.stop();return;}
  for(const ZipEntry &e:entries){
    if(!(write32(client,0x04034b50)&&write16(client,20)&&write16(client,0)&&write16(client,0)&&
         write16(client,0)&&write16(client,0x0021)&&write32(client,e.crc)&&write32(client,e.size)&&
         write32(client,e.size)&&write16(client,e.name.length())&&write16(client,0)&&writeText(client,e.name))){client.stop();return;}
    File f=openRead(joinPath(dir,e.name));size_t size=0;
    bool ok=readInfo(f,size)&&(validFilename(e.name)?size==e.size:size>=e.size)&&writeFilePrefix(client,f,e.size);
    closeRead(f);if(!ok){client.stop();return;}
  }
  for(const ZipEntry &e:entries){
    if(!(write32(client,0x02014b50)&&write16(client,20)&&write16(client,20)&&write16(client,0)&&
         write16(client,0)&&write16(client,0)&&write16(client,0x0021)&&write32(client,e.crc)&&
         write32(client,e.size)&&write32(client,e.size)&&write16(client,e.name.length())&&write16(client,0)&&
         write16(client,0)&&write16(client,0)&&write16(client,0)&&write32(client,0)&&write32(client,e.offset)&&writeText(client,e.name))){client.stop();return;}
  }
  if(!(write32(client,0x06054b50)&&write16(client,0)&&write16(client,0)&&write16(client,entries.size())&&
       write16(client,entries.size())&&write32(client,(uint32_t)centralLength)&&write32(client,(uint32_t)localLength)&&write16(client,0))){client.stop();return;}
  Serial.printf("ZIP snapshot sent: %u files\n",(unsigned)entries.size());
}

void handleRoot() {
  String html = R"HTML(
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0a0a0a">
<title>Altair | Mission Camera</title>

<style>
:root {
  --bg:#0a0a0a;
  --panel:#141414;
  --panel2:#202020;
  --line:#303030;
  --text:#f2f2f2;
  --muted:#999;
  --orange:#f97316;
  --orange2:#fb923c;
  --green:#4fbf8f;
}

* { box-sizing:border-box; }

body {
  margin:0;
  background:var(--bg);
  color:var(--text);
  font-family:Arial,Helvetica,sans-serif;
  font-size:14px;
}

header {
  position:sticky;
  top:0;
  z-index:5;
  display:flex;
  align-items:center;
  gap:14px;
  min-height:60px;
  padding:12px 22px;
  background:#101010;
  border-bottom:1px solid var(--line);
}

.brand {
  font-size:17px;
  font-weight:700;
}

.brand span {
  color:var(--orange);
}

.network {
  margin-left:auto;
  color:var(--green);
  font-size:12px;
}

main {
  width:min(1180px,100%);
  margin:auto;
  padding:22px;
}

h2 { margin:0 0 5px; font-size:23px; }
h3 { margin:0; font-size:16px; }

.subtitle {
  margin:0 0 20px;
  color:var(--muted);
  line-height:1.5;
}

.layout {
  display:grid;
  grid-template-columns:minmax(0,1.4fr) minmax(280px,.8fr);
  gap:16px;
}

.panel {
  min-width:0;
  margin-bottom:16px;
  padding:16px;
  border:1px solid #383838;
  border-top:2px solid var(--orange);
  border-radius:12px;
  background:var(--panel);
}

.panel-head {
  display:flex;
  align-items:center;
  justify-content:space-between;
  flex-wrap:wrap;
  gap:10px;
  margin-bottom:14px;
}

.preview {
  display:block;
  width:100%;
  min-height:220px;
  max-height:440px;
  object-fit:contain;
  border:1px solid var(--line);
  border-radius:8px;
  background:#050505;
}

.placeholder {
  min-height:220px;
  display:grid;
  place-items:center;
  padding:20px;
  text-align:center;
  border:1px dashed #414141;
  border-radius:8px;
  color:var(--muted);
  line-height:1.7;
}

.placeholder strong {
  display:block;
  color:var(--text);
  margin-bottom:5px;
}

.actions {
  display:flex;
  flex-wrap:wrap;
  gap:8px;
  margin-top:14px;
}

button,.button {
  display:inline-flex;
  align-items:center;
  justify-content:center;
  min-height:36px;
  padding:8px 13px;
  border:1px solid #393939;
  border-radius:6px;
  background:var(--panel2);
  color:var(--text);
  font-size:13px;
  text-decoration:none;
  cursor:pointer;
}

button:hover,.button:hover {
  border-color:var(--orange);
}

button.primary {
  background:var(--orange);
  border-color:var(--orange);
  color:#1c0a00;
  font-weight:700;
}

button.primary:hover {
  background:var(--orange2);
}

button:disabled {
  opacity:.5;
  cursor:wait;
}

button.download,.button.download {
  color:var(--orange2);
}

#status {
  margin-top:14px;
  padding-top:12px;
  border-top:1px solid var(--line);
  color:var(--muted);
  line-height:1.6;
  overflow-wrap:anywhere;
}

.stats {
  display:grid;
  grid-template-columns:1fr 1fr;
  gap:12px;
}

.stat {
  min-width:0;
  padding:12px;
  border:1px solid var(--line);
  border-radius:8px;
  background:#101010;
}

.stat span {
  display:block;
  color:var(--muted);
  font-size:12px;
  margin-bottom:7px;
}

.stat strong {
  display:block;
  font-size:22px;
  font-weight:500;
  color:var(--orange2);
  overflow-wrap:anywhere;
}

.note {
  color:var(--muted);
  font-size:12px;
  line-height:1.6;
  margin:15px 0 0;
}

#gallery {
  display:grid;
  grid-template-columns:repeat(auto-fill,minmax(180px,1fr));
  gap:12px;
}

.card {
  min-width:0;
  overflow:hidden;
  border:1px solid var(--line);
  border-radius:9px;
  background:#101010;
}

.thumb {
  display:block;
  width:100%;
  height:150px;
  object-fit:cover;
  background:#050505;
  cursor:zoom-in;
}

.card-body {
  padding:10px;
}

.filename {
  font-size:12px;
  overflow-wrap:anywhere;
  margin-bottom:10px;
}

.card .actions { margin-top:0; }
.card .button { flex:1; padding:7px; font-size:12px; }

.empty {
  grid-column:1/-1;
  padding:30px 15px;
  border:1px dashed #383838;
  border-radius:8px;
  color:var(--muted);
  text-align:center;
  line-height:1.7;
}

footer {
  padding:10px 20px 25px;
  text-align:center;
  color:#666;
  font-size:11px;
  letter-spacing:1px;
}

@media(max-width:760px) {
  main { padding:15px; }
  header { padding:12px 15px; }
  .layout { grid-template-columns:1fr; }
}

@media(max-width:420px) {
  .stats { gap:8px; }
  .stat { padding:9px; }
  .stat strong { font-size:19px; }
  #gallery { grid-template-columns:1fr 1fr; }
  .thumb { height:115px; }
}
</style>
</head>


<body>
<header>
  <div class="brand">ALTAIR <span>MISSION CAMERA</span></div>
  <div class="network">%SSID%</div>
</header>
<main>
  <h2>Mission Camera</h2>
  <p class="subtitle">Autonomous capture to microSD. The live preview is a copy of the latest saved image; it never triggers a capture.</p>
  <div class="layout">
    <section class="panel">
      <div class="panel-head"><h3>Latest saved image</h3><span id="latestName" style="color:var(--muted);font-size:12px"></span></div>
      <div id="placeholder" class="placeholder">Waiting for the first saved image...</div>
      <img id="latest" class="preview" style="display:none" alt="Latest saved image">
      <div class="actions">
        <button id="captureBtn" class="primary" onclick="capture()" disabled>Capture image</button>
        <button id="downloadLatestBtn" onclick="downloadLatest()" disabled>Download latest</button>
        <button id="refreshBtn" onclick="loadMissions()" disabled>Refresh gallery</button>
      </div>
      <div id="status">Connecting to camera...</div>
    </section>
    <aside class="panel">
      <div class="panel-head"><h3>Mission statistics</h3><span id="missionName">—</span></div>
      <div class="stats">
        <div class="stat"><span>Automatic elapsed time</span><strong id="missionTime">00:00</strong></div>
        <div class="stat"><span>Images saved (current mission)</span><strong id="count">—</strong></div>
        <div class="stat"><span>Automatic average FPS</span><strong id="fps">—</strong></div>
        <div class="stat"><span>Camera status</span><strong id="cameraStatus" style="font-size:17px">Connecting</strong></div>
        <div class="stat"><span>Automatic failures</span><strong id="failed">—</strong></div>
        <div class="stat"><span>Target FPS</span><strong>2</strong></div>
      </div>
      <p class="note" id="missionNote">Capture runs continuously while powered. ZIP downloads include a snapshot of the selected mission, even during recording. Large downloads can slow capture and temporarily delay dashboard requests.</p>
    </aside>
  </div>
  <section class="panel" id="gallerySection">
    <div class="panel-head"><h3>Image gallery</h3><div class="actions" style="margin-top:0">
      <select id="missionSelect" aria-label="Mission folder" onchange="loadGallery()" disabled style="max-width:170px;background:var(--panel2);color:var(--text);padding:8px;border:1px solid var(--line);border-radius:6px"></select>
      <button id="zipBtn" class="primary" onclick="downloadAll()" disabled>Download mission (ZIP)</button>
    </div></div>
    <div id="gallery"><div class="empty">Select Refresh gallery to browse the latest 60 saved images in the selected mission. ZIP download includes the saved files at the time the request begins; later images are not included.</div></div>
  </section>
</main>
<footer>ALTAIR v1.3 · BASED ON HEXSTAR UNIVERSE REV 3 · ESP32-CAM IMAGING SYSTEM</footer>
<script>
const el=id=>document.getElementById(id);
let currentMission='', lastSeq=-1, latestBlob=null, latestFile='', latestURL='', busy=true, connected=false, loaded=false, polling=false, manualBusy=false;
const gallery=el('gallery'), select=el('missionSelect');
async function get(url){const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(6000)});if(!r.ok)throw Error(await r.text());return r;}
function controls(){el('captureBtn').disabled=busy||!connected||manualBusy;el('refreshBtn').disabled=!connected;el('zipBtn').disabled=!connected||!select.value;select.disabled=!connected;el('downloadLatestBtn').disabled=!latestBlob;}
function showPreview(blob,name){if(!blob.size)return; if(latestURL)URL.revokeObjectURL(latestURL);latestBlob=blob;latestFile=name;latestURL=URL.createObjectURL(blob);el('latest').src=latestURL;el('latest').style.display='block';el('placeholder').style.display='none';el('latestName').textContent=name;controls();}
function formatTime(ms){let s=Math.floor(ms/1000);return String(Math.floor(s/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0');}
async function poll(){if(polling||manualBusy){setTimeout(poll,1000);return;}polling=true;try{
  const st=await (await get('/status')).json();connected=true;busy=['waiting','capturing'].includes(st.phase);
  if(currentMission!==st.mission){currentMission=st.mission;lastSeq=-1;loaded=false;select.replaceChildren();}
  el('missionName').textContent=st.mission;el('missionTime').textContent=formatTime(st.elapsed_ms);el('count').textContent=st.auto_saved+st.manual_saved;
  el('fps').textContent=st.fps.toFixed(2);el('failed').textContent=st.auto_failed;el('cameraStatus').textContent=st.phase;
  el('status').textContent=st.error?st.error:(busy?'Automatic acquisition in progress.':'Automatic acquisition ended.');
  if(st.unlogged)el('missionNote').textContent='Warning: '+st.unlogged+' saved image(s) lack metadata. Retrieve the SD card for inspection.';
  if(st.preview_seq>0&&st.preview_seq!==lastSeq){try{const r=await get('/latest');showPreview(await r.blob(),r.headers.get('X-Image-Name')||'latest.jpg');lastSeq=st.preview_seq;}catch(e){/* keep last preview */}}
  if(!loaded){await loadMissions(false);}
}catch(e){connected=false;el('cameraStatus').textContent='Offline';el('status').textContent='Camera unreachable. Last preview retained in this tab.';}finally{polling=false;controls();setTimeout(poll,busy?2000:3000);}}
async function loadMissions(showGallery=true){try{const names=await (await get('/missions')).json();let wanted=select.value||currentMission;select.replaceChildren();for(const n of names){const o=document.createElement('option');o.value=n;o.textContent=n==='legacy'?'Legacy root images':n;select.append(o);}if(names.includes(wanted))select.value=wanted;loaded=true;if(showGallery)await loadGallery();}catch(e){el('status').textContent='Mission list: '+e.message;}controls();}
function missionQuery(){return '?mission='+encodeURIComponent(select.value||currentMission);}
async function loadGallery(){controls();try{const query=missionQuery();const files=await (await get('/list'+query)).json();gallery.replaceChildren();if(!files.length){gallery.textContent='No saved images.';return;}for(const file of files.slice(-60).reverse()){const card=document.createElement('article');card.className='card';const url='/view'+query+'&file='+encodeURIComponent(file);const img=document.createElement('img');img.className='thumb';img.loading='lazy';img.src=url;img.alt=file;img.onclick=()=>window.open(url,'_blank');const body=document.createElement('div');body.className='card-body';const name=document.createElement('div');name.className='filename';name.textContent=file;const actions=document.createElement('div');actions.className='actions';for(const [label,href] of [['View',url],['Download','/download'+query+'&file='+encodeURIComponent(file)]]){const a=document.createElement('a');a.className='button';a.textContent=label;a.href=href;if(label==='View')a.target='_blank';actions.append(a);}body.append(name,actions);card.append(img,body);gallery.append(card);}}catch(e){gallery.textContent='Gallery error: '+e.message;}}
async function capture(){if(busy||manualBusy)return;manualBusy=true;controls();try{const r=await get('/capture');showPreview(await r.blob(),r.headers.get('X-Image-Name')||'manual.jpg');if(select.value===currentMission)await loadGallery();}catch(e){el('status').textContent='Manual capture: '+e.message;}finally{manualBusy=false;controls();}}
function downloadLatest(){if(!latestBlob)return;const a=document.createElement('a');a.href=latestURL;a.download=latestFile;a.click();}
function downloadAll(){if(connected&&select.value)window.location.href='/download-all'+missionQuery();}
poll();
</script>
</body>
</html>
)HTML";
  html.replace("%SSID%", AP_SSID);
  server.sendHeader("Cache-Control","no-store");
  server.send(200, "text/html", html);
}

// ---------- HTTP ROUTES ----------
// A slow client writes only its private JPEG copy; acquisition is independent.
void sendJPEG(const uint8_t *data, size_t length, const String &name) {
  WiFiClient client=server.client();
  client.print("HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nCache-Control: no-store\r\nContent-Length: ");
  client.print(length);
  client.print("\r\nContent-Disposition: inline; filename=\""); client.print(name);
  client.print("\"\r\nX-Image-Name: "); client.print(name);
  client.print("\r\nConnection: close\r\n\r\n");
  size_t sent=0;
  while(sent<length && client.connected()){
    size_t remaining=length-sent;
    size_t n=client.write(data+sent,remaining>1024?1024:remaining);
    if(!n)break;
    sent+=n;delay(0);
  }
}
void handleLatest(){
  xSemaphoreTake(stateMutex,portMAX_DELAY);
  size_t len=previewLength; String name=previewName;
  uint8_t *copy=len?allocatePreview(len):nullptr;
  if(copy)memcpy(copy,previewData,len);
  xSemaphoreGive(stateMutex);
  if(!copy){server.send(len?503:404,"text/plain",len?"Preview memory unavailable":"No saved preview yet");return;}
  sendJPEG(copy,len,name);free(copy);
}
String jsonList(const std::vector<String> &names){
  String json="[";
  for(size_t i=0;i<names.size();++i){if(i)json+=",";json+="\""+names[i]+"\"";}
  return json+"]";
}
void handleStatus(){
  MissionStatus st;snapshot(st);
  float fps=st.elapsed?st.saved*1000.0f/st.elapsed:0;
  // All error strings are fixed firmware messages, without JSON metacharacters.
  String json="{\"mission\":\""+basenameOf(missionDir)+"\",\"phase\":\""+String(phaseName(st.phase))+"\"";
  json+=",\"api_version\":2,\"camera_number\":"+String(CAMERA_NUMBER)+",\"interval_ms\":"+String(AUTO_INTERVAL_MS)+",\"elapsed_ms\":"+String(st.elapsed)+",\"duration_ms\":null,\"continuous\":true"+
    ",\"auto_saved\":"+String(st.saved)+",\"auto_failed\":"+String(st.failed)+",\"manual_saved\":"+String(st.manual)+
    ",\"preview_seq\":"+String(st.previewSeq)+",\"unlogged\":"+String(st.unlogged)+",\"fps\":"+String(fps,3)+
    ",\"error\":\""+String(st.error)+"\"}";
  server.sendHeader("Cache-Control","no-store");server.send(200,"application/json",json);
}
void handleMissions(){
  auto names=getMissionList();
  if(!getImageList("/").empty())names.push_back("legacy");
  server.sendHeader("Cache-Control","no-store");server.send(200,"application/json",jsonList(names));
}
void handleList(){
  String dir;if(!requestedDirectory(dir))return;
  server.sendHeader("Cache-Control","no-store");server.send(200,"application/json",jsonList(getImageList(dir)));
}

// ---------- INCREMENTAL BACKUP API (v1.2) ----------
// A cursor is a byte offset in this mission's metadata.csv; advance it only
// after the client has durably saved all images in the returned page.
// Read at most 2048 bytes per request, releasing the SD mutex before parsing
// or sending HTTP data. Only complete, validated CSV lines are exposed.
const size_t MANIFEST_WINDOW = 2048;
const uint32_t MANIFEST_MAX_ROWS = 16;
bool parseManifestNumber(const String &s, uint32_t &n) {
  if (!s.length() || s.length() > 10) return false;
  uint64_t value = 0;
  for (size_t i=0; i<s.length(); ++i) {
    char c=s[i]; if (c<'0' || c>'9') return false;
    value=value*10+(c-'0'); if(value>0xffffffffULL) return false;
  }
  n=(uint32_t)value; return true;
}
bool manifestRowJSON(const String &line, String &out) {
  String fields[5]; int start=0;
  for(int i=0;i<4;++i){int end=line.indexOf(',',start);if(end<0)return false;fields[i]=line.substring(start,end);start=end+1;}
  fields[4]=line.substring(start);
  uint32_t boot,mission,bytes;
  if(!validFilename(fields[0]) || !parseManifestNumber(fields[1],boot) ||
     !parseManifestNumber(fields[2],mission) || !parseManifestNumber(fields[3],bytes) ||
     bytes<4 || (fields[4]!="auto" && fields[4]!="manual"))return false;
  out="{\"filename\":\""+fields[0]+"\",\"boot_ms\":"+String(boot)+
      ",\"mission_ms\":"+String(mission)+",\"size_bytes\":"+String(bytes)+
      ",\"mode\":\""+fields[4]+"\"}";
  return true;
}
void handleManifest(){
  String dir;if(!requestedDirectory(dir))return;
  if(dir=="/"){server.send(400,"text/plain","Legacy images have no manifest; use /list");return;}
  uint32_t offset=0,limit=MANIFEST_MAX_ROWS;
  if((server.hasArg("offset")&&!parseManifestNumber(server.arg("offset"),offset)) ||
     (server.hasArg("limit")&&(!parseManifestNumber(server.arg("limit"),limit)||limit<1||limit>MANIFEST_MAX_ROWS))){
    server.send(400,"text/plain","Invalid offset or limit (1-16)");return;
  }
  uint8_t data[MANIFEST_WINDOW]; size_t n=0; uint32_t total=0; int code=200;
  // Validate cursors at a line boundary. A snapshot of the file is read under
  // the same mutex used by appendText(), so no in-progress row is exposed.
  {
    SDGuard lock;
    File f=SD_MMC.open(joinPath(dir,"metadata.csv"),FILE_READ);
    if(!f||f.isDirectory())code=404;
    else {
      total=(uint32_t)f.size();
      if(offset>total)code=416;
      else if(offset && (!f.seek(offset-1)||f.read()!='\n'))code=400;
      else if(offset<total){
        if(!f.seek(offset))code=500;
        else {size_t wanted=total-offset;if(wanted>MANIFEST_WINDOW)wanted=MANIFEST_WINDOW;
          n=f.read(data,wanted);if(n!=wanted)code=500;}
      }
    }
    if(f)f.close();
  }
  if(code!=200){server.send(code,"text/plain",code==404?"Manifest unavailable":code==416?"Offset beyond file":code==400?"Offset is not a row boundary":"Manifest read failed");return;}
  String items="[";size_t start=0,consumed=0;uint32_t count=0,invalid=0;
  for(size_t i=0;i<n;++i){
    if(data[i]!='\n')continue;
    size_t length=i-start;
    String line;
    if(length<=128){line.reserve(length);for(size_t j=start;j<i;++j)line+=(char)data[j];if(line.endsWith("\r"))line.remove(line.length()-1);}
    if(offset+start==0 && line=="filename,boot_ms,mission_ms,size_bytes,mode"){}
    else {String item;if(manifestRowJSON(line,item)){if(count)items+=",";items+=item;++count;}else ++invalid;}
    consumed=i+1;start=i+1;if(count>=limit)break;
  }
  // A truncated tail never advances the cursor. The caller may retry later;
  // if a previous mission has a damaged tail, /list still exposes its JPEGs.
  uint32_t next=offset+(uint32_t)consumed;
  String json="{\"mission\":\""+basenameOf(dir)+"\",\"offset\":"+String(offset)+
      ",\"next_offset\":"+String(next)+",\"has_more\":"+(next<total?"true":"false")+
      ",\"invalid_rows\":"+String(invalid)+",\"images\":"+items+"]}";
  server.sendHeader("Cache-Control","no-store");server.send(200,"application/json",json);
}

void handleCapture(){
  if(captureBusy()){sendBusy();return;}
  if(!enoughSpace()){server.send(507,"text/plain","Insufficient SD space");return;}
  String filename;const char *error=nullptr;bool logged=false;
  camera_fb_t *fb=captureAndSave(filename,error,true,logged);
  if(!fb){server.send(500,"text/plain",error);return;}
  xSemaphoreTake(stateMutex,portMAX_DELAY);++state.manual;
  if(!logged){++state.unlogged;snprintf(state.error,sizeof(state.error),"%s",error);state.phase=ERROR_STATE;}
  xSemaphoreGive(stateMutex);
  if(logged)sendJPEG(fb->buf,fb->len,basenameOf(filename));
  else server.send(500,"text/plain",error);
  esp_camera_fb_return(fb);
}
void handleSavedImage(bool download){
  String dir;if(!requestedDirectory(dir))return;
  String name=server.arg("file");
  if(!validFilename(name)){server.send(400,"text/plain","Invalid filename");return;}
  File f=openRead(joinPath(dir,name)); size_t length;
  if(!readInfo(f,length)){closeRead(f);server.send(404,"text/plain","Image not found");return;}
  WiFiClient client=server.client();
  client.print("HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nCache-Control: no-store\r\nContent-Length: ");
  client.print(length); client.print("\r\nContent-Disposition: "); client.print(download?"attachment":"inline");
  client.print("; filename=\""); client.print(name); client.print("\"\r\nConnection: close\r\n\r\n");
  if(!writeFileBytes(client,f))client.stop(); closeRead(f);
}
void handleLogo(){
  if(captureBusy()){sendBusy();return;}
  File f=SD_MMC.open("/logo.png",FILE_READ);
  if(!f||f.isDirectory()){if(f)f.close();server.send(404,"text/plain","Logo not found");return;}
  server.streamFile(f,"image/png");f.close();
}
void setup(){
  Serial.begin(115200);delay(1000);
  Serial.println("ALTAIR: initializing SD card");
  if(!SD_MMC.begin("/sdcard",true)||SD_MMC.cardType()==CARD_NONE){Serial.println("ERROR: SD card unavailable");while(true)delay(1000);}
  Serial.printf("SD card ready: %u MB\n",(unsigned)(SD_MMC.cardSize()/(1024*1024)));
  stateMutex=xSemaphoreCreateMutex();
  sdMutex=xSemaphoreCreateMutex();
  if(!stateMutex||!sdMutex){Serial.println("ERROR: mutex allocation failed");while(true)delay(1000);}
  if(!enoughSpace()||!createMission()){Serial.println("ERROR: insufficient space or cannot create mission");while(true)delay(1000);}

  // 2. Initialize camera.
  camera_config_t config = {};

  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;

  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;

  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;

  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_VGA;
  config.jpeg_quality = 12;
  config.fb_count = 1;
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;

  if (psramFound()) {
    config.fb_location = CAMERA_FB_IN_PSRAM;
    Serial.println("PSRAM detected");
  } else {
    config.fb_location = CAMERA_FB_IN_DRAM;
    config.frame_size = FRAMESIZE_QVGA;
    Serial.println("PSRAM not detected; using QVGA");
  }

  esp_err_t result = esp_camera_init(&config);

  if (result != ESP_OK) {
    Serial.printf("ERROR: Camera initialization failed: 0x%x\n", result);
    appendText(joinPath(missionDir,"mission_log.txt"),"status=ERROR\nreason=Camera initialization failed\n");
    while (true) delay(1000);
  }

  Serial.println("Camera initialized successfully");
  appendText(joinPath(missionDir,"mission_log.txt"),String("resolution=")+(psramFound()?"640x480":"320x240")+"\njpeg_quality=12\n");


  // Wi-Fi is optional for acquisition: a failed AP does not stop SD capture.
  WiFi.mode(WIFI_AP);
  bool wifiOK=WiFi.softAP(AP_SSID.c_str(),AP_PASSWORD);
  if(wifiOK){
    server.on("/",HTTP_GET,handleRoot);
    server.on("/status",HTTP_GET,handleStatus);
    server.on("/latest",HTTP_GET,handleLatest);
    server.on("/missions",HTTP_GET,handleMissions);
    server.on("/capture",HTTP_GET,handleCapture);
    server.on("/list",HTTP_GET,handleList);
    server.on("/manifest",HTTP_GET,handleManifest);
    server.on("/logo",HTTP_GET,handleLogo);
    server.on("/download-all",HTTP_GET,handleDownloadAll);
    server.on("/view",HTTP_GET,[](){handleSavedImage(false);});
    server.on("/download",HTTP_GET,[](){handleSavedImage(true);});
    server.begin();
    serverReady = true;
    Serial.printf("Wi-Fi: %s\nPassword: %s\nDashboard: http://%s\n",AP_SSID.c_str(),AP_PASSWORD,WiFi.softAPIP().toString().c_str());
  }else{Serial.println("WARNING: Wi-Fi startup failed; automatic SD capture will continue");}
  Serial.printf("Mission: %s; interval=%lu ms; continuous capture until power off\n",missionDir.c_str(),(unsigned long)AUTO_INTERVAL_MS);
  // Keep the camera acquisition task independent of the HTTP loop.
  if(xTaskCreate(captureTask,"altairCapture",8192,nullptr,2,nullptr)!=pdPASS){missionStartMs=millis();finishMission("Cannot start capture task",true);}
}
void loop(){if(serverReady)server.handleClient();delay(1);}
