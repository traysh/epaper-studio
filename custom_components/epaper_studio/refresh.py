"""Bounded full-frame drive mode selection. No waveform writes or HOLD/RECT codes."""
from dataclasses import dataclass
import hashlib
import math
from .colour24 import bodies, mode_header, MODE_HEAD, is_panel35

STRATEGIES=('quality','fast','quick','experimental','partial','auto')
BENCHMARK_MODES=('full','fast','full_quick','faster_cool','faster_warm')

@dataclass(frozen=True)
class Candidate:
    mode: object
    signature: str
    eligible: bool


def candidates(config,temp):
    """Only exact live declarations on panel 35; reject HOLD/RECT/unknown tails.

    0xff inherits the display scheme. Slot numbers are firmware-owned, never written.
    Hash all drive/calibration/LUT/panel packets so approvals expire when config changes.
    """
    if not is_panel35(config): return {}
    d=config.displays[0]
    if int(d.color_scheme)!=4 or getattr(d,'rotation',0)!=0: return {}
    raw=bodies(config,0xae); parsed=[]
    for body in raw:
        try: m=mode_header(body)
        except ValueError: continue
        if m.instance_number==d.instance_number: parsed.append((m,body))
    digest=hashlib.sha256()
    for kind in (0xae,0xaf,0xb0,0xb1):
        for b in sorted(bodies(config,kind)):
            digest.update(bytes([kind])+len(b).to_bytes(4,'little')+b)
    signature=digest.hexdigest()
    result={}
    for m,body in parsed:
        if m.name not in BENCHMARK_MODES or m.passes!=1 or m.color_scheme not in (4,255): continue
        if sum(x.name==m.name or x.mode_index==m.mode_index for x,_ in parsed)!=1: continue
        if m.temp_policy not in (0,1,2) or m.temp_min_c>m.temp_max_c: continue
        # 2.9 tail: experimental flag permitted; no AREA, FAST rectangle,
        # scrub dependency, HOLD mask, held-K or unknown future fields.
        end=MODE_HEAD.size+(MODE_HEAD.unpack_from(body)[-1]&0x7fff)
        tail=body[end:]
        if tail and (tail[0]!=1 or len(tail)>7 or (len(tail)>1 and tail[1]&~1) or
                     (len(tail)>3 and tail[3]!=255) or (len(tail)>4 and tail[4] not in (0,255)) or
                     (len(tail)>5 and tail[5]!=255)):
            continue
        # No implicit remapping from a mode-specific calibration.
        if any(len(b)>=2 and b[:2]==bytes((m.instance_number,m.mode_index)) for b in bodies(config,0xb0)): continue
        unrestricted=m.temp_policy==0 and m.temp_min_c==m.temp_max_c==0
        eligible=unrestricted or (type(temp) in (float,int) and math.isfinite(temp) and m.temp_min_c<=temp<=m.temp_max_c)
        result[m.name]=Candidate(m,signature,eligible)
    return result


def choose(strategy,config,temp,approved=()):
    modes=candidates(config,temp)
    if strategy=='quick': order=('full_quick',)
    elif strategy=='experimental': order=('faster_warm','faster_cool')
    elif strategy=='auto':
        # Only user-approved measurements with verified firmware mode and identical
        # configuration. Full refresh wins by default, not an unmeasured experiment.
        good=[r for r in approved if r.get('approved') is True and r.get('timing',{}).get('transport')=='guarded-zlib-v1' and r.get('actual')==r.get('mode') and
              r.get('mode') in modes and modes[r['mode']].eligible and modes[r['mode']].signature==r.get('signature') and
              type(r.get('total_s')) in (int,float) and math.isfinite(r['total_s']) and r['total_s']>0]
        order=tuple(r['mode'] for r in sorted(good,key=lambda r:r['total_s']))
    elif strategy in BENCHMARK_MODES: order=(strategy,)
    else: order=()
    for name in order:
        if name in modes and modes[name].eligible: return modes[name]
    return None


def validate_prepared(prepared,result):
    """No re-dither; exact native single-pass frame, byte count and hash."""
    if not isinstance(prepared,tuple) or len(prepared)!=3: raise ValueError('Named refresh requires prepared native frame')
    frame=prepared[0]
    if not isinstance(frame,bytes) or len(frame)!=800*480//2 or hashlib.sha256(frame).hexdigest()!=result.get('frame_sha256'):
        raise ValueError('Named refresh frame size/hash mismatch')
    return frame
