// ALTAIR SHARED NANO SETTINGS - protocol v2
// Keep the flight and ground Nano copies identical. ESP32 v1.3 does not use this file.
//
// Options:
//   TEAM_ID: packet identity, 0..255; flight, receiver and MC filter must match.
//   RF_HZ: assigned LoRa channel in Hz; 433800000 means 433.8 MHz.
//   RF_BW / RF_SF / RF_CR / RF_SYNC: matching radio settings at both ends.
//   RF_TX_AUTHORIZED: true allows flight radio transmission; false disables it.
//   AUTHORIZED_HEXSTAR_PROFILE: false selects 8 dBm / 10% duty ceiling;
//                              true selects 17 dBm / 12% with separate approval.
//   SAMPLE_MS / TELEMETRY_MS: sensor and radio scheduling intervals in ms.
//   THUMBNAILS_ENABLED: legacy UART/LoRa image chunks; not Wi-Fi photos.
//   CAMERA_MODE and DASHBOARD_MODE are selected in the Nano sketches.
//
// Current assignment: team 2, channel 433.8 MHz. Other settings are unchanged.

#pragma once
#include <Arduino.h>
#include <math.h>
#include <string.h>
// =============================================================
// SHARED SETTINGS — keep this file IDENTICAL in the two Nano folders.
// Change the values here, then copy Protocol.h to the other Nano folder. ESP v1.3 does not use it.
// Wire protocol remains version 2, compatible with v1.1.
// =============================================================
// Team identity for Nano telemetry.


const uint8_t TEAM_ID = 2;
const uint8_t PROTOCOL = 2, MAGIC = 0xA7, CHUNK_BYTES = 64;

// Assigned LoRa frequency in Hz.
const long RF_HZ = 433800000L;
// Keep SF7/BW125k/CR4/5 unless range tests justify a coordinated change.
const long RF_BW = 125000L;
const uint8_t RF_SF = 7, RF_CR = 5, RF_SYNC = 0x12;
const uint16_t RF_PREAMBLE = 8;

// Transmit power and duty profile (see option guide above).
// The true option requires explicit authorization of BOTH power and duty cycle.
const bool AUTHORIZED_HEXSTAR_PROFILE = false;
const int8_t RF_DBM = AUTHORIZED_HEXSTAR_PROFILE ? 17 : 8;
constexpr float RF_DUTY = AUTHORIZED_HEXSTAR_PROFILE ? 0.12f : 0.10f;
// Working budget is below the ceiling to leave a safety margin.
constexpr uint16_t RF_WORK_PERMILLE = AUTHORIZED_HEXSTAR_PROFILE ? 112 : 92;
// Allow flight radio transmission.
// Only enable after confirming applicable spectrum/airborne/event authorization.
const bool RF_TX_AUTHORIZED = true;
const uint32_t AIR_CAP_US = 350000;

// Scheduling intervals in milliseconds.
// 1200 ms is selected for BOTH profiles; leave at 1200 for image airtime.
const uint32_t SAMPLE_MS = 500, TELEMETRY_MS = 1200, UART_BAUD = 9600;
// Legacy thumbnail support; unrelated to ESP32 Wi-Fi downloads.
// Requires compatible legacy camera UART firmware.
const bool THUMBNAILS_ENABLED = true;
// Keep 1200-byte wire limit for old v1.1 ESP compatibility.
// New ESP tries to target 512 bytes, but JPEG overhead may exceed that.
const uint16_t THUMB_MAX_BYTES = 1200, THUMB_TARGET_BYTES = 512;
const uint32_t CAMERA_LINK_TIMEOUT_MS = 5000;
const uint32_t ONE_WAY_CHUNK_MS = 9000;
// CHANGE CAMERA_MODE in each sketch, not here.
enum CameraMode : uint8_t { STANDALONE, ONE_WAY, TWO_WAY, AUTO_DETECT };

static_assert(RF_DUTY>0 && RF_DUTY<=1,"duty fraction must be (0,1]");
static_assert(RF_SF>=7 && RF_SF<=12,"SF7..12 only");
static_assert(RF_CR>=5 && RF_CR<=8,"CR denominator 5..8");
static_assert(RF_BW==125000 || RF_BW==250000 || RF_BW==500000,"supported BW");
enum DashboardMode : uint8_t { HEXSTAR, ALTAIR };
enum : uint8_t { T_TELEM=1,T_STATUS_REQUEST=2,T_THUMB_REQUEST=3,T_STATUS=4,T_CHUNK=5,T_EMPTY=6,T_RF_TELEM=7 };
enum : uint16_t { F_BMP=1,F_DHT=2,F_IMU=4,F_RADIO=8,F_CAMERA_LINK=16,F_RF_ENABLED=32 };
enum : uint8_t { C_CAMERA=1,C_SD=2,C_PSRAM=4,C_WDT=8 };
struct __attribute__((packed)) Header { uint8_t magic,version,type,team; };
struct __attribute__((packed)) Telemetry {
  Header h; uint32_t boot,sample,ms,txSequence; uint16_t flags; uint8_t reset;
  float temperature,pressurePa,altitude,gx,gy,gz,ax,ay,az,humidity,vcc;
  uint32_t cameraBoot,imagesSaved,imagesFailed,backupDrops,uartDrops;
  uint16_t cameraAge; uint8_t cameraFlags;
};
// Radio only: original sensor fields encoded at bounded resolution; full floats stay on UART/SD.
// Pressure in Pa, 2-Pa steps above 30000; temperature .01 C; gyro 2 dps; accel .02 g;
// humidity .5%; Vcc .025 V; camera age 500 ms (rounded down); sample/camera boot lower 16 bits. Sentinel values represent unavailable data.
struct __attribute__((packed)) RadioTelemetry {
  Header h; uint32_t boot,txSequence,ms; uint16_t sample,cameraBoot;
  uint8_t flags,reset; int16_t temp; uint16_t pressure;
  int8_t gx,gy,gz,ax,ay,az; uint8_t humidity,vcc;
  uint16_t saved; uint8_t failed,backupDrops,uartDrops,cameraAgeFlags;
};
static_assert(sizeof(RadioTelemetry)==40,"RF wire layout mismatch");
inline int8_t quant8(float v,float step){if(!isfinite(v))return -128;float q=roundf(v/step);return (int8_t)(q>127?127:q< -127?-127:q);}
inline uint8_t quantU8(float v,float step){if(!isfinite(v)||v<0)return 255;float q=roundf(v/step);return (uint8_t)(q>254?254:q);}
inline uint8_t count8(uint32_t n){return n>255?255:n;}
inline float deq8(int8_t n,float step){return n==-128?NAN:n*step;}
inline float deqU8(uint8_t n,float step){return n==255?NAN:n*step;}
inline RadioTelemetry compact(const Telemetry& t){
  RadioTelemetry r={};r.h={MAGIC,PROTOCOL,T_RF_TELEM,TEAM_ID};r.boot=t.boot;r.txSequence=t.txSequence;r.sample=t.sample;r.ms=t.ms;r.cameraBoot=t.cameraBoot;
  r.flags=t.flags;r.reset=t.reset;r.temp=isfinite(t.temperature)&&t.temperature>=-40&&t.temperature<=85?(int16_t)roundf(t.temperature*100):-32768;
  r.pressure=isfinite(t.pressurePa)&&t.pressurePa>=30000&&t.pressurePa<=110000?(uint16_t)roundf((t.pressurePa-30000)/2):65535;
  r.gx=quant8(t.gx,2);r.gy=quant8(t.gy,2);r.gz=quant8(t.gz,2);r.ax=quant8(t.ax,.02f);r.ay=quant8(t.ay,.02f);r.az=quant8(t.az,.02f);
  r.humidity=quantU8(t.humidity,.5f);r.vcc=quantU8(t.vcc,.025f);
  r.saved=t.imagesSaved>65535?65535:t.imagesSaved;r.failed=count8(t.imagesFailed);r.backupDrops=count8(t.backupDrops);r.uartDrops=count8(t.uartDrops);
  r.cameraAgeFlags=((t.cameraAge==65535||t.cameraAge>=7500?15:t.cameraAge/500)<<4)|(t.cameraFlags&15);return r;
}
inline Telemetry expand(const RadioTelemetry& r){
  Telemetry t={};t.h={MAGIC,PROTOCOL,T_TELEM,TEAM_ID};t.boot=r.boot;t.txSequence=r.txSequence;t.sample=r.sample;t.ms=r.ms;t.cameraBoot=r.cameraBoot;
  t.flags=r.flags;t.reset=r.reset;t.temperature=r.temp==-32768?NAN:r.temp/100.0f;t.pressurePa=r.pressure==65535?NAN:30000.0f+2.0f*r.pressure;
  t.altitude=isfinite(t.pressurePa)?44330.0f*(1-powf(t.pressurePa/101325.0f,.1903f)):NAN;
  t.gx=deq8(r.gx,2);t.gy=deq8(r.gy,2);t.gz=deq8(r.gz,2);t.ax=deq8(r.ax,.02f);t.ay=deq8(r.ay,.02f);t.az=deq8(r.az,.02f);
  t.humidity=deqU8(r.humidity,.5f);t.vcc=deqU8(r.vcc,.025f);t.imagesSaved=r.saved;t.imagesFailed=r.failed;t.backupDrops=r.backupDrops;t.uartDrops=r.uartDrops;
  t.cameraAge=(r.cameraAgeFlags>>4)==15?65535:(r.cameraAgeFlags>>4)*500U;t.cameraFlags=r.cameraAgeFlags&15;return t;
}
struct __attribute__((packed)) Request { Header h; uint16_t token; };
struct __attribute__((packed)) CameraStatus {
  Header h; uint16_t token; uint32_t boot,saved,failed,backupDrops,ms; uint8_t flags,reset;
};
struct __attribute__((packed)) Chunk {
  Header h; uint16_t token; uint32_t boot,image; uint16_t offset,total;
  uint8_t count; uint8_t data[CHUNK_BYTES];
};
// Reject malformed/overlapping chunks before copying them or displaying them.
inline bool validChunk(const Chunk& c) {
  if (!c.total || c.total > THUMB_MAX_BYTES || c.offset >= c.total ||
      c.offset % CHUNK_BYTES != 0) return false;
  uint16_t remaining = c.total - c.offset;
  uint8_t expected = remaining < CHUNK_BYTES ? remaining : CHUNK_BYTES;
  return c.count == expected;
}
// One slot on the Nano, with a persistent last accepted key for UART repeats.
// Do not advance the key for a rejected (busy) chunk: a later repeat may fit.
struct ChunkKey {
  bool known = false;
  uint32_t boot = 0, image = 0;
  uint16_t offset = 0;
  bool alreadyAccepted(const Chunk& c) const {
    return known && boot == c.boot &&
      (c.image < image || (c.image == image && c.offset <= offset));
  }
  void remember(const Chunk& c) {
    known = true; boot = c.boot; image = c.image; offset = c.offset;
  }
};
static_assert(sizeof(Telemetry)==90,"wire layout mismatch");
static_assert(sizeof(Chunk)==83,"wire layout mismatch");
inline Header header(uint8_t type){ Header h={MAGIC,PROTOCOL,type,TEAM_ID};return h; }
inline bool validHeader(const uint8_t* p,uint8_t n){return n>=4&&p[0]==MAGIC&&p[1]==PROTOCOL&&p[3]==TEAM_ID;}
inline uint16_t crc16(const uint8_t* p,size_t n){uint16_t c=0xFFFF;while(n--){c^=(uint16_t)*p++<<8;for(uint8_t b=0;b<8;b++)c=c&0x8000?(c<<1)^0x1021:c<<1;}return c;}
// UART: A5 5A length payload CRC16-CCITT little endian. Length is included in CRC.
struct FrameParser {
  uint8_t state=0,len=0,pos=0,data[96];uint16_t crc=0;uint32_t at=0,bad=0;
  bool feed(uint8_t b,uint32_t now){
    if(state && now-at>150){state=0;bad++;}at=now;
    switch(state){
      case 0: if(b==0xA5)state=1;break;
      case 1: state=b==0x5A?2:(b==0xA5?1:0);break;
      case 2: if(b<4||b>sizeof(data)){state=0;bad++;}else{len=b;pos=0;state=3;}break;
      case 3: data[pos++]=b;if(pos==len)state=4;break;
      case 4: crc=b;state=5;break;
      case 5: {crc|=(uint16_t)b<<8;state=0;uint16_t expected=0xFFFF;for(uint8_t i=0;i<=len;i++){expected^=(uint16_t)(i==0?len:data[i-1])<<8;for(uint8_t b=0;b<8;b++)expected=expected&0x8000?(expected<<1)^0x1021:expected<<1;}
        if(crc==expected&&validHeader(data,len))return true;
        bad++;break;}
    }return false;
  }
};
struct FrameTx {
  uint8_t bytes[101],len=0,pos=0;
  bool busy()const{return pos<len;}
  bool set(const void* p,uint8_t n){if(busy()||n>96)return false;bytes[0]=0xA5;bytes[1]=0x5A;bytes[2]=n;memcpy(bytes+3,p,n);uint16_t c=crc16(bytes+2,n+1);bytes[n+3]=c;bytes[n+4]=c>>8;len=n+5;pos=0;return true;}
};
inline uint32_t airtimeMs(uint8_t payload){
  const float symbol=(float)(1UL<<RF_SF)/RF_BW;
  const uint8_t de=symbol>0.016f?1:0;
  float blocks=ceilf((8.0f*payload-4*RF_SF+28+16)/(4.0f*(RF_SF-2*de)));
  if(blocks<0)blocks=0;
  return (uint32_t)ceilf(1000*symbol*(RF_PREAMBLE+4.25f+8+blocks*RF_CR))+2; // conservative margin
}
// Credit starts at zero (also after reboot). Charge before transmission. At working
// rate r, any interval T consumes at most r*T+350ms; confirm applicable averaging rules.
struct AirtimeBudget {
  uint32_t credit=0,last=0;
  void begin(uint32_t now){credit=0;last=now;}
  void update(uint32_t now){uint32_t dt=now-last;last=now;if(dt>10000)dt=10000;
    uint32_t add=dt*RF_WORK_PERMILLE;credit=credit+add>AIR_CAP_US?AIR_CAP_US:credit+add;}
  bool can(uint32_t air,uint32_t reserve=0)const{return credit>=(air+reserve)*1000UL;}
  void charge(uint32_t air){uint32_t cost=air*1000UL;credit=credit>=cost?credit-cost:0;}
};
inline bool due(uint32_t now,uint32_t deadline){return (int32_t)(now-deadline)>=0;}
inline void legacy(Print& p,const Telemetry& t){
  p.print(t.temperature,2);p.print(',');p.print(t.pressurePa/100.0f,2);p.print(',');p.print(t.altitude,2);
  const float values[]={t.gx,t.gy,t.gz,t.ax,t.ay,t.az};
  for(uint8_t i=0;i<6;i++){p.print(',');p.print(values[i],2);}
  p.print(F(",0.000000,0.000000,"));p.print(t.humidity,2);p.print(',');p.print(t.vcc,2);p.print(',');p.println(TEAM_ID);
}

inline void altairCamera(Print& p,const Telemetry& t){
  p.print(F("C,"));p.print(t.cameraBoot);p.print(',');p.print(t.imagesSaved);p.print(',');p.print(t.imagesFailed);p.print(',');p.print(t.cameraFlags);
  p.print(',');p.print(t.cameraAge);p.print(',');p.print(t.backupDrops);p.print(',');p.println(t.uartDrops);
}
