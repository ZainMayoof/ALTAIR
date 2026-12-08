#include "Protocol.h"
#include "esp_camera.h"
#include "img_converters.h"
#include "SD_MMC.h"
#include "FS.h"
#include <WiFi.h>
#include <Preferences.h>
#include "esp_heap_caps.h"
#include "esp_task_wdt.h"
#include "esp_system.h"
#include "esp_timer.h"

// =============================================================
// CHANGE THESE SETTINGS FOR YOUR TEST OR FLIGHT
// =============================================================
// CHANGE THIS FOR CAMERA WIRING (STANDALONE / ONE_WAY / TWO_WAY / AUTO_DETECT).
// AUTO sends status/chunks unless the Nano is actively polling it.
// TWO_WAY also works with the old v1.1 request-response Nano.
const CameraMode CAMERA_MODE = AUTO_DETECT;
// CHANGE THIS FOR SENSOR BACKUP (true = save CSV; false = images only).
// Two-way sensor data can still tag images even if backup is false.
const bool SENSOR_BACKUP_ENABLED = true;
// CHANGE THIS FOR CAMERA CAPTURE RATE (500 ms = 2 FPS; 1000 ms = 1 FPS).
const uint32_t CAPTURE_MS = 500;
const uint8_t JPEG_QUALITY = 12;
// Thumbnail generation is separate from the full-size capture schedule.
const uint32_t THUMB_INTERVAL_MS = 15000, THUMB_TTL_MS = 180000;
const uint32_t BACKUP_FLUSH_MS = 2000;
const uint32_t STATUS_INTERVAL_MS = 2000;
// =============================================================
// INTERNAL STATE
// =============================================================
struct ReceivedSample {Telemetry t;uint32_t receivedMs;};
struct ThumbJob {uint8_t* jpeg;size_t length;uint32_t image;};
QueueHandle_t sampleQueue,thumbQueue;
SemaphoreHandle_t thumbMutex;
portMUX_TYPE stateMux=portMUX_INITIALIZER_UNLOCKED;
CameraStatus state={};ReceivedSample latest={},previous={};bool haveLatest=false,havePrevious=false;
FrameParser parser;FrameTx uartTx;
uint32_t cameraBoot=0;
uint32_t lastPollAt=0;
bool havePoll=false, thumbnailWorkerReady=false, sensorLogOK=false;
// Retain the current push chunk so one-way transmission can repeat it.
Chunk pushChunk={};
bool pushValid=false;
uint32_t nextPush=0, nextRepeat=0, nextStatus=0;
uint8_t* thumbnail=nullptr;size_t thumbLength=0,thumbOffset=0;uint32_t thumbImage=0,thumbAt=0;
bool cameraOK=false,sdOK=false;
char folder[40]={};uint32_t segment=0,imageID=0;

void statusFlag(uint8_t flag,bool on){portENTER_CRITICAL(&stateMux);if(on)state.flags|=flag;else state.flags&=~flag;portEXIT_CRITICAL(&stateMux);}
void countFailure(){portENTER_CRITICAL(&stateMux);state.failed++;portEXIT_CRITICAL(&stateMux);}
void countDrop(){portENTER_CRITICAL(&stateMux);state.backupDrops++;portEXIT_CRITICAL(&stateMux);}
bool appendLine(const char* name,const char* line){
  char path[80];snprintf(path,sizeof(path),"%s/%s",folder,name);File f=SD_MMC.open(path,FILE_APPEND);
  if(!f)return false;size_t n=strlen(line);bool ok=f.write((const uint8_t*)line,n)==n;f.flush();ok=ok&&!f.getWriteError();f.close();return ok;
}
void storageFailed(){sdOK=false;sensorLogOK=false;statusFlag(C_SD,false);}
bool mountSD(){
  SD_MMC.end();if(!SD_MMC.begin("/sdcard",true)||SD_MMC.cardType()==CARD_NONE)return false;
  // Never resume or overwrite an old folder, even after card reinsertion or NVS reset.
  bool made=false;for(uint16_t i=0;i<1000;i++){
    snprintf(folder,sizeof(folder),"/F%08lX_%03lu",(unsigned long)cameraBoot,(unsigned long)segment++);
    if(!SD_MMC.exists(folder)){made=SD_MMC.mkdir(folder);break;}
  }if(!made)return false;
  sensorLogOK = SENSOR_BACKUP_ENABLED && CAMERA_MODE != STANDALONE && appendLine("sensors.csv","camera_boot,rx_ms,nano_boot,sample,sample_ms,tx_sequence_snapshot,flags,reset,temp_c,pressure_pa,alt_std_m,gx_dps,gy_dps,gz_dps,ax_g,ay_g,az_g,humidity_pct,nano_vcc,uart_drops\n");
  if(!appendLine("images.csv","image,frame_ms,save_start_ms,bytes,nano_boot,sample,sample_ms,rx_ms,rx_age_ms_lower_bound,pressure_pa,alt_std_m,association_fresh\n"))return false;
  char boot[180];snprintf(boot,sizeof(boot),"camera_boot=%lu\nreset_reason=%u\nprotocol=2\nVGA_JPEG_quality=%u\ncapture_target_ms=%lu\n",(unsigned long)cameraBoot,(unsigned)esp_reset_reason(),JPEG_QUALITY,(unsigned long)CAPTURE_MS);
  return appendLine("boot.txt",boot);
}
bool startCamera(){
  if(!psramFound())return false;
  camera_config_t c={};c.ledc_channel=LEDC_CHANNEL_0;c.ledc_timer=LEDC_TIMER_0;
  c.pin_d0=5;c.pin_d1=18;c.pin_d2=19;c.pin_d3=21;c.pin_d4=36;c.pin_d5=39;c.pin_d6=34;c.pin_d7=35;
  c.pin_xclk=0;c.pin_pclk=22;c.pin_vsync=25;c.pin_href=23;c.pin_sccb_sda=26;c.pin_sccb_scl=27;c.pin_pwdn=32;c.pin_reset=-1;
  c.xclk_freq_hz=20000000;c.pixel_format=PIXFORMAT_JPEG;c.frame_size=FRAMESIZE_VGA;c.jpeg_quality=JPEG_QUALITY;
  c.fb_count=2;c.fb_location=CAMERA_FB_IN_PSRAM;c.grab_mode=CAMERA_GRAB_LATEST;
  if(esp_camera_init(&c)!=ESP_OK){esp_camera_deinit();return false;}
  sensor_t* s=esp_camera_sensor_get();
  if(!s||s->set_exposure_ctrl(s,1)!=0||s->set_whitebal(s,1)!=0||s->set_gain_ctrl(s,1)!=0){esp_camera_deinit();return false;}
  s->set_brightness(s,0);s->set_contrast(s,0);s->set_saturation(s,0);
  return true;
}
// =============================================================
// SD BACKUP — batch sensor records; never disable image capture for CSV errors.
// =============================================================
void flushSensorBackup() {
  if (!SENSOR_BACKUP_ENABLED || CAMERA_MODE == STANDALONE) return;
  if (!uxQueueMessagesWaiting(sampleQueue)) return;
  File f;
  if (sdOK && sensorLogOK) {
    char path[80];
    snprintf(path, sizeof(path), "%s/sensors.csv", folder);
    f = SD_MMC.open(path, FILE_APPEND);
  }
  bool ok = bool(f);
  uint8_t written = 0;
  ReceivedSample r;
  for (uint8_t i=0; i<8 && xQueueReceive(sampleQueue, &r, 0)==pdTRUE; i++) {
    if (!ok) { countDrop(); continue; }
    const Telemetry& t = r.t;
    char row[512];
    int n=snprintf(row,sizeof(row),"%lu,%lu,%lu,%lu,%lu,%lu,%u,%u,%.2f,%.0f,%.2f,%.3f,%.3f,%.3f,%.4f,%.4f,%.4f,%.2f,%.3f,%lu\n",
      (unsigned long)cameraBoot,(unsigned long)r.receivedMs,(unsigned long)t.boot,(unsigned long)t.sample,(unsigned long)t.ms,(unsigned long)t.txSequence,t.flags,t.reset,
      t.temperature,t.pressurePa,t.altitude,t.gx,t.gy,t.gz,t.ax,t.ay,t.az,t.humidity,t.vcc,(unsigned long)t.uartDrops);
    if (n<=0 || n>=int(sizeof(row)) || f.write((const uint8_t*)row,n)!=size_t(n)) {
      countDrop(); ok=false;
    } else written++;
  }
  if (f) {
    f.flush();
    if (f.getWriteError()) { while (written--) countDrop(); ok=false; }
    f.close();
  }
  // Retry the CSV on the next batch if its header was created. Image and SD
  // health are determined by their own writes; a CSV error alone is not fatal.
}

// =============================================================
// CAPTURE — save complete VGA JPEG first, then its metadata.
// =============================================================
void captureImage(){
  uint32_t saveStart=millis();uint32_t id=++imageID;
  camera_fb_t* fb=esp_camera_fb_get();
  if(!fb){countFailure();cameraOK=false;statusFlag(C_CAMERA,false);esp_camera_deinit();return;}
  uint32_t frameMs=uint64_t(fb->timestamp.tv_sec)*1000+fb->timestamp.tv_usec/1000;
  // Driver timestamps and millis() use ESP monotonic boot time; no UTC/GPS clock.
  ReceivedSample r;bool linked;
  portENTER_CRITICAL(&stateMux);r=latest;linked=haveLatest;
  if(linked&&int32_t(frameMs-r.receivedMs)<0&&havePrevious){r=previous;}
  portEXIT_CRITICAL(&stateMux);
  uint32_t age=frameMs-r.receivedMs;
  bool fresh=linked&&int32_t(frameMs-r.receivedMs)>=0&&age<1000&&(r.t.flags&F_BMP);
  char name[32],path[80];snprintf(name,sizeof(name),"IMG%010lu.jpg",(unsigned long)id);snprintf(path,sizeof(path),"%s/%s",folder,name);
  bool ok=false;
  if(sdOK&&fb->format==PIXFORMAT_JPEG&&fb->len>=4&&fb->buf[0]==0xFF&&fb->buf[1]==0xD8&&fb->buf[fb->len-2]==0xFF&&fb->buf[fb->len-1]==0xD9){
    File f=SD_MMC.open(path,FILE_WRITE);
    if(f){ok=f.write(fb->buf,fb->len)==fb->len;f.flush();ok=ok&&!f.getWriteError();f.close();
      File check=SD_MMC.open(path,FILE_READ);ok=ok&&check&&check.size()==fb->len;check.close();}
    if(!ok){SD_MMC.remove(path);storageFailed();}
  }
  if(ok){
    portENTER_CRITICAL(&stateMux);state.saved++;portEXIT_CRITICAL(&stateMux);
    char row[320];int n=snprintf(row,sizeof(row),"%s,%lu,%lu,%u,%lu,%lu,%lu,%lu,%ld,%.0f,%.2f,%u\n",name,(unsigned long)frameMs,(unsigned long)saveStart,(unsigned)fb->len,
      (unsigned long)(linked?r.t.boot:0),(unsigned long)(linked?r.t.sample:0),(unsigned long)(linked?r.t.ms:0),(unsigned long)(linked?r.receivedMs:0),
      fresh?(long)age:-1L,fresh?r.t.pressurePa:NAN,fresh?r.t.altitude:NAN,fresh);
    if(n<=0||n>=int(sizeof(row))||!appendLine("images.csv",row)){countFailure();storageFailed();}
    static uint32_t lastThumb=0;
    bool canGenerate=false;
    if (THUMBNAILS_ENABLED && CAMERA_MODE!=STANDALONE && thumbnailWorkerReady &&
        fb->width==640 && fb->height==480 &&
        (!lastThumb || saveStart-lastThumb>=THUMB_INTERVAL_MS) &&
        uxQueueMessagesWaiting(thumbQueue)==0 && xSemaphoreTake(thumbMutex,0)==pdTRUE) {
      canGenerate = !thumbnail || millis()-thumbAt>=THUMB_TTL_MS;
      xSemaphoreGive(thumbMutex);
    }
    if (canGenerate) {
      lastThumb=saveStart;uint8_t* copy=(uint8_t*)heap_caps_malloc(fb->len,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
      if(copy){memcpy(copy,fb->buf,fb->len);ThumbJob job={copy,fb->len,id};if(xQueueSend(thumbQueue,&job,0)!=pdTRUE)free(copy);}
    }
  }else countFailure();
  esp_camera_fb_return(fb);
}
void storageTask(void*){
  bool watched=esp_task_wdt_add(nullptr)==ESP_OK;
  statusFlag(C_WDT,watched);
  uint32_t nextCapture=millis(),retrySD=0,retryCamera=0,nextBackup=millis()+BACKUP_FLUSH_MS;
  for(;;){
    if(watched)esp_task_wdt_reset();uint32_t now=millis();
    if(!sdOK&&due(now,retrySD)){retrySD=now+10000;sdOK=mountSD();statusFlag(C_SD,sdOK);}
    if(!cameraOK&&due(now,retryCamera)){retryCamera=now+10000;cameraOK=startCamera();statusFlag(C_CAMERA,cameraOK);}
    if(cameraOK&&due(millis(),nextCapture)){nextCapture=millis()+CAPTURE_MS;captureImage();}
    if (due(millis(),nextBackup)) {
      nextBackup=millis()+BACKUP_FLUSH_MS;
      flushSensorBackup();
    }
    vTaskDelay(pdMS_TO_TICKS(2));
  }
}
void thumbnailTask(void*){
  // Separate low-priority core: image conversion never runs in capture or UART task.
  uint8_t* rgb=(uint8_t*)heap_caps_malloc(640*480*3,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  uint8_t* small=(uint8_t*)heap_caps_malloc(64*48*3,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  for(;;){ThumbJob job;if(xQueueReceive(thumbQueue,&job,portMAX_DELAY)!=pdTRUE)continue;
    bool occupied=true;
    if(xSemaphoreTake(thumbMutex,pdMS_TO_TICKS(10))==pdTRUE){occupied=thumbnail&&millis()-thumbAt<THUMB_TTL_MS;xSemaphoreGive(thumbMutex);}
    if(!occupied&&rgb&&small&&fmt2rgb888_bounded(job.jpeg,job.length,PIXFORMAT_JPEG,rgb,640*480*3)){
      for(unsigned y=0;y<48;y++)for(unsigned x=0;x<64;x++)memcpy(small+(y*64+x)*3,rgb+((y*480/48)*640+x*640/64)*3,3);
      uint8_t* out=nullptr;size_t n=0;
      bool encoded=fmt2jpg(small,64*48*3,64,48,PIXFORMAT_RGB888,25,&out,&n);
      if (!encoded || n>THUMB_TARGET_BYTES) {
        uint8_t* smaller=nullptr; size_t m=0;
        bool retry=fmt2jpg(small,64*48*3,64,48,PIXFORMAT_RGB888,10,&smaller,&m);
        if (retry && m>0 && (!encoded || !n || m<n)) {
          free(out); out=smaller; n=m; encoded=true;
        } else free(smaller);
      }
      if(encoded&&n>0&&n<=THUMB_MAX_BYTES){
        if(xSemaphoreTake(thumbMutex,pdMS_TO_TICKS(10))==pdTRUE){free(thumbnail);thumbnail=out;thumbLength=n;thumbOffset=0;thumbImage=job.image;thumbAt=millis();out=nullptr;xSemaphoreGive(thumbMutex);}
      }free(out);
    }free(job.jpeg);vTaskDelay(1);
  }
}
// =============================================================
// CAMERA UART — preserve v1.1 request/response and add token-zero broadcasts.
// =============================================================
bool queueStatus(uint16_t token) {
  CameraStatus s;
  portENTER_CRITICAL(&stateMux); s=state; portEXIT_CRITICAL(&stateMux);
  s.h=header(T_STATUS); s.token=token; s.ms=millis();
  s.backupDrops+=parser.bad;
  return uartTx.set(&s,sizeof(s));
}

// Copy one fragment to the UART buffer; full JPEG stays on SD.
// A two-way request can be serviced only when the Nano has radio capacity.
// A one-way fragment is repeated at the UART level, NOT on LoRa.
bool queueNewChunk(uint16_t token, Chunk* copyForRepeats) {
  if (!THUMBNAILS_ENABLED || !thumbnailWorkerReady || uartTx.busy()) return false;
  if (xSemaphoreTake(thumbMutex,0)!=pdTRUE) return false;
  bool sent=false;
  if (thumbnail && millis()-thumbAt>=THUMB_TTL_MS) {
    free(thumbnail); thumbnail=nullptr;
  }
  if (thumbnail && thumbOffset<thumbLength) {
    Chunk c={};
    c.h=header(T_CHUNK); c.token=token; c.boot=cameraBoot; c.image=thumbImage;
    c.offset=thumbOffset; c.total=thumbLength;
    c.count=min(size_t(CHUNK_BYTES),thumbLength-thumbOffset);
    memcpy(c.data,thumbnail+thumbOffset,c.count);
    sent=uartTx.set(&c,sizeof(c));
    if (sent) {
      if (copyForRepeats) *copyForRepeats=c;
      thumbOffset+=c.count;
      if (thumbOffset==thumbLength) { free(thumbnail); thumbnail=nullptr; }
    }
  }
  xSemaphoreGive(thumbMutex);
  return sent;
}

void handleFrame() {
  if (CAMERA_MODE==STANDALONE || CAMERA_MODE==ONE_WAY) return;
  if (parser.data[2]==T_TELEM && parser.len==sizeof(Telemetry)) {
    ReceivedSample r;
    memcpy(&r.t,parser.data,sizeof(r.t)); r.receivedMs=millis();
    portENTER_CRITICAL(&stateMux);
    previous=latest; havePrevious=haveLatest; latest=r; haveLatest=true;
    portEXIT_CRITICAL(&stateMux);
    if (SENSOR_BACKUP_ENABLED && xQueueSend(sampleQueue,&r,0)!=pdTRUE) countDrop();
    return;
  }
  if (parser.len!=sizeof(Request) || uartTx.busy()) return;
  Request request;
  memcpy(&request,parser.data,sizeof(request));
  if (!request.token) return;
  if (request.h.type==T_STATUS_REQUEST) {
    if (queueStatus(request.token)) { havePoll=true; lastPollAt=millis(); }
  } else if (request.h.type==T_THUMB_REQUEST) {
    havePoll=true; lastPollAt=millis();
    // If auto mode just switched from broadcast to polling, offer the last
    // push chunk once. The Nano ignores it if it already accepted that offset.
    if (pushValid) {
      Chunk c=pushChunk; c.token=request.token;
      if (uartTx.set(&c,sizeof(c))) { pushValid=false; return; }
    }
    if (!queueNewChunk(request.token,nullptr)) {
      Request empty={header(T_EMPTY),request.token}; uartTx.set(&empty,sizeof(empty));
    }
  }
}

void pollBroadcast(uint32_t now) {
  if (CAMERA_MODE==STANDALONE || CAMERA_MODE==TWO_WAY || uartTx.busy()) return;
  if (CAMERA_MODE==AUTO_DETECT && havePoll && now-lastPollAt<CAMERA_LINK_TIMEOUT_MS) return;
  // Status remains available even when thumbnails are disabled.
  if (due(now,nextStatus)) {
    if (queueStatus(0)) nextStatus=now+STATUS_INTERVAL_MS;
    return;
  }
  if (!THUMBNAILS_ENABLED) return;
  // One chunk every 9 s, repeated about every 1.5 s. This is slower than
  // two-way polling but gives a busy Nano multiple chances to accept it.
  if (due(now,nextPush)) {
    if (queueNewChunk(0,&pushChunk)) {
      pushValid=true; nextPush=now+ONE_WAY_CHUNK_MS; nextRepeat=now+1500;
    } else { pushValid=false; nextPush=now+250; }
  } else if (pushValid && due(now,nextRepeat)) {
    if (uartTx.set(&pushChunk,sizeof(pushChunk))) nextRepeat=now+1500;
  }
}

// =============================================================
// STARTUP AND MAIN LOOP
// =============================================================
void setup(){
  Serial.setRxBufferSize(2048);Serial.begin(UART_BAUD);WiFi.mode(WIFI_OFF);
  Preferences p;bool opened=p.begin("altair-v1",false);uint32_t old=opened?p.getUInt("boot",0):0;
  cameraBoot=old+1;if(!opened||p.putUInt("boot",cameraBoot)!=sizeof(uint32_t))cameraBoot=esp_random();if(opened)p.end();
  state.h=header(T_STATUS);state.boot=cameraBoot;state.reset=esp_reset_reason();if(psramFound())state.flags|=C_PSRAM;
  sampleQueue=xQueueCreate(32,sizeof(ReceivedSample));thumbQueue=xQueueCreate(1,sizeof(ThumbJob));thumbMutex=xSemaphoreCreateMutex();
  if(!sampleQueue||!thumbQueue||!thumbMutex){delay(1000);ESP.restart();}
  esp_task_wdt_config_t config={};config.timeout_ms=10000;config.idle_core_mask=0;config.trigger_panic=true;
  if(esp_task_wdt_init(&config)==ESP_ERR_INVALID_STATE)esp_task_wdt_reconfigure(&config);
  esp_task_wdt_add(nullptr);
  if (THUMBNAILS_ENABLED && CAMERA_MODE!=STANDALONE) {
    thumbnailWorkerReady=xTaskCreatePinnedToCore(thumbnailTask,"thumbnail",8192,nullptr,1,nullptr,0)==pdPASS;
  }
  if(xTaskCreatePinnedToCore(storageTask,"capture_sd",8192,nullptr,2,nullptr,1)!=pdPASS){delay(1000);ESP.restart();}
}
void loop() {
  esp_task_wdt_reset();
  if (CAMERA_MODE==STANDALONE) { delay(1); return; }
  uint16_t n=0;
  while (Serial.available() && n++<256) {
    if (parser.feed(Serial.read(),millis())) handleFrame();
  }
  pollBroadcast(millis());
  // Binary UART only. Do not add Serial.println() diagnostics here.
  while (uartTx.busy() && Serial.availableForWrite()>0) {
    Serial.write(uartTx.bytes[uartTx.pos++]);
  }
  delay(1);
}
