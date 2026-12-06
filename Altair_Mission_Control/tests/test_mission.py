import sys,time,io,zipfile,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from protocol import Parser
from store import Store
from app import create_app,Station
from fastapi.testclient import TestClient
FRAME=['28.40,1013.82,-4.75,0.00,0.00,8.00,0.72,0.14,0.76,0.000000,0.000000,58.00,4.35,9','M,44,1280,3074,1536536,47,40,0,0,0,0','C,0,0,0,0,65535,0,0','R,-73,9.8']
def parse(lines=FRAME):
 p=Parser();return [r for l in lines if (r:=p.feed(l,1.0))]
def test_actual_frame():
 [(kind,p)]=parse();assert kind=='packet' and p['sequence']==1280 and p['boot']==44 and p['rssi']==-73 and p['camera_age']==65535 and p['raw_frame']==FRAME
 assert p['pressure']==1013.82 and p['flags']==47 and p['sample']==3074

def test_malformed_and_recover():
 r=parse([FRAME[0],FRAME[2],FRAME[3],*FRAME]);assert [k for k,_ in r]==['error','error','packet']
 assert parse([FRAME[0].replace('28.40','inf')])[0][0]=='error'
 assert parse([FRAME[0].replace(',9',',8')])[0][0]=='error'

def test_nan():
 [(kind,p)]=parse([FRAME[0].replace('28.40','nan'),*FRAME[1:]]);assert p['temperature'] is None

def test_chunks_and_archive(tmp_path):
 s=Store(tmp_path/'test.db');sid=s.create('Camera','serial');raw=b'\xff\xd8'+b'a'*68+b'\xff\xd9';total=len(raw)
 for off in [64,0,0]:
  chunk=raw[off:off+64];[(kind,p)]=parse([f'I,7,8,{off},{total},{chunk.hex()}']);assert kind=='chunk';s.chunk(sid,p)
  if off==64:assert s.jpeg(sid,7,8) is None
 assert s.jpeg(sid,7,8)==raw and s.images(sid)[0]['complete'];assert s.images(sid)[0]['chunks']==2
 assert parse(['I,7,8,1,72,AA'])[0][0]=='error'
 z=zipfile.ZipFile(io.BytesIO(s.archive(sid)));assert z.read('thumbnails/7_8.jpg')==raw
 s.db.close()

def test_persistence_after_restart(tmp_path):
 path=tmp_path/'test.db';s=Store(path);sid=s.create('Flight','serial');p=parse()[0][1];assert s.packet(sid,p);assert not s.packet(sid,p);s.raw(sid,FRAME[0],1.0);s.db.close()
 t=Store(path);assert t.session(sid)['ended'] and len(t.packets(sid))==1 and t.events(sid)[0]['kind']=='interrupted';assert len(t.raws(sid))==1;t.db.close()

def test_api_demo_exports(tmp_path):
 app=create_app(str(tmp_path/'api.db'))
 with TestClient(app) as c:
  assert c.get('/').status_code==200
  sid=c.post('/api/connect',json={'source':'demo'}).json()['session']
  for _ in range(20):
   if c.get('/api/state').json()['last']:break
   time.sleep(.05)
  assert c.get('/api/state').json()['status']=='demo'
  assert c.post(f'/api/sessions/{sid}/zero',json={}).status_code==200
  assert c.post(f'/api/sessions/{sid}/event',json={'kind':'release'}).status_code==200
  assert c.post('/api/disconnect',json={}).status_code==200
  assert c.get(f'/api/sessions/{sid}').json()['session']['ended']
  assert 'temperature' in c.get(f'/api/sessions/{sid}/export.csv').text
  z=zipfile.ZipFile(io.BytesIO(c.get(f'/api/sessions/{sid}/export.zip').content));assert set(['telemetry.csv','mission.json','raw_serial.log','events.json']).issubset(z.namelist())

def test_sequence_gap_reconnect_and_wrap(tmp_path):
 s=Store(tmp_path/'seq.db');st=Station(s);st.session=s.create('Flight','serial')
 def feed(boot,seq):
  for line in [FRAME[0],f'M,{boot},{seq},1,100,47,1,0,0,0,0',*FRAME[2:]]:st.ingest(st.session,line)
 feed(44,4294967294);feed(44,4294967295);st.parser.reset();feed(44,1);feed(44,1);feed(45,0)
 assert st.last['session_missing']==1 and st.last['session_received']==4 and len(s.packets(st.session))==4;s.db.close()

def test_fake_usb_reconnect(tmp_path,monkeypatch):
 import app as mod
 class Port:
  device='COM7';description='CH340';serial_number='ABC';vid=1;pid=2;location='A'
 class Device:
  def __init__(self,fail): self.fail=fail;self.buf=('\n'.join(FRAME)+'\n').encode() if fail else ('\n'.join([FRAME[0],FRAME[1].replace('1280','1281'),*FRAME[2:]])+'\n').encode();self.closed=False
  @property
  def in_waiting(self):return len(self.buf)
  def read(self,n):
   if self.buf:b=self.buf[:n];self.buf=self.buf[n:];return b
   if self.fail:raise OSError('unplugged')
   time.sleep(.02);return b''
  def close(self):self.closed=True
  def cancel_read(self):pass
 class Serial:
  calls=0
  def Serial(self,*a,**kw):self.calls+=1;return Device(self.calls==1)
 class Ports:
  @staticmethod
  def comports():return [Port()]
 monkeypatch.setattr(mod,'serial',Serial());monkeypatch.setattr(mod,'list_ports',Ports(),raising=False)
 s=Store(tmp_path/'reconnect.db');st=Station(s);sid=st.start('serial','COM7')
 deadline=time.time()+4
 while time.time()<deadline and len(s.packets(sid))<2:time.sleep(.05)
 st.end();assert len(s.packets(sid))==2;assert [e['kind'] for e in s.events(sid)].count('usb_connected')==2;assert any(e['kind']=='usb_disconnected' for e in s.events(sid));s.db.close()
