import asyncio
import hashlib
import struct
import zlib
from types import SimpleNamespace as NS
import pytest
from studio_under_test import qualified as q
from test_flash_transport import protocol

FRAME=b'\x11'*192000
STREAM=zlib.compress(FRAME,wbits=9)
CRC=zlib.crc32(FRAME)
T={'store_id':2,'slot':0,'crc32':CRC,'sha256':hashlib.sha256(FRAME).hexdigest()}

class Wire:
    supports_compression=True
    def __init__(self,state=1,flags=None,rows=None,fail=None,detail=True):
        self.state=state;self.ref=b'\x02private!';self.fail=fail;self.detail=detail
        self.rows=rows or [(255,0)]*3;self.events=[];self._channel=self;self._uploader=self;self.pending=None;self.flags=flags;self.mode=0
    def info(self):
        flags=self.flags if self.flags is not None else (16 if self.state==1 else 0x922|(4 if self.detail else 0))
        return struct.pack('<BBBBHBIIII8s',2,1,3,self.state,flags,len(self.rows) if self.state==4 else 0,192000 if self.state==4 else 0,192512 if self.state==4 else 0,4194304,4096,self.ref[1:])
    async def send_raw(self,raw,**kw):
        self.events.append(raw);assert raw[:2]==b'\x00\x58';sub=raw[2];body=raw[3:];ack=raw[:3]
        if self.fail==sub: return bytes((255,88,3,sub))
        if sub==1:return ack+struct.pack('<HBB',8,255,2)+b'\x01\x02'
        if sub==2:assert body==b'\x02';return ack+self.info()
        if sub==3:
            assert body[:9]==self.ref;start,limit=body[9:];rows=self.rows[start:start+min(2,limit)]
            return ack+self.ref+bytes((start,len(rows)))+b''.join(struct.pack('<BBI',start+i,*r) for i,r in enumerate(rows))
        if sub==4:
            assert body[:9]==self.ref;i=body[9];state,crc=self.rows[i]
            return ack+self.ref+bytes((i,state,0,i,0,1 if state==252 else 0,4 if state==252 else 0,0 if state==252 else 1))+struct.pack('<II',crc,0)+b'\x7f\x7f'
        if sub==6:
            assert self.events[-2]==b'\x00\x58\x02\x02';assert body==self.ref+b'\x01\x00';assert kw['timeout']>=430
            self.state=4;self.ref=b'\x02newbind!';return ack+self.ref
        if sub==8:
            assert body[:9]==self.ref;self.pending=body[9];assert body[10:]==b'\x00'+b'\0'*8+b'\x00\x70'+struct.pack('<I',192000)
            return ack+body[:10]+b'\x00\x70'
        if sub==9:
            assert body[:9]==self.ref and body[10:]==struct.pack('<II',CRC,0);return ack+body[:10]
        if sub==15:return ack+(b'\x01\x01\x02\x00' if self.mode else b'\x00\x00\x00')
        if sub==16:self.mode=body[0];return ack+body
        raise AssertionError(raw)
    async def send_data_chunks(self,data,progress):assert data==STREAM;self.events.append('data');return False
    async def write(self,raw):self.events.append(raw)
    async def read(self,t):return b'\x00\x72'
    async def await_refresh_complete(self):self.rows[self.pending]=(252,CRC);self.events.append('complete')

def commands(w,sub):return [e for e in w.events if isinstance(e,bytes) and e[:3]==bytes((0,88,sub))]

def test_init_only_carrier_with_fresh_offer():
    w=Wire();r=asyncio.run(q.initialize(w,q.CONFIRM))
    assert r['free_slots']==3 and r['status']=='initialized' and 'private!' not in str(r) and 'newbind!' not in str(r)
    assert len(commands(w,6))==1 and all(e[3]==2 for e in commands(w,2))

@pytest.mark.parametrize('state,flags,consent',[(4,None,q.CONFIRM),(3,16,q.CONFIRM),(2,16,q.CONFIRM),(1,0,q.CONFIRM),(1,16,'yes')])
def test_init_refuses_other_states_and_consent(state,flags,consent):
    w=Wire(state,flags)
    with pytest.raises(ValueError):asyncio.run(q.initialize(w,consent))
    assert not commands(w,6)

def test_init_nack_no_retry():
    w=Wire(fail=6)
    with pytest.raises(ValueError):asyncio.run(q.initialize(w,q.CONFIRM))
    assert len(commands(w,6))==1 and w.events[-1]==commands(w,6)[0]

@pytest.mark.parametrize('detail',[True,False])
def test_upload_only_empty_guard_and_crc(protocol,detail):
    w=Wire(4,detail=detail);assert asyncio.run(q.preload_one(w,FRAME,STREAM,T))==T
    assert w.events.index('data')>w.events.index(commands(w,8)[0]);assert w.rows[0]==(252,CRC)
    r=asyncio.run(q.display(w,T));assert r['status']=='queued' and not r['confirmed']
    assert len(commands(w,9))==1

@pytest.mark.parametrize('fail',[2,3,4,8])
def test_refusal_no_data(protocol,fail):
    w=Wire(4,fail=fail)
    with pytest.raises((ValueError,RuntimeError)):asyncio.run(q.preload_one(w,FRAME,STREAM,T))
    assert 'data' not in w.events and len(commands(w,8))<=1

@pytest.mark.parametrize('state,crc',[(252,CRC),(254,0xffffffff),(0,0),(248,CRC)])
def test_no_overwrite(protocol,state,crc):
    w=Wire(4,rows=[(state,crc)]*3)
    with pytest.raises(ValueError):asyncio.run(q.preload_one(w,FRAME,STREAM,T))
    assert not commands(w,8)

def test_no_legacy_reuse_and_capacity():
    w=Wire(4,rows=[(252,CRC),(255,0),(255,0)])
    report,ref,rows=asyncio.run(q.inventory(w))
    assert q.plan(report,rows,[FRAME],[{k:v for k,v in T.items() if k!='store_id'}])[0]['slot']==1
    assert q.plan(report,rows,[FRAME],[T])[0]['reuse']
    with pytest.raises(ValueError):q.plan(report,rows,[FRAME]*3)

@pytest.mark.parametrize('rows,targets', [([(252,CRC),(252,123),(255,0)],[T]), ([(252,CRC),(255,0),(254,0xffffffff)],[T]), ([(252,CRC),(252,123),(255,0)],[dict(T,slot=1,crc32=123),T])])
def test_slideshow_rejects_mixed_incomplete_or_wrong_order(rows,targets):
    w=Wire(4,rows=rows)
    with pytest.raises(ValueError):asyncio.run(q.configure_slideshow(w,targets))
    assert not commands(w,16)

def test_slideshow_explicit_source_and_restore():
    w=Wire(4,rows=[(252,CRC),(255,0),(255,0)])
    assert asyncio.run(q.configure_slideshow(w,[T]))['slideshow']['source_ids']==[2]
    with pytest.raises(ValueError):asyncio.run(q.require_preload_idle(w))
    assert asyncio.run(q.restore_legacy(w))['slideshow']['mode']=='legacy'
    asyncio.run(q.require_preload_idle(w))

def test_read_glass_rejects_wrong_binding_and_matches_content():
    w=Wire(4);raw=b'\x00\x58\x0f\x01\x01\x02\x02'+w.ref+b'\x00'+struct.pack('<II',CRC,0)
    async def read(*a,**kw):return raw
    w.send_raw=read
    assert asyncio.run(q.read_glass(w,b'\x02different'))['glass'] is None
    r={'slideshow':asyncio.run(q.read_glass(w,w.ref)), 'carrier_slots':[{'slot':0,'crc32':CRC,'state':'valid'}]}
    collections={'r':{'pages':[{'id':'p','label':'page one'}]}}
    assert q.match_glass(r,collections,{'r':[dict(T,page_id='p')]})=={'collection':'r','page':1,'label':'page one'}
    r['carrier_slots'][0]['crc32']=0
    assert q.match_glass(r,collections,{'r':[dict(T,page_id='p')]}) is None

@pytest.mark.parametrize('authenticated',[False,True])
def test_device_gating(authenticated):
    panel=NS(panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=4,rotation=0,instance_number=0)
    ident=NS(fw_target=5,proto_minor=11,displays=[panel]);cfg=NS(displays=[panel])
    diag={'security_state':'claimed','owner_session_open':authenticated,'ha_key_present':True,'auth_write_budget_candidate':True}
    args=({'major':3,'minor':5,'patch':0},ident,cfg,diag)
    if authenticated:q.require_device(*args)
    else:
        with pytest.raises(ValueError):q.require_device(*args)

@pytest.mark.parametrize('bad',[b'',b'\x00\x58\x08',b'\x00\x58\x08\x02private!\x01\x00\x70',b'\x00\x58\x08\x02private!\x00\x00\x70\x01'])
def test_bad_start_ack_never_transmits(protocol,bad):
    w=Wire(4);original=w.send_raw
    async def send(raw,**kw):
        if raw[:3]==b'\x00\x58\x08':w.events.append(raw);return bad
        return await original(raw,**kw)
    w.send_raw=send
    with pytest.raises((ValueError,RuntimeError)):asyncio.run(q.preload_one(w,FRAME,STREAM,T))
    assert len(commands(w,8))==1 and 'data' not in w.events


def test_initialize_lost_reply_is_not_retried():
    w=Wire();original=w.send_raw
    async def send(raw,**kw):
        result=await original(raw,**kw)
        if raw[:3]==b'\x00\x58\x06':raise TimeoutError('lost ACK')
        return result
    w.send_raw=send
    with pytest.raises(TimeoutError):asyncio.run(q.initialize(w,q.CONFIRM))
    assert len(commands(w,6))==1 and w.state==4


def test_slot_list_mismatching_ref_fails():
    w=Wire(4);original=w.send_raw
    async def send(raw,**kw):
        result=await original(raw,**kw)
        if raw[:3]==b'\x00\x58\x03':return result[:4]+b'badbind!'+result[12:]
        return result
    w.send_raw=send
    with pytest.raises(ValueError):asyncio.run(q.inventory(w))


def test_geometry_mismatch_no_init():
    w=Wire();original=w.info
    def info():
        b=bytearray(original());struct.pack_into('<I',b,15,2097152);return bytes(b)
    w.info=info
    with pytest.raises(ValueError):asyncio.run(q.initialize(w,q.CONFIRM))
    assert not commands(w,6)

@pytest.mark.parametrize('reply,supported',[(b'\xff\x4c',False),(b'\x00\x4c'+bytes((2,1,1,0,1,3,27,1)),True),(b'\x00\x4c\xfe',None)])
def test_read_action_runner_not_provisioning(reply,supported):
    class A:
        async def send_raw(self,raw,**kw):assert raw==b'\x00\x4c';return reply
    r=asyncio.run(q.inspect_actions(A()));assert r['supported'] is supported
    if supported:assert r['active']==1 and r['tables']==1 and r['temperature']==27


def test_pages_qualified_lifecycle_keeps_native_reservation_and_host_metadata(tmp_path,monkeypatch,protocol):
    import sys,types
    from contextlib import asynccontextmanager
    from studio_under_test.pages import Pages,NATIVE
    from studio_under_test import pipeline
    from test_pages import Studio,Store
    panel=NS(panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=4,rotation=0,instance_number=0)
    ident=NS(fw_target=5,proto_minor=11,displays=[panel]);cfg=NS(displays=[panel])
    wire=Wire();wire._conn=NS(max_frame=244)
    async def fw():return {'major':3,'minor':5,'patch':0}
    async def identity():return ident
    @asynccontextmanager
    async def transaction():yield
    wire.read_firmware_version=fw;wire.read_ident=identity;wire._transaction=transaction
    runtime=NS(upload_task=None,device_config=cfg);entry=NS(runtime_data=runtime,unique_id='address',data={'encryption_key':'00'*16})
    @asynccontextmanager
    async def connect(**kw):
        assert runtime.upload_task is asyncio.current_task() and kw['rotate_legacy_key'] is False
        yield NS(legacy=wire,config=NS(cached=cfg),security=NS(status=NS(state=2),sec2_session_open=True))
    sys.modules['opendisplay'].__version__='8.3.1';sys.modules['opendisplay'].connect=connect
    mod=types.ModuleType('homeassistant.components.bluetooth');mod.async_ble_device_from_address=lambda *a,**kw:object();monkeypatch.setitem(sys.modules,mod.__name__,mod)
    monkeypatch.setattr(pipeline,'prepare',lambda *a:({'frame_sha256':T['sha256']},(FRAME,STREAM,None)))
    async def run():
        studio=Studio(tmp_path);studio.entry=lambda _:entry
        p=Pages(studio,Store());await p.load();cid=await p.create_gallery('Test')
        p.data['collections'][cid]['pages']=[{'id':'p','label':'photo','device_id':'d','settings':NATIVE.copy(),'source':p.assets.put(b'exact cached photo'),'frame_sha256':T['sha256']}]
        result=await p.flash_operation('d','initialize',index=q.CONFIRM)
        assert result['status']=='initialized' and runtime.upload_task is None and not studio.bulk_busy
        result=await p.flash_operation('d','preload',cid)
        assert result['slots'][0]['store_id']==2 and p.data['flash_pages']['d'][cid][0]['page_id']=='p'
        assert (await p.flash_operation('d','display',cid,0))['status']=='queued'
        assert (await p.flash_operation('d','slideshow',cid))['slideshow']['source_ids']==[2]
        assert (await p.flash_operation('d','legacy'))['slideshow']['mode']=='legacy'
        assert runtime.upload_task is None and not studio.bulk_busy and not p.tasks
    asyncio.run(run())


def test_navigation_position_needs_matching_glass_and_order():
    class NavWire(Wire):
        def __init__(self):
            super().__init__(4,rows=[(252,CRC),(252,123),(255,0)],detail=False)
            self.mode=1;self.glass=0;self.cursor=None;self.glass_ref=self.ref;self.fingerprint=0
        async def send_raw(self,raw,**kw):
            if raw[:3]==b'\x00\x58\x0f':
                b=b'\x01\x01\x02' if self.mode else b'\x00\x00'
                flags=(1 if self.cursor is not None else 0)|(2 if self.glass is not None else 0)
                cursor=self.ref+bytes((self.cursor,)) if flags&1 else b''
                glass=self.glass_ref+bytes((self.glass,))+struct.pack('<II',self.rows[self.glass][1],self.fingerprint) if flags&2 else b''
                return raw[:3]+b+bytes((flags,))+cursor+glass
            return await super().send_raw(raw,**kw)
    async def run():
        w=NavWire();targets=[T,dict(T,slot=1,crc32=123)]
        async def pos():
            report,ref,rows=await q.inventory(w)
            return await q.navigation_position(w,report,ref,rows,targets)
        assert await pos()==0  # valid glass before cursor exists, as observed on hardware
        w.cursor=1
        with pytest.raises(ValueError,match='Cursor and glass'):await pos()
        w.glass=1;assert await pos()==1
        w.glass_ref=b'\x02badbind!'
        with pytest.raises(ValueError,match='No verified'):await pos()
        w.glass_ref=w.ref;w.fingerprint=123
        with pytest.raises(ValueError,match='No verified'):await pos()
        w.fingerprint=0;w.mode=0
        with pytest.raises(ValueError,match='Configure carrier'):await pos()
        w.mode=1;w.rows[2]=(252,456)
        with pytest.raises(ValueError,match='other images'):await pos()
        assert not commands(w,9)
    asyncio.run(run())


def test_pages_carrier_navigation_queues_then_checks_glass(tmp_path,monkeypatch,protocol):
    import sys,types
    from contextlib import asynccontextmanager
    from studio_under_test.pages import Pages,NATIVE
    from studio_under_test import pipeline
    from test_pages import Studio,Store
    panel=NS(panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=4,rotation=0,instance_number=0)
    ident=NS(fw_target=5,proto_minor=11,displays=[panel]);cfg=NS(displays=[panel])
    other=b'\x22'*192000;other_crc=zlib.crc32(other);other_sha=hashlib.sha256(other).hexdigest()
    class NavWire(Wire):
        def __init__(self):
            super().__init__(4,rows=[(252,CRC),(252,other_crc),(255,0)],detail=False)
            self.mode=1;self.glass=0;self.cursor=None;self.lost=False;self._conn=NS(max_frame=244)
        async def send_raw(self,raw,**kw):
            if raw[:3]==b'\x00\x58\x0f':
                cursor=self.ref+bytes((self.cursor,)) if self.cursor is not None else b''
                return raw[:3]+b'\x01\x01\x02'+bytes((3 if cursor else 2,))+cursor+self.ref+bytes((self.glass,))+struct.pack('<II',self.rows[self.glass][1],0)
            if raw[:3]==b'\x00\x58\x09':
                self.events.append(raw);i=raw[12];assert raw[3:12]==self.ref and raw[13:]==struct.pack('<II',self.rows[i][1],0)
                self.cursor=i
                if self.lost:raise TimeoutError('lost ACK')
                return raw[:13]
            return await super().send_raw(raw,**kw)
    wire=NavWire()
    async def fw():return {'major':3,'minor':5,'patch':0}
    async def identity():return ident
    @asynccontextmanager
    async def transaction():yield
    wire.read_firmware_version=fw;wire.read_ident=identity;wire._transaction=transaction
    runtime=NS(upload_task=None,device_config=cfg);entry=NS(runtime_data=runtime,unique_id='address',data={'encryption_key':'00'*16})
    @asynccontextmanager
    async def connect(**kw):
        assert runtime.upload_task is asyncio.current_task()
        yield NS(legacy=wire,config=NS(cached=cfg),security=NS(status=NS(state=2),sec2_session_open=True))
    sys.modules['opendisplay'].__version__='8.3.1';sys.modules['opendisplay'].connect=connect
    mod=types.ModuleType('homeassistant.components.bluetooth');mod.async_ble_device_from_address=lambda *a,**kw:object();monkeypatch.setitem(sys.modules,mod.__name__,mod)
    def prepare(data,*a):
        frame=FRAME if data==b'a' else other
        return {'frame_sha256':hashlib.sha256(frame).hexdigest()},(frame,zlib.compress(frame,wbits=9),None)
    monkeypatch.setattr(pipeline,'prepare',prepare)
    async def run():
        studio=Studio(tmp_path);studio.entry=lambda _:entry
        store=Store();p=Pages(studio,store);await p.load();cid=await p.create_gallery('Test')
        p.data['collections'][cid].update(kind='recipe',pages=[{'id':i,'label':i,'section':section,'settings':NATIVE.copy(),'source':p.assets.put(data)} for i,section,data in [('p','ingredients',b'a'),('q','steps',b'b')]])
        p.data['flash_pages']['d']={cid:[dict(T,page_id='p'),dict(T,page_id='q',slot=1,crc32=other_crc,sha256=other_sha)]}
        r=await p.flash_operation('d','attach',cid);assert r['index']==0 and r['confirmed'] and not r['playing']
        r=await p.command('d','next');assert r['index']==0 and r['carrier_pending']==1 and not r['confirmed']
        assert len(commands(wire,9))==1 and not commands(wire,8) and not studio.calls
        with pytest.raises(ValueError,match='Cursor and glass'):await p.command('d','previous')
        assert len(commands(wire,9))==1
        wire.glass=1;r=await p.command('d','sync');assert r['index']==1 and r['confirmed'] and 'carrier_pending' not in r
        r=await p.command('d','next');assert r['index']==1 and len(commands(wire,9))==1  # recipe end clamps
        wire.lost=True
        with pytest.raises(TimeoutError):await p.command('d','center')
        assert p.data['sessions']['d']['carrier_pending']==0 and not p.data['sessions']['d']['confirmed']
        assert store.data['sessions']['d']['carrier_pending']==0 and len(commands(wire,9))==2
        wire.glass=0;r=await p.command('d','sync');assert r['index']==0 and r['confirmed']
        assert len(commands(wire,9))==2 and runtime.upload_task is None and not studio.bulk_busy and not studio.calls
    asyncio.run(run())


@pytest.mark.parametrize('case',['ok','wrong_confirmation','ordered','displayed','crc_changed','lost_ack','no_erase_flag'])
def test_selective_erase_guards(case):
    class EraseWire(Wire):
        def __init__(self):
            super().__init__(4,flags=0x922 | (0 if case=='no_erase_flag' else 0x200),rows=[(252,CRC if case!='crc_changed' else 123),(255,0),(255,0)],detail=False)
        async def send_raw(self,raw,**kw):
            if raw[:3]==b'\x00\x58\x0f':
                b=b'\x01\x01\x02' if case=='ordered' else b'\x00\x00'
                return raw[:3]+b+(b'\x02'+self.ref+b'\x00'+struct.pack('<II',CRC,0) if case=='displayed' else b'\x00')
            if raw[:3]==b'\x00\x58\x0a':
                self.events.append(raw)
                assert raw[3:]==self.ref+b'\x00\xfc'+struct.pack('<II',CRC,0)
                self.rows[0]=(255,0)
                if case=='lost_ack':raise TimeoutError('lost ACK')
                return raw[:13]
            return await super().send_raw(raw,**kw)
    w=EraseWire();confirm=f'ERASE STORE 2 SLOT 0 CRC {CRC}' if case!='wrong_confirmation' else 'yes'
    if case=='ok':
        assert asyncio.run(q.erase(w,T,confirm))['status']=='erased';assert w.rows[0]==(255,0)
    else:
        with pytest.raises((ValueError,TimeoutError)):asyncio.run(q.erase(w,T,confirm))
    assert len(commands(w,10))==int(case in ('ok','lost_ack'))
    assert not commands(w,6) and not commands(w,8) and not commands(w,11)
