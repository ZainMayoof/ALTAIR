#include "Protocol.h"
#include <Wire.h>
#include <SPI.h>
#include <LoRa.h>
#include <SoftwareSerial.h>
#include <DHT.h>
#include <EEPROM.h>
#include <avr/wdt.h>
#include <avr/io.h>

// =============================================================
// CHANGE THESE SETTINGS FOR YOUR TEST OR FLIGHT
// =============================================================

// CHANGE THIS FOR USB OUTPUT (true = send to laptop; false = RF only).
const bool WIRED_OUTPUT = false;
const uint32_t WIRED_INTERVAL_MS = 1000;
// CHANGE THIS FOR DASHBOARD (HEXSTAR = 9600; ALTAIR = 115200).
const DashboardMode DASHBOARD_MODE = HEXSTAR;
// CHANGE THIS FOR CAMERA WIRING:
// STANDALONE = no UART; ONE_WAY = D7 RX only; TWO_WAY = D7/D8;
// AUTO_DETECT = discover either direction and recover if the link drops.
const CameraMode CAMERA_MODE = AUTO_DETECT;
// CHANGE THIS FOR SENSOR DATA TO ESP (true = altitude/backup; false = status/images only).
// The ESP's SENSOR_BACKUP_ENABLED setting independently controls SD logging.
const bool SEND_SENSOR_DATA = true;
// Leave disabled until the LED circuit and physical pin have been verified.
// D13 is SPI SCK, not a readiness LED. D5 is only a candidate.
#define READY_LED_PIN -1
#define READY_LED_PIN_VERIFIED 0
#if READY_LED_PIN >= 0
static_assert(READY_LED_PIN_VERIFIED && READY_LED_PIN==5,"Verify D5 physically before enabling LED");
#endif
// =============================================================
// INTERNAL STATE — no routine configuration below this line.
// =============================================================
uint8_t resetCause __attribute__((section(".noinit")));
void earlyWatchdogOff(void) __attribute__((naked,section(".init3")));
void earlyWatchdogOff(void){resetCause=MCUSR;MCUSR=0;wdt_disable();}
SoftwareSerial camera(7,8);
DHT dht(6,DHT11);
Telemetry sampleData, completedSample;
CameraStatus cameraState={};
FrameParser parser; FrameTx uartTx;
Chunk pendingChunk; bool chunkReady=false;
ChunkKey acceptedChunk;
uint32_t twoWayAt=0;
bool haveTwoWay=false;
volatile bool txDone=false;
void onRadioDone(){txDone=true;}
bool radioOK=false,txActive=false,bmpOK=false,imuOK=false,waiting=false;
uint8_t requestedType=0,bmpStep=0;
uint16_t requestToken=0;
uint32_t bootID=0,sampleSeq=0,radioSeq=0,uartDrops=0;
uint32_t nextSample=0,nextRadio=0,nextRecovery=0,nextDht=0,nextStatus=0;
uint32_t requestAt=0,statusAt=0,txAt=0,txAir=0,bmpAt=0;
uint32_t chunkAt=0;
AirtimeBudget budget;
uint32_t nextWired=0,nextTxNotBefore=0;
const uint32_t THUMB_MAX_AGE_MS=180000;
float humidity=NAN;
const uint8_t BMP_OSS=3;
// BMP180 calibration, OSS=3 (ultra-high resolution). Transactions are checked; failed readings never reused.
int16_t ac1,ac2,ac3,b1,b2,mb,mc,md;
uint16_t ac4,ac5,ac6,ut;
bool readRegs(uint8_t addr,uint8_t reg,uint8_t *v,uint8_t n){
  Wire.clearWireTimeoutFlag();Wire.beginTransmission(addr);Wire.write(reg);
  if(Wire.endTransmission(false)!=0)return false;
  if(Wire.requestFrom(addr,n)!=n)return false;
  for(uint8_t i=0;i<n;i++)v[i]=Wire.read();
  return !Wire.getWireTimeoutFlag();
}
bool writeReg(uint8_t addr,uint8_t reg,uint8_t value){
  Wire.clearWireTimeoutFlag();Wire.beginTransmission(addr);Wire.write(reg);Wire.write(value);
  return Wire.endTransmission()==0&&!Wire.getWireTimeoutFlag();
}
uint16_t be16(const uint8_t *p){return ((uint16_t)p[0]<<8)|p[1];}
bool initBmp(){
  uint8_t id,cal[22];if(!readRegs(0x77,0xD0,&id,1)||id!=0x55||!readRegs(0x77,0xAA,cal,22))return false;
  ac1=be16(cal);ac2=be16(cal+2);ac3=be16(cal+4);ac4=be16(cal+6);ac5=be16(cal+8);ac6=be16(cal+10);
  b1=be16(cal+12);b2=be16(cal+14);mb=be16(cal+16);mc=be16(cal+18);md=be16(cal+20);
  return ac4!=0&&ac4!=65535&&ac5!=0&&ac5!=65535;
}
// Accept WHO_AM_I 0x68 or 0x70 (verified hardware fix).
bool initImu(){uint8_t id;return readRegs(0x68,0x75,&id,1)&&(id==0x68||id==0x70)&&writeReg(0x68,0x6B,0)&&writeReg(0x68,0x1B,0)&&writeReg(0x68,0x1C,0);}
bool compensate(uint32_t up){
  int32_t x1=((int32_t(ut)-ac6)*ac5)>>15;
  int32_t den=x1+md;if(!den)return false;
  int32_t x2=(int32_t(mc)*2048)/den,b5=x1+x2;
  float temp=((b5+8)>>4)/10.0f;
  int32_t b6=b5-4000;
  // 64-bit intermediate products prevent corrupt calibration from overflowing products.
  x1=(int64_t(b2)*((int64_t(b6)*b6)>>12))>>11;
  x2=(int64_t(ac2)*b6)>>11;
  int32_t b3=((int32_t(ac1)*4+x1+x2)*(1L<<BMP_OSS)+2)/4;
  x1=(int64_t(ac3)*b6)>>13;x2=(int64_t(b1)*((int64_t(b6)*b6)>>12))>>16;
  int32_t x3=(x1+x2+2)>>2;
  if(x3+32768<=0||int32_t(up)<b3)return false;
  uint32_t b4=(uint64_t(ac4)*uint32_t(x3+32768))>>15;if(!b4)return false;
  uint64_t b7=uint64_t(int32_t(up)-b3)*(50000UL>>BMP_OSS);
  int32_t p=(b7*2)/b4;
  if(p<20000||p>130000)return false;
  x1=(int64_t(p>>8)*(p>>8)*3038)>>16;x2=(-7357L*p)>>16;
  p+=(x1+x2+3791)>>4;
  if(p<30000||p>110000||temp< -40||temp>85)return false;
  sampleData.temperature=temp;sampleData.pressurePa=p;
  sampleData.altitude=44330.0f*(1-powf(p/101325.0f,0.1903f));
  sampleData.flags|=F_BMP;return true;
}
float supplyVoltage(){
  ADMUX=_BV(REFS0)|_BV(MUX3)|_BV(MUX2)|_BV(MUX1);delayMicroseconds(2000);
  ADCSRA|=_BV(ADSC);uint32_t start=micros();
  while(ADCSRA&_BV(ADSC)){if(micros()-start>3000)return NAN;}
  uint16_t raw=ADC;return raw?1125.3f/raw:NAN;
}
uint32_t newBoot(){
  // Wear-levelled 16-slot journal: sequence, complement, commit byte last.
  uint32_t best=0;int slot=-1;
  for(uint8_t i=0;i<16;i++){uint32_t n,c;EEPROM.get(i*9,n);EEPROM.get(i*9+4,c);
    if(EEPROM.read(i*9+8)==0xA5&&n==~c&&(slot<0||int32_t(n-best)>0)){best=n;slot=i;}}
  uint8_t target=(slot+1)%16;uint32_t n=best+1,c=~n;
  EEPROM.update(target*9+8,0);EEPROM.put(target*9,n);EEPROM.put(target*9+4,c);EEPROM.update(target*9+8,0xA5);return n;
}
void initRadio(){
  LoRa.setPins(10,9,2);radioOK=LoRa.begin(RF_HZ);
  if(radioOK){LoRa.setSpreadingFactor(RF_SF);LoRa.setSignalBandwidth(RF_BW);LoRa.setCodingRate4(RF_CR);
    LoRa.setPreambleLength(RF_PREAMBLE);LoRa.setSyncWord(RF_SYNC);LoRa.setTxPower(RF_DBM);LoRa.enableCrc();LoRa.onTxDone(onRadioDone);LoRa.idle();}
}
void publishSample(){
  sampleData.h=header(T_TELEM);sampleData.boot=bootID;sampleData.sample=++sampleSeq;
  sampleData.txSequence=radioSeq;sampleData.reset=resetCause;sampleData.humidity=humidity;
  if(isfinite(humidity))sampleData.flags|=F_DHT;
  if(radioOK)sampleData.flags|=F_RADIO;
  if(RF_TX_AUTHORIZED)sampleData.flags|=F_RF_ENABLED;
  uint32_t age=millis()-statusAt;bool fresh=statusAt&&age<CAMERA_LINK_TIMEOUT_MS;
  if(fresh)sampleData.flags|=F_CAMERA_LINK;
  sampleData.cameraBoot=cameraState.boot;sampleData.imagesSaved=cameraState.saved;
  sampleData.imagesFailed=cameraState.failed;sampleData.backupDrops=cameraState.backupDrops;
  sampleData.cameraFlags=fresh?cameraState.flags:0;
  sampleData.cameraAge=fresh?min(age,65534UL):65535;sampleData.uartDrops=uartDrops+parser.bad;
  completedSample=sampleData;
  // Do not push backup frames into an absent ESP; status discovery is periodic.
  if (SEND_SENSOR_DATA && CAMERA_MODE != STANDALONE &&
      CAMERA_MODE != ONE_WAY && haveTwoWay &&
      millis() - twoWayAt < CAMERA_LINK_TIMEOUT_MS && fresh) {
    if (!uartTx.set(&completedSample, sizeof(completedSample))) uartDrops++;
  }
  if(WIRED_OUTPUT&&due(millis(),nextWired)){
    nextWired=millis()+WIRED_INTERVAL_MS;legacy(Serial,completedSample);
    if(DASHBOARD_MODE==ALTAIR){Serial.print(F("W,"));Serial.print(bootID);Serial.print(',');Serial.print(sampleSeq);Serial.print(',');Serial.print(completedSample.ms);Serial.print(',');Serial.println(completedSample.flags);altairCamera(Serial,completedSample);
      Serial.print(F("L,"));
      Serial.println(haveTwoWay && millis()-twoWayAt<CAMERA_LINK_TIMEOUT_MS ? 2 : fresh ? 1 : 0);
    }
  }
}
void startSample(uint32_t now){
  sampleData.ms=now;sampleData.flags=0;sampleData.temperature=sampleData.pressurePa=sampleData.altitude=NAN;
  sampleData.gx=sampleData.gy=sampleData.gz=sampleData.ax=sampleData.ay=sampleData.az=NAN;
  if(due(now,nextDht)){nextDht=now+2000;humidity=dht.readHumidity();if(humidity<0||humidity>100)humidity=NAN;}
  sampleData.vcc=supplyVoltage();
  if(imuOK){uint8_t b[14];imuOK=readRegs(0x68,0x3B,b,14);
    if(imuOK){sampleData.ax=int16_t(be16(b))/16384.0f;sampleData.ay=int16_t(be16(b+2))/16384.0f;sampleData.az=int16_t(be16(b+4))/16384.0f;
      sampleData.gx=int16_t(be16(b+8))/131.0f;sampleData.gy=int16_t(be16(b+10))/131.0f;sampleData.gz=int16_t(be16(b+12))/131.0f;sampleData.flags|=F_IMU;}}
  if(bmpOK&&writeReg(0x77,0xF4,0x2E)){bmpStep=1;bmpAt=millis()+5;}else{bmpOK=false;publishSample();}
}
void pollBmp(uint32_t now){
  if(!bmpStep||!due(now,bmpAt))return;uint8_t b[3];
  if(bmpStep==1){if(readRegs(0x77,0xF6,b,2)&&writeReg(0x77,0xF4,0x34+(BMP_OSS<<6))){ut=be16(b);bmpStep=2;bmpAt=millis()+26;return;}bmpOK=false;}
  else{bmpOK=readRegs(0x77,0xF6,b,3)&&compensate((((uint32_t)b[0]<<16)|((uint16_t)b[1]<<8)|b[2])>>(8-BMP_OSS));}
  bmpStep=0;publishSample();
}
// =============================================================
// CAMERA UART — one-way broadcasts or token-matched two-way requests.
// =============================================================
void acceptCameraChunk(const Chunk& incoming, uint32_t now) {
  if (!THUMBNAILS_ENABLED || !RF_TX_AUTHORIZED || !radioOK) return;
  if (!validChunk(incoming)) { uartDrops++; return; }
  if (acceptedChunk.alreadyAccepted(incoming)) return;
  // One pending slot protects the Nano's 2 KB SRAM. Never overwrite it.
  // A one-way sender repeats each chunk; if busy, wait for its next copy.
  if (chunkReady) return;
  if (acceptedChunk.known && acceptedChunk.boot == incoming.boot &&
      acceptedChunk.image == incoming.image &&
      incoming.offset > acceptedChunk.offset + CHUNK_BYTES) uartDrops++;
  pendingChunk = incoming;
  acceptedChunk.remember(incoming);
  chunkReady = true;
  chunkAt = now;
}

void pollUart() {
  if (CAMERA_MODE == STANDALONE) return;
  uint32_t now = millis();
  uint8_t count = 0;
  if (camera.overflow()) uartDrops++;
  while (camera.available() && count++ < 64) {
    if (!parser.feed(camera.read(), millis()) || parser.len < 6) continue;
    uint8_t type = parser.data[2];
    uint16_t token;
    memcpy(&token, parser.data + 4, 2);
    bool reply = waiting && token != 0 && token == requestToken;
    bool broadcast = token == 0 && CAMERA_MODE != TWO_WAY;
    if (type == T_STATUS && parser.len == sizeof(CameraStatus) &&
        (broadcast || (reply && requestedType == T_STATUS_REQUEST))) {
      memcpy(&cameraState, parser.data, sizeof(cameraState));
      statusAt = millis();
      if (reply) {
        waiting = false; requestedType = 0;
        haveTwoWay = true;
        twoWayAt = statusAt;
      }
    } else if (type == T_CHUNK && parser.len == sizeof(Chunk) &&
        (broadcast || (reply && requestedType == T_THUMB_REQUEST))) {
      Chunk incoming;
      memcpy(&incoming, parser.data, sizeof(incoming));
      acceptCameraChunk(incoming, millis());
      if (reply) { waiting = false; requestedType = 0; }
    } else if (type == T_EMPTY && reply && requestedType == T_THUMB_REQUEST) {
      waiting = false; requestedType = 0;
    }
  }
  // Explicit one-way mode never drives Nano TX. No resistor divider needed.
  if (CAMERA_MODE == ONE_WAY) return;
  now = millis();
  if (haveTwoWay && now - twoWayAt >= CAMERA_LINK_TIMEOUT_MS) haveTwoWay = false;
  // SoftwareSerial is half-duplex in practice. Send one byte per loop.
  if (uartTx.busy()) {
    camera.write(uartTx.bytes[uartTx.pos++]);
    if (!uartTx.busy() && requestedType) { waiting = true; requestAt = millis(); }
    return;
  }
  if (waiting && now - requestAt > 180) {
    waiting = false;
    if (haveTwoWay) uartDrops++;
  }
  if (waiting) return;
  requestedType = 0;
  // Avoid new requests during sensor work or a partial incoming frame.
  // A corrupt/truncated frame must not block probes indefinitely.
  if (parser.state && now - parser.at > 150) { parser.state = 0; parser.bad++; }
  if (parser.state || camera.available() || bmpStep || int32_t(nextSample-now)<250) return;
  uint8_t type = 0;
  if (due(now, nextStatus)) {
    type = T_STATUS_REQUEST;
    nextStatus = now + (haveTwoWay ? 1000 : 3000);
  } else if (haveTwoWay && THUMBNAILS_ENABLED && RF_TX_AUTHORIZED &&
             radioOK && !chunkReady &&
             budget.can(airtimeMs(sizeof(Chunk)), airtimeMs(sizeof(RadioTelemetry))) &&
             int32_t(nextRadio-now)>int32_t(airtimeMs(sizeof(Chunk))+280)) {
    type = T_THUMB_REQUEST;
  }
  if (type) {
    if (++requestToken == 0) ++requestToken; // token zero reserved for broadcasts
    Request r = {header(type), requestToken};
    if (uartTx.set(&r, sizeof(r))) requestedType = type;
  }
}

// =============================================================
// RADIO — sensor telemetry always wins over thumbnail fragments.
// =============================================================
bool transmit(const void* p,uint8_t n){
  if(!RF_TX_AUTHORIZED||!radioOK||txActive||!due(millis(),nextTxNotBefore)||!budget.can(airtimeMs(n)))return false;
  if(!LoRa.beginPacket())return false;
  LoRa.write((const uint8_t*)p,n);txDone=false;if(!LoRa.endPacket(true))return false;
  txAir=airtimeMs(n);budget.charge(txAir);txAt=millis();txActive=true;return true;
}
void pollRadio(uint32_t now){
  budget.update(now);
  if(!RF_TX_AUTHORIZED)return;
  if(txActive){
    if(txDone){txActive=false;nextTxNotBefore=now+150;}
    else if(now-txAt>txAir+200){LoRa.sleep();radioOK=false;txActive=false;budget.begin(now);nextTxNotBefore=now+150;}
    return;
  }
  if(due(now,nextRadio)&&sampleSeq){
    completedSample.txSequence=radioSeq;
    RadioTelemetry compactPacket=compact(completedSample);
    if(transmit(&compactPacket,sizeof(compactPacket))){radioSeq++;nextRadio=now+TELEMETRY_MS;}
    return; // telemetry always wins, including when credit is insufficient
  }
  if(chunkReady){uint32_t cost=airtimeMs(sizeof(Chunk));
    if(now-chunkAt>THUMB_MAX_AGE_MS)chunkReady=false;
    else if(int32_t(nextRadio-now)>int32_t(cost+200)&&budget.can(cost,airtimeMs(sizeof(RadioTelemetry)))&&transmit(&pendingChunk,sizeof(pendingChunk)))chunkReady=false;
  }
}
// =============================================================
// STARTUP AND MAIN LOOP
// =============================================================
void setup(){
  wdt_enable(WDTO_8S);bootID=newBoot();if(WIRED_OUTPUT)Serial.begin(DASHBOARD_MODE==HEXSTAR?9600:115200);if (CAMERA_MODE != STANDALONE) {
    camera.begin(UART_BAUD);
    if (CAMERA_MODE == ONE_WAY) pinMode(8, INPUT);
  }Wire.begin();Wire.setWireTimeout(3000,true);dht.begin();
  bmpOK=initBmp();imuOK=initImu();initRadio();
  // No initial airtime credit; reboot does not create a new transmission allowance.
  budget.begin(millis());nextTxNotBefore=millis();
  nextSample=millis();nextRadio=millis();nextRecovery=millis()+5000;
#if READY_LED_PIN >= 0
  pinMode(READY_LED_PIN,OUTPUT);
#endif
}
void loop(){
  pollUart();uint32_t now=millis();pollRadio(now);
  if(!waiting&&!uartTx.busy()){
    pollBmp(now);
    if(!bmpStep&&due(now,nextSample)){nextSample=now+SAMPLE_MS;startSample(now);}
    if(!bmpStep&&due(now,nextRecovery)){nextRecovery=now+5000;if(!bmpOK)bmpOK=initBmp();if(!imuOK)imuOK=initImu();if(!radioOK)initRadio();}
  }
#if READY_LED_PIN >= 0
  digitalWrite(READY_LED_PIN,(sampleData.flags&(F_BMP|F_DHT))==(F_BMP|F_DHT)&&(!RF_TX_AUTHORIZED||radioOK));
#endif
  wdt_reset();
}

