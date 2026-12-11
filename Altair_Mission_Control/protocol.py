"""ALTAIR v1.2 receiver protocol. Keep matching the firmware, not the Hexstar demo."""
import math, re
SENSORS = ('temperature','pressure','altitude','gx','gy','gz','ax','ay','az','latitude','longitude','humidity','vcc','team')
META = ('boot','sequence','sample','flight_ms','flags','received','missing','duplicates','out_of_order','invalid')
CAMERA = ('camera_boot','images_saved','images_failed','camera_flags','camera_age','backup_drops','uart_drops')
U32 = 2**32-1

def integers(parts, keys):
    if len(parts)!=len(keys): raise ValueError('wrong field count')
    vals=[int(x) for x in parts]
    if any(x<0 or x>U32 for x in vals): raise ValueError('integer out of range')
    return dict(zip(keys,vals))

def number(x):
    v=float(x)
    if math.isnan(v): return None
    if not math.isfinite(v): raise ValueError('nonfinite value')
    return v

class Parser:
    """Collect only complete CSV/M/C/R groups. Never attach a later R to an older frame."""
    def __init__(self, team=2): self.team=team; self.pending=None; self.stage=0
    def reset(self): self.pending=None; self.stage=0
    def feed(self,line,now):
        line=line.strip(); p=line.split(','); kind=p[0]
        if len(line)>1024: self.reset(); return ('error','oversized line')
        try:
            if kind=='I':
                v=integers(p[1:5],('camera_boot','image','offset','total'))
                if len(p)!=6 or not re.fullmatch(r'[0-9a-fA-F]+',p[5]) or len(p[5])%2: raise ValueError('invalid image hex')
                data=bytes.fromhex(p[5]); off=v['offset']; total=v['total']
                if not 0<total<=1200 or off>=total or off%64 or len(data)!=min(64,total-off): raise ValueError('invalid chunk bounds')
                return ('chunk',dict(v,data=data))
            if kind=='B': self.reset(); return ('boot',integers(p[1:],('boot','reset')))
            if kind.startswith('#'): self.reset(); return ('notice',line)
            if kind=='M' and self.stage==1:
                self.pending.update(integers(p[1:],META)); self.pending['raw_frame'].append(line); self.stage=2; return None
            if kind=='C' and self.stage==2:
                self.pending.update(integers(p[1:],CAMERA)); self.pending['raw_frame'].append(line); self.stage=3; return None
            if kind=='R' and self.stage==3:
                if len(p)!=3: raise ValueError('radio field count')
                rssi=int(p[1]); snr=number(p[2]);
                if not -200<=rssi<=0 or snr is None or not -40<=snr<=30: raise ValueError('radio range')
                self.pending['raw_frame'].append(line); self.pending.update(rssi=rssi,snr=snr,received_at=now)
                result=self.pending; self.reset(); return ('packet',result)
            if len(p)==14 and kind not in ('M','C','R'):
                vals=[number(x) for x in p[:-1]]+[int(p[-1])]
                if vals[-1]!=self.team: raise ValueError('unexpected team ID')
                self.pending=dict(zip(SENSORS,vals)); self.pending['raw_frame']=[line]; self.stage=1; return None
            raise ValueError('unexpected record or missing group line')
        except (ValueError,OverflowError):
            self.reset(); return ('error','invalid or out-of-order serial line')
