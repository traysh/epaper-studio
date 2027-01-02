"""nRF52840 firmware 3.4.0 image store, wire protocol 2.9.
Only full mode-0 frames. Never erase, rewrite occupied slots, or write config.
DISPLAY ACK is queued, NOT completion. No button action table on this target.
"""
import hashlib
import struct
import zlib

FRAME_BYTES=192000


def decode_info(raw):
    if not isinstance(raw,bytes) or len(raw)!=12 or raw[:2]!=b'\x00\x47':
        raise ValueError('Invalid FLASH_INFO response')
    mounted,count,stride,capacity=struct.unpack('<BBII',raw[2:])
    if mounted==0: return {'mounted':False,'slot_count':0,'slot_stride':None,'capacity':None}
    if mounted!=1 or not 1<=count<=32 or stride<32 or stride%4096 or count*stride>capacity:
        raise ValueError('Invalid flash geometry')
    return {'mounted':True,'slot_count':count,'slot_stride':stride,'capacity':capacity,'payload_capacity':stride-32}


def decode_slots(raw,info):
    if not info['mounted']: raise ValueError('Flash not mounted')
    count=info['slot_count']
    if not isinstance(raw,bytes) or len(raw)!=3+6*count or raw[:3]!=bytes((0,0x48,count)):
        raise ValueError('Incomplete or invalid FLASH_LIST; no writes permitted')
    result=[]
    for i in range(count):
        index,state,crc=struct.unpack_from('<BBI',raw,3+6*i)
        if index!=i: raise ValueError('Unexpected slot index')
        result.append({'slot':i,'state':{255:'free',254:'writing',252:'valid',0:'bad'}.get(state,'unknown'),'crc32':crc})
    return result


async def inspect_store(legacy):
    raw=await legacy.send_raw(b'\x00\x47',reply=True,timeout=10)
    info=decode_info(raw)
    slots=[]; raw_list=b''
    if info['mounted']:
        raw_list=await legacy.send_raw(b'\x00\x48',reply=True,timeout=10)
        slots=decode_slots(raw_list,info)
    return {**info,'slots':slots,'free_slots':sum(s['state']=='free' for s in slots),'info':raw.hex(),'list':raw_list.hex(),
            'local_buttons':False,'display_completion':False,'display_refresh':'full'}


def check_target(fw,ident,cfg):
    from .colour24 import firmware_triplet
    if firmware_triplet(fw)!=(3,4,0) or getattr(ident,'fw_target',None)!=5 or getattr(ident,'proto_minor',0)<4:
        raise ValueError('Flash writes require verified nRF52840 firmware 3.4.0')
    check_geometry(ident,cfg)


def check_geometry(ident,cfg):
    from .colour24 import is_panel35
    if not is_panel35(cfg) or len(cfg.displays)!=1 or int(cfg.displays[0].color_scheme)!=4 or int(getattr(cfg.displays[0],'rotation',0))!=0:
        raise ValueError('Flash writes require the unrotated 800x480 Spectra 6 panel')
    records=getattr(ident,'displays',())
    if len(records)!=1 or (records[0].panel_ic_type,records[0].pixel_width,records[0].pixel_height,int(records[0].color_scheme))!=(35,800,480,4):
        raise ValueError('Live device identity differs from config')


def plan(info,frames,previous=()):
    if not info['mounted'] or info['payload_capacity']<FRAME_BYTES: raise ValueError('No compatible flash slots')
    free=[s['slot'] for s in info['slots'] if s['state']=='free']
    valid={s['slot']:s['crc32'] for s in info['slots'] if s['state']=='valid'}
    planned=[]; used=set()
    for frame in frames:
        if type(frame) is not bytes or len(frame)!=FRAME_BYTES: raise ValueError('Invalid flash frame size')
        sha=hashlib.sha256(frame).hexdigest(); crc=zlib.crc32(frame)
        existing=next((x for x in previous if x.get('sha256')==sha and x.get('crc32')==crc and valid.get(x.get('slot'))==crc and x.get('slot') not in used),None)
        if existing: slot=existing['slot']; reuse=True
        elif free: slot=free.pop(0); reuse=False
        else: raise ValueError('Not enough FREE slots for this collection; no writes attempted')
        used.add(slot);planned.append({'slot':slot,'sha256':sha,'crc32':crc,'reuse':reuse})
    return planned


async def preload_one(legacy,frame,stream,target):
    from .transport_guard import verified_stream
    from opendisplay.protocol import CommandCode,validate_ack_response
    from opendisplay.protocol.commands import build_direct_write_end_command
    verified_stream(frame,stream)
    if len(frame)!=FRAME_BYTES or target.get('sha256')!=hashlib.sha256(frame).hexdigest() or target.get('crc32')!=zlib.crc32(frame):
        raise ValueError('Flash frame identity mismatch')
    if not legacy._uploader.supports_compression: raise ValueError('Flash preload needs compressed direct write')
    current=await inspect_store(legacy); slot=target['slot']
    if not current['mounted'] or current['payload_capacity']<len(frame) or not any(s['slot']==slot and s['state']=='free' for s in current['slots']):
        raise ValueError('Selected slot is no longer free; no writes attempted')
    arm=bytes((0,0x4a,slot))
    if await legacy.send_raw(arm,reply=True,timeout=10)!=arm: raise RuntimeError('Flash preload arm refused')
    # Only 0x70 consumes the arm. No PIPE_WRITE, automatic retry or panel mode.
    channel=legacy._channel; uploader=legacy._uploader
    await channel.write(b'\x00\x70'+len(frame).to_bytes(4,'little'))
    validate_ack_response(await channel.read(90),CommandCode.DIRECT_WRITE_START)
    auto=await uploader.send_data_chunks(stream,None)
    if auto: raise RuntimeError("Unexpected auto-END on compressed preload; no retry")
    await channel.write(build_direct_write_end_command(0))
    validate_ack_response(await channel.read(90),CommandCode.DIRECT_WRITE_END)
    await uploader.await_refresh_complete()
    after=await inspect_store(legacy)
    if not any(s['slot']==slot and s['state']=='valid' and s['crc32']==target['crc32'] for s in after['slots']):
        raise RuntimeError('Flash slot did not verify; no retry')
    return target


async def display_slot(legacy,target):
    current=await inspect_store(legacy)
    if not any(s['slot']==target['slot'] and s['state']=='valid' and s['crc32']==target['crc32'] for s in current['slots']):
        raise ValueError('Stored page is no longer verified')
    request=bytes((0,0x4b,target['slot']))
    if await legacy.send_raw(request,reply=True,timeout=10)!=request: raise RuntimeError('Flash display request refused')
    return {'status':'queued','slot':target['slot'],'confirmed':False,'note':'Full refresh queued; firmware does not report completion'}
