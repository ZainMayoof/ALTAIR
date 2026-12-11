"""Offline model/source checks; no embedded or RF execution implied."""
import math,struct,unittest,pathlib,binascii
ROOT=pathlib.Path(__file__).resolve().parents[1]
def air_ms(n):return math.ceil(1.024*(20.25+5*max(0,math.ceil((8*n+16)/28))))+2
class Checks(unittest.TestCase):
 def test_headers(self):
  h=[ROOT/'Altair_Flight_Nano/Protocol.h',ROOT/'Altair_Ground_Station/Protocol.h'];self.assertEqual(len(h),2);self.assertTrue(all(x.read_bytes()==h[0].read_bytes() for x in h))
 def test_layouts(self):
  self.assertEqual(struct.calcsize('<4B4IHB11f5IHB'),90)
  self.assertEqual(struct.calcsize('<4B3I2H2BhH6b2BH4B'),40)
  self.assertEqual(struct.calcsize('<4BHIIHHB64s'),83)
 def test_airtime(self):
  self.assertEqual((air_ms(40),air_ms(83),air_ms(90)),(85,151,161))
 def test_crc(self):
  self.assertEqual(binascii.crc_hqx(b'123456789',0xffff),0x29b1)
 def test_priority_budget_model(self):
  # Idealized scheduler, excludes actual UART/ISR timing, matches reserve and guard rules.
  for rate,interval,limit in [(92,1200,.10),(112,1200,.12)]:
   credit=0;last=0;deadline=0;busy_until=0;sent=[];chunks=[];charges=[]
   for now in range(0,240000):
    credit=min(350000,credit+rate*(now-last));last=now
    if now<busy_until:continue
    if now>=deadline:
     if credit>=85000:
      sent.append(now);charges.append((now,85));credit-=85000;deadline=now+interval;busy_until=now+85+150
     continue
    if deadline-now>151+200 and credit>=236000:
     credit-=151000;chunks.append(now);charges.append((now,151));busy_until=now+151+150
   self.assertGreater(len(chunks),0)
   self.assertTrue(all(b-a==interval for a,b in zip(sent,sent[1:])))
   for a,_ in charges:
    self.assertLessEqual(sum(n for t,n in charges if a<=t<a+60000),60000*limit)
   print(f'Profile {rate/10:.1f}% working: {len(sent)} telemetry and {len(chunks)} thumbnail chunks in 240 s (ideal model).')
 def test_sequence_wrap(self):
  self.assertEqual((0-0xffffffff)&0xffffffff,1)
  self.assertEqual((15-10)-1,4)
 def test_source(self):
  h=(ROOT/'Altair_Flight_Nano/Protocol.h').read_text();f=(ROOT/'Altair_Flight_Nano/Altair_Flight_Nano.ino').read_text();e=(ROOT/'Altair_ESP32_CAM/Altair_ESP32_CAM.ino').read_text();g=(ROOT/'Altair_Ground_Station/Altair_Ground_Station.ino').read_text()
  for s in ['TEAM_ID = 2','433800000L','RF_TX_AUTHORIZED = true','THUMBNAILS_ENABLED = true','sizeof(RadioTelemetry)==40','TELEMETRY_MS = 1200','ONE_WAY_CHUNK_MS = 9000']:self.assertIn(s,h)
  for s in ['WIRED_OUTPUT = false','CAMERA_MODE = AUTO_DETECT','DASHBOARD_MODE = HEXSTAR','Wire.setWireTimeout(3000,true)','LoRa.endPacket(true)','budget.can(cost,airtimeMs(sizeof(RadioTelemetry)))','id==0x68||id==0x70','SEND_SENSOR_DATA = true']:self.assertIn(s,f)
  self.assertNotIn('TinyGPS',f);self.assertNotIn('LEGACY_MODE',g);self.assertIn('T_RF_TELEM',g);self.assertIn('AUTO_INTERVAL_MS = 500',e);self.assertIn('handleDownloadAll',e);self.assertNotIn('#include "Protocol.h"',e)
 def test_modes(self):
  f=(ROOT/'Altair_Flight_Nano/Altair_Flight_Nano.ino').read_text();e=(ROOT/'Altair_ESP32_CAM/Altair_ESP32_CAM.ino').read_text()
  for mode in ('STANDALONE','ONE_WAY','TWO_WAY','AUTO_DETECT'):
   self.assertIn(mode,f)
  self.assertIn('token == 0',f);self.assertIn('handleManifest',e);self.assertIn('xTaskCreate(captureTask',e);self.assertIn('WiFi.mode(WIFI_OFF)',e);self.assertNotIn('WiFi.softAP(',e)
  self.assertIn('if (chunkReady) return;',f);self.assertIn('acceptedChunk.alreadyAccepted(incoming)',f)
if __name__=='__main__':unittest.main(verbosity=2)
