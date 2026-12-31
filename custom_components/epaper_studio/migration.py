"""Read-only qualification for OpenDisplay 3.5.0 (protocol 4.2 sections 13–14).

Never claim, rotate a key, initialize/adopt/erase a store, change config or
send image data. Wire binding tokens are connection-local, never persisted.
A successful report is not authorization to flash firmware or write slots.
"""
import struct

from .colour24 import firmware_triplet


STATE={0:'absent',1:'blank',2:'foreign',3:'incompatible',4:'available',5:'read_only',7:'unknown'}
FLAGS={1:'legacy',2:'slot_list',4:'slot_detail',8:'adopt',16:'initialize',32:'write_direct',64:'write_pipe',128:'write_named',256:'display',512:'erase',1024:'erase_all',2048:'adopted'}
CAPS={8:'slideshow',16:'bindings',32:'action'}


def names(value,table):
    return [name for bit,name in table.items() if value & bit]


def ack(raw,sub):
    if type(raw) is not bytes or raw[:3]!=bytes((0,0x58,sub)):
        raise ValueError(f'Qualified store read {sub:02x} refused or malformed; no further commands')
    return raw[3:]


def parse_list(raw,start,limit):
    b=ack(raw,1)
    if len(b)<4: raise ValueError('Short store LIST')
    caps,nxt,count=struct.unpack_from('<HBB',b)
    ids=list(b[4:])
    if len(ids)!=count or count>limit or ids!=sorted(set(ids)) or any(i<start or i==255 for i in ids):
        raise ValueError('Invalid store LIST records')
    if nxt!=255 and (not ids or nxt!=ids[-1]+1 or nxt<=start):
        raise ValueError('Invalid store LIST cursor')
    return caps,nxt,ids


def parse_info(raw,store_id):
    b=ack(raw,2)
    if len(b)!=31: raise ValueError('Invalid store INFO length')
    i,backend,location,state,flags,slots,frame,stride,region,erase,binding=struct.unpack('<BBBBHBIIII8s',b)
    if i!=store_id or slots>240: raise ValueError('Invalid store INFO identity')
    if binding==b'\0'*8 and flags&~1: raise ValueError('Unbound store claims operation flags')
    if state==4 and not flags&2048: raise ValueError('Available store lacks adoption evidence')
    if not flags&2048 and flags&(32|64|128|256|512|1024): raise ValueError('Unadopted store claims mutation flags')
    if backend==1 and slots and (not stride or slots*stride>region or frame>stride): raise ValueError('Invalid raw store geometry')
    # Do not expose the connection token. These are advertised flags, not permission.
    return {'id':i,'backend':{1:'raw',2:'sd'}.get(backend,'unknown'),'location':{0:'unknown',1:'internal',2:'module',3:'carrier',4:'removable'}.get(location,'unknown'),'state':STATE.get(state,'unknown'),'advertised_flags':names(flags,FLAGS),'slots':slots,'frame_bytes':frame,'stride_bytes':stride,'region_bytes':region,'erase_bytes':erase,'binding_present':any(binding)}


def parse_slideshow(raw):
    b=ack(raw,15)
    if len(b)<3: raise ValueError('Short slideshow INFO')
    mode,count=b[:2]
    if mode not in (0,1) or count>8 or (mode==0 and count!=0) or (mode==1 and count==0) or len(b)<3+count:
        raise ValueError('Invalid slideshow source count')
    ids=list(b[2:2+count]); flags=b[2+count]
    if len(set(ids))!=count or 255 in ids or flags&~3: raise ValueError('Invalid slideshow sources or flags')
    if len(b)!=3+count+(10 if flags&1 else 0)+(18 if flags&2 else 0): raise ValueError('Invalid slideshow INFO length')
    offset=3+count
    result={'mode':'ordered' if mode else 'legacy','source_ids':ids,'cursor':None,'glass':None}
    for key,bit,size in [('cursor',1,10),('glass',2,18)]:
        if flags&bit:
            record=b[offset:offset+size];offset+=size
            if record[0]==255 or not any(record[1:9]) or record[9]>=240: raise ValueError('Invalid slideshow identity')
            value={'store_id':record[0],'slot':record[9]}
            if key=='glass': value.update(zip(('crc32','mode_fingerprint'),struct.unpack('<II',record[10:])))
            result[key]=value
    return result


async def inspect_qualified(legacy,ident):
    if getattr(ident,'proto_minor',0)<10: raise ValueError('Qualified store extension not advertised')
    # One request at a time; any refusal or malformed reply exits the connection.
    start=0; ids=[]; caps=None
    while True:
        page,nxt,found=parse_list(await legacy.send_raw(bytes((0,0x58,1,start,32)),reply=True,timeout=10),start,32)
        if caps is not None and caps!=page: raise ValueError('Store capabilities changed during enumeration')
        caps=page; ids.extend(found)
        if nxt==255: break
        start=nxt
    stores=[parse_info(await legacy.send_raw(bytes((0,0x58,2,i)),reply=True,timeout=10),i) for i in ids]
    slideshow=parse_slideshow(await legacy.send_raw(b'\x00\x58\x0f',reply=True,timeout=10)) if caps&8 else None
    return {'status':'read_qualified','qualified_capabilities':names(caps,CAPS),'stores':stores,'slideshow':slideshow,'writes_enabled':False,'note':'Read-only discovery. No store adoption, initialization, local button changes or slot writes.'}


def preflight(fw,ident,device,library,key_present):
    triplet=firmware_triplet(fw)
    # The pinned 8.3.1 SecurityView exposes these properties. No key, UID,
    # status bytes, MAC, config packet or raw device repr may enter the report.
    security=getattr(device,'security',None)
    status=getattr(security,'status',None)
    state=getattr(status,'state',None)
    state_name={0:'unclaimed',1:'pending',2:'claimed',3:'locked'}.get(state,'unknown')
    session=getattr(security,'sec2_session_open',None) is True
    transport=getattr(device.legacy,'_conn',None)
    max_frame=getattr(transport,'max_frame',None)
    if type(max_frame) is not int or not 1<=max_frame<=65535: max_frame=None
    panels=[{'panel':r.panel_ic_type,'width':r.pixel_width,'height':r.pixel_height,'scheme':int(r.color_scheme)} for r in ident.displays]
    issues=[]
    if triplet!=(3,4,0): issues.append('Not the expected 3.4.0 starting release')
    if ident.fw_target!=5 or panels!=[{'panel':35,'width':800,'height':480,'scheme':4}]: issues.append('Target/panel differs from EN04 reference')
    if state_name!='claimed' or not session or not key_present: issues.append('Existing owner key and authenticated SEC2 session not verified')
    if max_frame is None or max_frame<86: issues.append('Single-write authentication budget >=86 bytes not demonstrated')
    # Even sufficient frame size is only a prerequisite; v3.5 authentication
    # may reject fragmentation or differ on the actual ESPHome path.
    issues.append('3.5.0 claim protocol unsupported by py-opendisplay through 8.16.0; post-update login and rollback not validated')
    return {'firmware':'.'.join(map(str,triplet)),'library':library,'target':int(ident.fw_target),'proto_minor':ident.proto_minor,'panels':panels,'security_state':state_name,'owner_session_open':session,'ha_key_present':bool(key_present),'transport_max_frame':max_frame,'auth_write_budget_candidate':max_frame is not None and max_frame>=86,'migration_authorized':False,'blockers':issues}
