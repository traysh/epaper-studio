"""Firmware 3.5.0 qualified storage; explicitly authorized carrier only.
Bindings are connection-local. No legacy fallback, automatic slot erase, config writes,
button provisioning or automatic retries. Protocol 4.2 sections 13–14.
"""
import hashlib
import struct
import zlib
from . import migration as m
from . import flash
from .colour24 import firmware_triplet
from .transport_guard import verified_stream

STORE=2
REGION=4194304
FRAME=192000
CONFIRM='INITIALIZE STORE 2'


def require_device(fw, ident, cfg, diagnostic):
    if firmware_triplet(fw)!=(3,5,0) or ident.fw_target!=5 or ident.proto_minor!=11:
        raise ValueError('Qualified mutations require verified Nordic 3.5.0 protocol minor 11')
    # Reuse the same geometry gate as the legacy store, without weakening it.
    flash.check_geometry(ident,cfg)
    if not (diagnostic['security_state']=='claimed' and diagnostic['owner_session_open'] and diagnostic['ha_key_present'] and diagnostic['auth_write_budget_candidate']):
        raise ValueError('Qualified mutations require an authenticated owner session')


async def request(legacy,sub,body=b'',timeout=10):
    return await legacy.send_raw(bytes((0,0x58,sub))+body,reply=True,timeout=timeout)


async def discover(legacy):
    start=0; ids=[]; caps=None
    while True:
        flags,nxt,found=m.parse_list(await request(legacy,1,bytes((start,32))),start,32)
        if caps is not None and flags!=caps: raise ValueError('Store capabilities changed')
        caps=flags; ids.extend(found)
        if nxt==255: break
        start=nxt
    if STORE not in ids: raise ValueError('Carrier store 2 not advertised')
    return caps


async def read_carrier(legacy):
    raw=await request(legacy,2,bytes((STORE,)))
    report=m.parse_info(raw,STORE)
    if (report['backend'],report['location'],report['region_bytes'],report['erase_bytes'])!=('raw','carrier',REGION,4096) or not report['binding_present']:
        raise ValueError('Carrier geometry or binding differs from qualified EN04')
    return report, bytes((STORE,))+raw[-8:]


def require_flags(report,*flags):
    if not set(flags)<=set(report['advertised_flags']): raise ValueError('Required store capabilities not advertised: '+', '.join(flags))


def require_available(report):
    if report['state']!='available' or report['frame_bytes']!=FRAME or not 1<=report['slots']<=32 or report['stride_bytes']%4096 or report['stride_bytes']<FRAME+32:
        raise ValueError('Carrier not initialized with compatible native-frame geometry')
    require_flags(report,'adopted','slot_list')


async def slots(legacy,report,ref):
    require_available(report)
    rows=[]
    while len(rows)<report['slots']:
        start=len(rows); limit=min(16,report['slots']-start)
        b=m.ack(await request(legacy,3,ref+bytes((start,limit))),3)
        if len(b)<11 or b[:9]!=ref or b[9]!=start or not 1<=b[10]<=limit or len(b)!=11+6*b[10]:
            raise ValueError('Invalid qualified slot page')
        for i in range(b[10]):
            idx,state,crc=struct.unpack_from('<BBI',b,11+6*i)
            if idx!=len(rows): raise ValueError('Invalid qualified slot index')
            rows.append({'slot':idx,'state':{255:'free',254:'writing',252:'valid',248:'member',0:'bad'}.get(state,'unknown'),'crc32':crc})
    return rows


async def inventory(legacy):
    report,ref=await read_carrier(legacy)
    return report,ref,await slots(legacy,report,ref)


async def initialize(legacy,consent):
    if consent!=CONFIRM: raise ValueError('Explicit carrier initialization confirmation required')
    await discover(legacy)
    report,ref=await read_carrier(legacy)
    if report['state']!='blank': raise ValueError('Only the observed blank carrier may be initialized; no writes sent')
    require_flags(report,'initialize')
    # No intervening INFO. No scrub: logical initialization erases format and slot headers.
    b=m.ack(await request(legacy,6,ref+b'\x01\x00',timeout=440),6)
    if len(b)!=9 or b[0]!=STORE or not any(b[1:]) or b==ref: raise RuntimeError('Initialization outcome unknown; inspect before doing anything else')
    after,new_ref,rows=await inventory(legacy)
    if new_ref!=b or any(x['state']!='free' for x in rows): raise RuntimeError('Initialization not verified; inspect carrier')
    return {'status':'initialized','store':after,'slots':rows,'free_slots':len(rows)}


async def ordinary(legacy,report,ref,row,*,valid):
    """Use SLOT_DETAIL when exposed, never treat a named head as ordinary."""
    if 'slot_detail' not in report['advertised_flags']: return
    b=m.ack(await request(legacy,4,ref+bytes((row['slot'],))),4)
    if len(b)!=27 or b[:9]!=ref: raise ValueError('Invalid SLOT_DETAIL binding or length')
    d=b[9:]; expected=252 if valid else 255
    if d[0]!=row['slot'] or d[1]!=expected or d[2]&0x3f or d[3]!=row['slot'] or d[12:16]!=b'\0'*4:
        raise ValueError('Slot not an ordinary compatible destination')
    if valid and (d[4:7]!=bytes((0,1,4)) or d[7]!=0 or struct.unpack_from('<I',d,8)[0]!=row['crc32']):
        raise ValueError('Stored ordinary frame not eligible')
    if not valid and (any(d[4:7]) or d[7]!=1 or any(d[8:16])): raise ValueError('Free slot detail differs from LIST')


def plan(report,rows,frames,previous=()):
    require_available(report); require_flags(report,'write_direct')
    return [dict(x,store_id=STORE) for x in flash.plan({'mounted':True,'payload_capacity':report['frame_bytes'],'slots':rows},frames,[x for x in previous if x.get('store_id')==STORE])]


async def verify_target(legacy,target,*,valid):
    if target.get('store_id')!=STORE: raise ValueError('Wrong store reference')
    report,ref,rows=await inventory(legacy)
    row=next((x for x in rows if x['slot']==target['slot']),None)
    if not row or row['state']!=('valid' if valid else 'free') or (valid and row['crc32']!=target['crc32']):
        raise ValueError('Slot state or CRC changed; no retry')
    await ordinary(legacy,report,ref,row,valid=valid)
    return report,ref


async def preload_one(legacy,frame,stream,target):
    from opendisplay.protocol import CommandCode,validate_ack_response
    from opendisplay.protocol.commands import build_direct_write_end_command
    verified_stream(frame,stream)
    if len(frame)!=FRAME or target.get('sha256')!=hashlib.sha256(frame).hexdigest() or target.get('crc32')!=zlib.crc32(frame): raise ValueError('Frame identity mismatch')
    if not legacy._uploader.supports_compression: raise ValueError('Compressed direct write required')
    report,ref=await verify_target(legacy,target,valid=False)
    require_flags(report,'write_direct')
    # WRITE_START EMPTY, old D/K zero, Direct START size only; no pixels inline.
    prefix=ref+bytes((target['slot'],))
    body=prefix+b'\x00'+b'\0'*8+b'\x00\x70'+struct.pack('<I',len(frame))
    b=m.ack(await request(legacy,8,body,timeout=90),8)
    if b!=prefix+b'\x00\x70': raise RuntimeError('Qualified START not accepted exactly; no image bytes sent')
    auto=await legacy._uploader.send_data_chunks(stream,None)
    if auto: raise RuntimeError('Unexpected automatic END; inspect store, no retry')
    await legacy._channel.write(build_direct_write_end_command(0))
    validate_ack_response(await legacy._channel.read(90),CommandCode.DIRECT_WRITE_END)
    await legacy._uploader.await_refresh_complete()
    await verify_target(legacy,target,valid=True)
    return target


async def display(legacy,target):
    report,ref=await verify_target(legacy,target,valid=True)
    require_flags(report,'display')
    prefix=ref+bytes((target['slot'],))
    b=m.ack(await request(legacy,9,prefix+struct.pack('<II',target['crc32'],0)),9)
    if b!=prefix: raise RuntimeError('Display outcome unknown; inspect glass after refresh')
    return {'status':'queued','store_id':STORE,'slot':target['slot'],'confirmed':False,'note':'Wait for physical refresh; read slideshow glass to verify. Ordinary stored frames use full refresh.'}


async def erase(legacy,target,confirmation):
    """Explicit deletion of one verified ordinary page; never ERASE_ALL."""
    if confirmation!=f"ERASE STORE 2 SLOT {target['slot']} CRC {target['crc32']}":
        raise ValueError('Explicit exact slot and CRC confirmation required')
    report,ref=await verify_target(legacy,target,valid=True)
    require_flags(report,'erase')
    state=await read_glass(legacy,ref)
    if state['mode']!='legacy': raise ValueError('Restore legacy slideshow source before erasing a page')
    if any(x and (x['store_id'],x['slot'])==(STORE,target['slot']) for x in (state['glass'],state['cursor'])):
        raise ValueError('Do not erase the displayed or queued slot; show a different page first')
    prefix=ref+bytes((target['slot'],))
    timeout=max(10,report['stride_bytes']/report['erase_bytes']*0.4+20)
    b=m.ack(await request(legacy,10,prefix+b'\xfc'+struct.pack('<II',target['crc32'],0),timeout=timeout),10)
    if b!=prefix: raise RuntimeError('Erase outcome unknown; inspect before retry')
    await verify_target(legacy,target,valid=False)
    return {'status':'erased','store_id':STORE,'slot':target['slot'],'crc32':target['crc32']}


async def verify_collection(legacy,report,ref,rows,targets):
    # Ordered playback is store-wide, not a playlist. Refuse mixed or partial albums.
    if not targets or any(t.get('store_id')!=STORE for t in targets): raise ValueError('Preload complete collection first')
    expected=[(t['slot'],t['crc32']) for t in targets]
    actual=[(r['slot'],r['crc32']) for r in rows if r['state']=='valid']
    if expected!=actual or len(set(s for s,_ in expected))!=len(expected) or any(r['state'] not in ('free','valid') for r in rows):
        raise ValueError('Carrier contains other images or pages out of order; no slideshow changes')
    for r in rows:
        if r['state']=='valid': await ordinary(legacy,report,ref,r,valid=True)


async def navigation_position(legacy,report,ref,rows,targets):
    await verify_collection(legacy,report,ref,rows,targets)
    state=await read_glass(legacy,ref)
    if state['mode']!='ordered' or state['source_ids']!=[STORE]:
        raise ValueError('Configure carrier as local slideshow source first')
    glass=state['glass']; cursor=state['cursor']
    if not glass or glass['store_id']!=STORE or glass['mode_fingerprint']!=0:
        raise ValueError('No verified stored page on glass; wait or explicitly show a stored page')
    if cursor and (cursor['store_id'],cursor['slot'])!=(glass['store_id'],glass['slot']):
        raise ValueError('Cursor and glass differ; wait until physical refresh finishes')
    for i,t in enumerate(targets):
        if (t['slot'],t['crc32'])==(glass['slot'],glass['crc32']): return i
    raise ValueError('Glass is not a verified page in this collection')


async def configure_slideshow(legacy,targets):
    caps=await discover(legacy)
    if not caps&8: raise ValueError('Slideshow not advertised')
    report,ref,rows=await inventory(legacy)
    await verify_collection(legacy,report,ref,rows,targets)
    body=b'\x01\x01\x02'
    if m.ack(await request(legacy,16,body),16)!=body: raise RuntimeError('Slideshow configuration outcome unknown; inspect first')
    result=m.parse_slideshow(await request(legacy,15))
    if result['mode']!='ordered' or result['source_ids']!=[STORE]: raise RuntimeError('Slideshow preference not verified')
    return {'status':'slideshow_configured','slideshow':result,'note':'Source preference only; local button actions and timer are not provisioned.'}


async def restore_legacy(legacy):
    if not (await discover(legacy))&8: raise ValueError('Slideshow not advertised')
    body=b'\x00\x00'
    if m.ack(await request(legacy,16,body),16)!=body: raise RuntimeError('Slideshow outcome unknown')
    r=m.parse_slideshow(await request(legacy,15))
    if r['mode']!='legacy': raise RuntimeError('Legacy preference not verified')
    return {'status':'slideshow_legacy','slideshow':r}


def match_glass(report,collections,records):
    glass=(report.get('slideshow') or {}).get('glass')
    if not glass or glass['store_id']!=STORE or glass['mode_fingerprint']!=0: return None
    if not any(r['slot']==glass['slot'] and r['state']=='valid' and r['crc32']==glass['crc32'] for r in report.get('carrier_slots',[])): return None
    matches=[]
    for cid,targets in records.items():
        for index,p in enumerate(collections.get(cid,{}).get('pages',[])):
            if any(t.get('store_id')==STORE and t.get('slot')==glass['slot'] and t.get('crc32')==glass['crc32'] and t.get('page_id')==p['id'] for t in targets):
                matches.append({'collection':cid,'page':index+1,'label':p['label']})
    return matches[0] if len(matches)==1 else None


async def read_glass(legacy,ref):
    raw=await request(legacy,15)
    result=m.parse_slideshow(raw)
    # Compare connection-local R in the current snapshot before labeling a carrier image.
    b=raw[3:]; count=b[1]; flags=b[2+count]; offset=3+count+(10 if flags&1 else 0)
    if result['cursor'] and result['cursor']['store_id']==STORE and b[3+count:12+count]!=ref:
        raise ValueError('Slideshow cursor binding differs from current carrier')
    if result['glass'] and result['glass']['store_id']==STORE and b[offset:offset+9]!=ref:
        result['glass']=None
    return result


async def require_preload_idle(legacy):
    # Store selection is global. Do not silently add candidates to a live local playlist.
    result=m.parse_slideshow(await request(legacy,15))
    if result['mode']=='ordered' and STORE in result['source_ids']:
        raise ValueError('Restore legacy slideshow source before adding pages to the carrier')


async def inspect_actions(legacy):
    """Last read-only diagnostic: generic action runner, not qualified effect 8."""
    try:
        raw=await legacy.send_raw(b'\x00\x4c',reply=True,timeout=10)
    except Exception:
        # Do not issue any further requests on this connection after timeout.
        return {'supported':None,'note':'ACTION_INFO reply unavailable; no button capability inferred'}
    if raw==b'\xff\x4c': return {'supported':False}
    if not isinstance(raw,bytes) or len(raw)!=10 or raw[:2]!=b'\x00\x4c':
        return {'supported':None,'note':'ACTION_INFO reply unrecognized'}
    entries,active,inactive,rejected,last_trigger,fire_count,temp,tables=struct.unpack('<BBBBBBbB',raw[2:])
    return {'supported':True,'entries':entries,'active':active,'inactive':inactive,'rejected':rejected,'last_trigger':last_trigger,'fire_count':fire_count,'temperature':temp,'tables':tables}
