#include "Protocol.h"
#include <SPI.h>
#include <LoRa.h>
#include <avr/wdt.h>
#include <avr/io.h>
// =============================================================
// CHANGE THIS FOR THE DASHBOARD (HEXSTAR = 9600, ALTAIR = 115200).
// HEXSTAR = original CSV only; ALTAIR = extra status, RSSI/SNR and image data.
// Receiver is listen-only. RF power and duty-cycle settings affect flight TX.
// =============================================================
const DashboardMode DASHBOARD_MODE = ALTAIR;
void earlyWatchdogOff(void) __attribute__((naked,section(".init3")));
void earlyWatchdogOff(void){MCUSR=0;wdt_disable();}
uint8_t packet[96];bool radioOK=false,haveSequence=false;
uint32_t lastBoot=0,lastSeq=0,received=0,missing=0,duplicates=0,outOfOrder=0,invalid=0,nextRetry=0;
void initRadio(){
  LoRa.setPins(10,9,2);radioOK=LoRa.begin(RF_HZ);
  if(radioOK){LoRa.setSpreadingFactor(RF_SF);LoRa.setSignalBandwidth(RF_BW);LoRa.setCodingRate4(RF_CR);
    LoRa.setPreambleLength(RF_PREAMBLE);LoRa.setSyncWord(RF_SYNC);LoRa.enableCrc();LoRa.receive();}
}
bool validTelemetry(const Telemetry& t){
  const float v[]={t.temperature,t.pressurePa,t.altitude,t.gx,t.gy,t.gz,t.ax,t.ay,t.az,t.humidity,t.vcc};
  for(uint8_t i=0;i<11;i++)if(isinf(v[i]))return false;
  return (!(t.flags&F_BMP)||(isfinite(t.pressurePa)&&t.pressurePa>=30000&&t.pressurePa<=110000&&isfinite(t.temperature)&&isfinite(t.altitude)))&&
    (!(t.flags&F_DHT)||(isfinite(t.humidity)&&t.humidity>=0&&t.humidity<=100));
}
bool track(const Telemetry& t){
  if(!haveSequence||t.boot!=lastBoot){
    if(haveSequence&&int32_t(t.boot-lastBoot)<0){outOfOrder++;return false;}
    if(DASHBOARD_MODE==ALTAIR){Serial.print(F("B,"));Serial.print(t.boot);Serial.print(',');Serial.println(t.reset);}
    haveSequence=true;lastBoot=t.boot;lastSeq=t.txSequence;received=1;missing=duplicates=outOfOrder=0;return true;
  }
  int32_t delta=t.txSequence-lastSeq;
  if(delta==0){duplicates++;return false;}
  if(delta<0){outOfOrder++;return false;}
  missing+=uint32_t(delta-1);received++;lastSeq=t.txSequence;return true;
}
void telemetry(const Telemetry& t){
  if(!validTelemetry(t)){invalid++;return;}if(!track(t))return;
  legacy(Serial,t);
  if(DASHBOARD_MODE==HEXSTAR)return;
  Serial.print(F("M,"));Serial.print(t.boot);Serial.print(',');Serial.print(t.txSequence);Serial.print(',');Serial.print(t.sample);Serial.print(',');Serial.print(t.ms);
  Serial.print(',');Serial.print(t.flags);Serial.print(',');Serial.print(received);Serial.print(',');Serial.print(missing);Serial.print(',');Serial.print(duplicates);Serial.print(',');Serial.print(outOfOrder);Serial.print(',');Serial.println(invalid);
  Serial.print(F("C,"));Serial.print(t.cameraBoot);Serial.print(',');Serial.print(t.imagesSaved);Serial.print(',');Serial.print(t.imagesFailed);Serial.print(',');Serial.print(t.cameraFlags);
  Serial.print(',');Serial.print(t.cameraAge);Serial.print(',');Serial.print(t.backupDrops);Serial.print(',');Serial.println(t.uartDrops);
  Serial.print(F("R,"));Serial.print(LoRa.packetRssi());Serial.print(',');Serial.println(LoRa.packetSnr(),1);
}
void chunk(const Chunk& c){
  if(!validChunk(c)){invalid++;return;}
  if(DASHBOARD_MODE==HEXSTAR)return;
  Serial.print(F("I,"));Serial.print(c.boot);Serial.print(',');Serial.print(c.image);Serial.print(',');Serial.print(c.offset);Serial.print(',');Serial.print(c.total);Serial.print(',');
  const char hex[]="0123456789ABCDEF";for(uint8_t i=0;i<c.count;i++){Serial.write(hex[c.data[i]>>4]);Serial.write(hex[c.data[i]&15]);}Serial.println();
}
void setup(){wdt_enable(WDTO_8S);Serial.begin(DASHBOARD_MODE==HEXSTAR?9600:115200);initRadio();nextRetry=millis()+5000;if(DASHBOARD_MODE==ALTAIR)Serial.println(F("# ALTAIR Flight v1.2 receiver"));}
void loop(){
  wdt_reset();uint32_t now=millis();
  if(!radioOK){if(due(now,nextRetry)){nextRetry=now+5000;initRadio();}return;}
  int n=LoRa.parsePacket();if(!n)return;
  if(n>int(sizeof(packet))||n<4){while(LoRa.available())LoRa.read();invalid++;return;}
  uint8_t got=0;while(LoRa.available()&&got<n)packet[got++]=LoRa.read();
  if(got!=n||!validHeader(packet,got)){invalid++;return;}
  if(packet[2]==T_RF_TELEM&&got==sizeof(RadioTelemetry)){RadioTelemetry r;memcpy(&r,packet,sizeof(r));Telemetry t=expand(r);telemetry(t);}
  else if(packet[2]==T_CHUNK&&got==sizeof(Chunk)){Chunk c;memcpy(&c,packet,sizeof(c));chunk(c);}
  else invalid++;
}
