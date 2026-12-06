"""Local persistent archive. Each completed packet is committed before publication."""
import sqlite3,json,time,threading,io,csv,zipfile
from pathlib import Path
from protocol import SENSORS,META,CAMERA
class Store:
    def __init__(self,path):
        self.lock=threading.RLock(); self.db=sqlite3.connect(path,check_same_thread=False); self.db.row_factory=sqlite3.Row
        self.db.executescript('''PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY,name TEXT,source TEXT,started REAL,ended REAL,baseline REAL);
        CREATE TABLE IF NOT EXISTS packets(id INTEGER PRIMARY KEY,session INTEGER,boot INTEGER,seq INTEGER,payload TEXT,UNIQUE(session,boot,seq));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,session INTEGER,at REAL,kind TEXT,detail TEXT);
        CREATE TABLE IF NOT EXISTS raw(id INTEGER PRIMARY KEY,session INTEGER,at REAL,line TEXT);
        CREATE TABLE IF NOT EXISTS chunks(session INTEGER,boot INTEGER,image INTEGER,off INTEGER,total INTEGER,data BLOB,PRIMARY KEY(session,boot,image,off));'''); self.db.commit()
        # An interrupted prior process must not silently masquerade as a live session.
        with self.lock,self.db:
            for r in self.db.execute('SELECT id FROM sessions WHERE ended IS NULL').fetchall():
                self.db.execute('UPDATE sessions SET ended=? WHERE id=?',(time.time(),r['id'])); self.event(r['id'],'interrupted','Recovered after application restart')
    def create(self,name,source):
        with self.lock,self.db: return self.db.execute('INSERT INTO sessions(name,source,started) VALUES(?,?,?)',(name,source,time.time())).lastrowid
    def event(self,s,kind,detail=''):
        if s is None:return
        with self.lock,self.db: self.db.execute('INSERT INTO events(session,at,kind,detail) VALUES(?,?,?,?)',(s,time.time(),kind,detail))
    def end(self,s):
        with self.lock,self.db: self.db.execute('UPDATE sessions SET ended=? WHERE id=? AND ended IS NULL',(time.time(),s))
    def raw(self,s,line,at):
        with self.lock,self.db: self.db.execute('INSERT INTO raw(session,at,line) VALUES(?,?,?)',(s,at,line))
    def packet(self,s,p):
        with self.lock,self.db: return bool(self.db.execute('INSERT OR IGNORE INTO packets(session,boot,seq,payload) VALUES(?,?,?,?)',(s,p['boot'],p['sequence'],json.dumps(p,allow_nan=False))).rowcount)
    def chunk(self,s,p):
        with self.lock,self.db:
            existing=self.db.execute('SELECT total,data FROM chunks WHERE session=? AND boot=? AND image=? AND off=?',(s,p['camera_boot'],p['image'],p['offset'])).fetchone()
            if existing and (existing['total']!=p['total'] or existing['data']!=p['data']): raise ValueError('conflicting chunk')
            totals=self.db.execute('SELECT DISTINCT total FROM chunks WHERE session=? AND boot=? AND image=?',(s,p['camera_boot'],p['image'])).fetchall()
            if totals and totals[0]['total']!=p['total']:raise ValueError('conflicting image length')
            self.db.execute('INSERT OR IGNORE INTO chunks VALUES(?,?,?,?,?,?)',(s,p['camera_boot'],p['image'],p['offset'],p['total'],p['data']))
    def images(self,s):
        with self.lock:
            rows=self.db.execute('SELECT boot,image,total,SUM(length(data)) AS bytes,COUNT(*) AS chunks FROM chunks WHERE session=? GROUP BY boot,image,total ORDER BY boot DESC,image DESC',(s,)).fetchall()
            return [dict(r,complete=self.jpeg(s,r['boot'],r['image']) is not None) for r in rows]
    def jpeg(self,s,b,i):
        with self.lock:
            rows=self.db.execute('SELECT off,total,data FROM chunks WHERE session=? AND boot=? AND image=? ORDER BY off',(s,b,i)).fetchall()
            if not rows:return None
            data=b''; total=rows[0]['total']
            for r in rows:
                if r['off']!=len(data) or r['total']!=total:return None
                data+=r['data']
            if len(data)==total and data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'):return data
            return None
    def sessions(self):
        with self.lock:return [dict(r) for r in self.db.execute('SELECT s.*,(SELECT COUNT(*) FROM packets p WHERE p.session=s.id) AS packets FROM sessions s ORDER BY id DESC')]
    def session(self,s):
        with self.lock:
            r=self.db.execute('SELECT * FROM sessions WHERE id=?',(s,)).fetchone(); return dict(r) if r else None
    def packets(self,s,limit=None):
        with self.lock:
            q='SELECT payload FROM packets WHERE session=? ORDER BY id'; args=(s,)
            if limit is not None:q='SELECT payload FROM (SELECT id,payload FROM packets WHERE session=? ORDER BY id DESC LIMIT ?) ORDER BY id'; args=(s,limit)
            return [json.loads(r[0]) for r in self.db.execute(q,args)]
    def events(self,s):
        with self.lock:return [dict(r) for r in self.db.execute('SELECT * FROM events WHERE session=? ORDER BY id',(s,))]
    def raws(self,s,limit=100):
        with self.lock:
            q='SELECT at,line FROM raw WHERE session=? ORDER BY id'; a=(s,)
            if limit is not None:q='SELECT at,line FROM (SELECT id,at,line FROM raw WHERE session=? ORDER BY id DESC LIMIT ?) ORDER BY id';a=(s,limit)
            return [dict(r) for r in self.db.execute(q,a)]
    def baseline(self,s,value):
        with self.lock,self.db:self.db.execute('UPDATE sessions SET baseline=? WHERE id=?',(value,s))
    def rename(self,s,name):
        with self.lock,self.db:self.db.execute('UPDATE sessions SET name=? WHERE id=?',(name,s))
    def csv(self,s):
        out=io.StringIO(); fields=['received_at',*SENSORS,*META,*CAMERA,'rssi','snr','session_received','session_missing']; w=csv.DictWriter(out,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(self.packets(s));return out.getvalue()
    def archive(self,s):
        out=io.BytesIO()
        with self.lock,zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('telemetry.csv',self.csv(s));z.writestr('mission.json',json.dumps(self.session(s),indent=2));z.writestr('events.json',json.dumps(self.events(s),indent=2));z.writestr('raw_serial.log','\n'.join(f"{r['at']:.3f} {r['line']}" for r in self.raws(s,None)))
            images=self.images(s);z.writestr('thumbnail_manifest.json',json.dumps(images,indent=2))
            for i in images:
                data=self.jpeg(s,i['boot'],i['image'])
                if data:z.writestr(f"thumbnails/{i['boot']}_{i['image']}.jpg",data)
        return out.getvalue()
