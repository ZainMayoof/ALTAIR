#include "../../Altair_Flight_Nano/Protocol.h"
#include <cassert>
#include <cstdio>
int main(){
  Telemetry t={};t.h=header(T_TELEM);t.boot=42;t.sample=123;t.txSequence=567;t.ms=2500;t.cameraBoot=7;t.flags=F_BMP|F_DHT|F_IMU|F_CAMERA_LINK;t.temperature=27.53;t.pressurePa=101925;t.altitude=0;t.gx=12.3;t.gy=-12.3;t.gz=NAN;t.ax=.08;t.ay=-.33;t.az=1;t.humidity=51.5;t.vcc=4.9;t.imagesSaved=43;t.imagesFailed=2;t.cameraAge=850;t.cameraFlags=3;
  RadioTelemetry r=compact(t);Telemetry u=expand(r);
  assert(sizeof(r)==40&&sizeof(Chunk)==83&&sizeof(Telemetry)==90);
  assert(u.boot==42&&u.txSequence==567&&u.sample==123&&u.ms==2500&&u.cameraBoot==7);
  assert(fabs(u.temperature-t.temperature)<.011&&fabs(u.pressurePa-t.pressurePa)<=1);
  assert(fabs(u.gx-t.gx)<=1&&fabs(u.gy-t.gy)<=1&&isnan(u.gz));
  assert(fabs(u.ay-t.ay)<=.011&&fabs(u.humidity-t.humidity)<.26&&fabs(u.vcc-t.vcc)<.013);
  assert(u.cameraAge==500&&u.cameraFlags==3&&u.imagesSaved==43&&u.imagesFailed==2);
  t.temperature=t.pressurePa=t.humidity=t.vcc=NAN;t.cameraAge=65535;t.flags=0;u=expand(compact(t));
  assert(isnan(u.temperature)&&isnan(u.pressurePa)&&isnan(u.altitude)&&isnan(u.humidity)&&isnan(u.vcc)&&u.cameraAge==65535);
  FrameTx tx;FrameParser rx;assert(tx.set(&t,sizeof(t)));bool got=false;for(int i=0;i<tx.len;i++)got=rx.feed(tx.bytes[i],i);assert(got&&rx.len==sizeof(t)&&memcmp(rx.data,&t,sizeof(t))==0);
  FrameParser corrupted;tx.bytes[20]^=1;got=false;for(int i=0;i<tx.len;i++)got=corrupted.feed(tx.bytes[i],i);assert(!got&&corrupted.bad==1);
  assert(crc16((const uint8_t*)"123456789",9)==0x29b1);
  assert(airtimeMs(sizeof(RadioTelemetry))==85&&airtimeMs(sizeof(Chunk))==151);
  AirtimeBudget b;b.begin(100);assert(!b.can(85));b.update(1100);assert(b.can(85));b.charge(85);assert(!b.can(85));b.update(10000);assert(b.credit==AIR_CAP_US);assert(b.can(151,85));b.charge(151);assert(b.can(85));
  // Validate chunk boundaries and duplicate suppression, including a new camera boot.
  Chunk c={};c.h=header(T_CHUNK);c.boot=5;c.image=1;c.total=130;c.count=64;
  assert(validChunk(c));ChunkKey key;assert(!key.alreadyAccepted(c));key.remember(c);assert(key.alreadyAccepted(c));
  c.offset=64;assert(validChunk(c)&&!key.alreadyAccepted(c));key.remember(c);
  c.offset=0;assert(key.alreadyAccepted(c));c.offset=128;c.count=2;assert(validChunk(c));
  c.count=3;assert(!validChunk(c));c.count=2;c.offset=129;assert(!validChunk(c));
  c.offset=128;c.boot=6;assert(!key.alreadyAccepted(c));c.total=1201;assert(!validChunk(c));
  printf("Host header assertions PASS; RF telemetry %zu B / %lu ms, image chunk %zu B / %lu ms.\n",sizeof(r),(unsigned long)airtimeMs(sizeof(r)),sizeof(Chunk),(unsigned long)airtimeMs(sizeof(Chunk)));
}
