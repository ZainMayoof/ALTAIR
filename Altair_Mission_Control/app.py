"""Local ground station server. Run with start.bat; bind to localhost only."""
import asyncio, os, time, threading, math, io, csv, json
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from protocol import Parser
from store import Store
try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial=None
ROOT=Path(__file__).resolve().parent
class Station:
    def __init__(self,store):
        self.store=store;self.lock=threading.RLock();self.session=None;self.port=None;self.source=None;self.usb=False;self.error=None;self.last=None;self.stop=None;self.worker=None;self.device=None;self.parser=Parser();self.revision=0;self.identity=None;self.seq_state={};self.rf_lost=False
    def ports(self):
        if serial is None:return []
        return [dict(port=p.device,description=p.description,serial=p.serial_number,vid=p.vid,pid=p.pid,location=p.location) for p in list_ports.comports()]
    def start(self,source,port=None,team=2):
        with self.lock:
            if self.session is not None:raise ValueError('Stop the current session first')
            self.identity=None
            if source=='serial':
                if serial is None:raise ValueError('PySerial is missing. Run setup.bat.')
                self.identity=next((p for p in self.ports() if p['port']==port),None)
                if not self.identity:raise ValueError('Select an available serial port')
            self.session=self.store.create('Demo session' if source=='demo' else 'Mission '+time.strftime('%Y-%m-%d %H:%M:%S'),source)
            self.source=source;self.port=port;self.usb=False;self.error=None;self.last=None;self.parser=Parser(team);self.seq_state={};self.rf_lost=False;self.stop=threading.Event();self.revision+=1
            self.store.event(self.session,'start',source);self.worker=threading.Thread(target=self.run,args=(self.session,self.stop),daemon=True);self.worker.start();return self.session
    def ingest(self,s,line):
        with self.lock:
            if s!=self.session:return
            now=time.time();self.store.raw(s,line,now);result=self.parser.feed(line,now)
            if not result:return
            kind,p=result
            if kind=='packet':
                # Ground receiver counters can reset on USB reconnect. Track sequence across it.
                boot=p['boot']; seq=p['sequence']; prior=self.seq_state.get(boot)
                if prior is None: self.seq_state[boot]=[seq,0,1]
                else:
                    delta=(seq-prior[0])&0xffffffff
                    if delta==0 or delta>=2**31:return
                    prior[0]=seq;prior[1]+=delta-1;prior[2]+=1
                p['session_missing']=sum(x[1] for x in self.seq_state.values());p['session_received']=sum(x[2] for x in self.seq_state.values())
                if self.store.packet(s,p):
                    if self.rf_lost:self.store.event(s,'rf_restored','Telemetry resumed');self.rf_lost=False
                    self.last=p;self.revision+=1
            elif kind=='chunk':
                try:self.store.chunk(s,p);self.revision+=1
                except ValueError as e:self.store.event(s,'invalid_chunk',str(e))
            elif kind=='boot':self.store.event(s,'flight_boot',str(p));self.revision+=1
            elif kind=='notice':self.store.event(s,'receiver_notice',p);self.revision+=1
            elif kind=='error':self.store.event(s,'parse_error',p);self.revision+=1
    def run(self,s,stop):
        if self.source=='demo':
            i=0; start=time.monotonic()
            while not stop.is_set():
                t=time.monotonic()-start;h=max(0,90-t*1.8);pressure=1013.25*(1-h/44330)**(1/.1903)
                lines=[f'{26+math.sin(t/7):.2f},{pressure:.2f},{h:.2f},2,0,8,{.1*math.sin(t):.2f},0.14,0.98,0,0,58,4.33,2',f'M,1,{i},{i*2},{int(t*1000)},47,{i+1},0,0,0,0','C,0,0,0,0,65535,0,0',f'R,{-73+int(3*math.sin(t/3))},{9.5+math.sin(t):.1f}']
                for line in lines:self.ingest(s,line)
                i+=1;stop.wait(1.2)
            return
        while not stop.is_set():
            device=None
            try:
                # Match USB serial number if one exists, otherwise only retry the selected port.
                ports=self.ports(); ident=self.identity or {}; wanted=self.port
                if ident.get('serial'):
                    matches=[p for p in ports if p['serial']==ident['serial'] and p['vid']==ident['vid'] and p['pid']==ident['pid']]
                    if len(matches)==1:wanted=matches[0]['port']
                else:
                    match=next((p for p in ports if p['port']==wanted),None)
                    if not match or any(ident.get(k)!=match.get(k) for k in ('vid','pid','location')):raise OSError('Waiting for selected USB device')
                device=serial.Serial(wanted,115200,timeout=.25)
                with self.lock:
                    self.device=device;self.usb=True;self.port=wanted;self.error=None;self.parser.reset();self.store.event(s,'usb_connected',wanted);self.revision+=1
                buffer=bytearray()
                while not stop.is_set():
                    data=device.read(min(4096,max(1,device.in_waiting)))
                    if not data:
                        with self.lock:
                            if self.last and not self.rf_lost and time.time()-self.last['received_at']>=5:
                                self.rf_lost=True;self.store.event(s,'rf_signal_lost','No telemetry for 5 seconds');self.revision+=1
                        continue
                    buffer.extend(data)
                    while b'\n' in buffer:
                        line,_,rest=buffer.partition(b'\n');buffer=bytearray(rest);self.ingest(s,line.decode('ascii',errors='replace').strip())
                    if len(buffer)>2048:buffer.clear();self.parser.reset();self.store.event(s,'parse_error','oversized partial line')
            except Exception as e:
                with self.lock:
                    if self.usb:self.store.event(s,'usb_disconnected',str(e))
                    self.usb=False;self.error=str(e);self.parser.reset();self.revision+=1
            finally:
                if device:
                    try:device.close()
                    except Exception:pass
                with self.lock:self.device=None;self.usb=False
            stop.wait(2)
    def end(self):
        with self.lock:
            if self.session is None:return
            s=self.session;self.stop.set();worker=self.worker;dev=self.device
            if dev:
                try:dev.cancel_read()
                except Exception:pass
        if worker:worker.join(3)
        with self.lock:
            self.store.event(s,'stop');self.store.end(s);self.session=None;self.source=None;self.usb=False;self.last=None;self.revision+=1
    def state(self):
        with self.lock:
            age=time.time()-self.last['received_at'] if self.last else None
            status='standby' if self.session is None else ('demo' if self.source=='demo' else 'disconnected' if not self.usb else 'receiving' if age is not None and age<5 else 'signal lost' if age is not None else 'waiting')
            return dict(session=self.session,source=self.source,port=self.port,usb=self.usb,status=status,last=self.last,age=age,error=self.error,revision=self.revision,recording=self.session is not None)

def create_app(db_path=None):
    path=db_path or os.environ.get('ALTAIR_DB') or str(ROOT/'data'/'missions.sqlite3');Path(path).parent.mkdir(parents=True,exist_ok=True)
    store=Store(path);station=Station(store)
    @asynccontextmanager
    async def lifespan(app):
        yield
        station.end();store.db.close()
    api=FastAPI(title='Altair Mission Control',lifespan=lifespan);api.state.station=station;api.state.store=store
    class Connect(BaseModel):
        source:str='serial';port:str|None=None;team:int=2
    class Label(BaseModel):
        name:str
    class Event(BaseModel):
        kind:str
    def exists(s):
        v=store.session(s)
        if not v:raise HTTPException(404,'Session not found')
        return v
    @api.get('/api/ports')
    def ports():return {'ports':station.ports(),'serial_available':serial is not None}
    @api.get('/api/state')
    def state():return station.state()
    @api.post('/api/connect')
    def connect(body:Connect):
        if body.source not in ('serial','demo') or not 0<=body.team<=255 or (body.source=='demo' and body.team!=2):raise HTTPException(400,'Invalid source or team')
        try:return {'session':station.start(body.source,body.port,body.team)}
        except ValueError as e:raise HTTPException(400,str(e))
    @api.post('/api/disconnect')
    def disconnect():station.end();return {'ok':True}
    @api.get('/api/sessions')
    def sessions():return store.sessions()
    @api.get('/api/sessions/{s}')
    def session(s:int):return {'session':exists(s),'packets':store.packets(s),'events':store.events(s),'images':store.images(s)}
    @api.get('/api/sessions/{s}/live')
    def live(s:int,all:bool=False):return {'session':exists(s),'packets':store.packets(s,None if all else 1800),'events':store.events(s),'images':store.images(s),'raw':store.raws(s)}
    @api.post('/api/sessions/{s}/rename')
    def rename(s:int,b:Label):
        exists(s);name=b.name.strip()[:100]
        if not name:raise HTTPException(400,'Name required')
        store.rename(s,name);return {'ok':True}
    @api.post('/api/sessions/{s}/event')
    def event(s:int,b:Event):
        exists(s)
        if station.session!=s or b.kind not in ('armed','release','landing','recovery','mark'):raise HTTPException(400,'Invalid event or inactive session')
        store.event(s,b.kind,'Operator marker');station.revision+=1;return {'ok':True}
    @api.post('/api/sessions/{s}/zero')
    def zero(s:int):
        exists(s);p=store.packets(s,5);v=[x['pressure'] for x in p if x['pressure'] is not None and x['flags']&1]
        if station.session!=s or not v or not station.last or time.time()-station.last['received_at']>=5:raise HTTPException(400,'No valid live pressure')
        store.baseline(s,sum(v)/len(v));store.event(s,'altitude_zero','Mean of last valid pressure samples');station.revision+=1;return {'ok':True}
    @api.get('/api/sessions/{s}/images/{b}/{i}.jpg')
    def image(s:int,b:int,i:int):
        exists(s);data=store.jpeg(s,b,i)
        if data is None:raise HTTPException(404,'Thumbnail incomplete')
        return Response(data,media_type='image/jpeg')
    @api.get('/api/sessions/{s}/export.csv')
    def export_csv(s:int):exists(s);return Response(store.csv(s),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="altair-{s}.csv"'})
    @api.get('/api/sessions/{s}/export.zip')
    def export_zip(s:int):exists(s);return Response(store.archive(s),media_type='application/zip',headers={'Content-Disposition':f'attachment; filename="altair-{s}.zip"'})
    @api.websocket('/ws')
    async def ws(websocket:WebSocket):
        origin=websocket.headers.get('origin')
        if origin and origin not in ('http://127.0.0.1:8765','http://localhost:8765'):
            await websocket.close(code=1008);return
        await websocket.accept()
        try:
            while True:await websocket.send_json(station.state());await asyncio.sleep(.75)
        except (WebSocketDisconnect,RuntimeError):pass
    api.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
    @api.get('/')
    def home():return FileResponse(ROOT/'static'/'index.html')
    return api

app=create_app()
