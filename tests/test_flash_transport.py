import asyncio, hashlib, struct, sys, types, zlib
from types import SimpleNamespace as NS
import pytest
from studio_under_test import flash, transport_guard

FRAME=b'\x11'*flash.FRAME_BYTES
STREAM=zlib.compress(FRAME,wbits=9)
CRC=zlib.crc32(FRAME)
SHA=hashlib.sha256(FRAME).hexdigest()
TARGET={'slot':0,'crc32':CRC,'sha256':SHA}

def info_bytes(count=3,mounted=1,stride=192512,capacity=2097152):
    return b'\x00\x47'+struct.pack('<BBII',mounted,count,stride,capacity)
def list_bytes(states=(255,252,254),crcs=(0,CRC,0xffffffff)):
    return bytes((0,0x48,len(states)))+b''.join(struct.pack('<BBI',i,s,c) for i,(s,c) in enumerate(zip(states,crcs)))
def store(states=(255,252,254),crcs=(0,CRC,0xffffffff)):
    info=flash.decode_info(info_bytes(len(states)))
    return {**info,'slots':flash.decode_slots(list_bytes(states,crcs),info)}

@pytest.mark.parametrize('bad',[b'',b'\xff\x47'+b'\x00'*10,info_bytes(33),info_bytes(stride=192000),info_bytes(capacity=10)])
def test_invalid_geometry(bad):
    with pytest.raises(ValueError): flash.decode_info(bad)

def test_unmounted_ignores_fields():
    assert flash.decode_info(info_bytes(255,0,0,0))['mounted'] is False

@pytest.mark.parametrize('bad',[b'',b'\xff\x48',list_bytes()[:-1],list_bytes((255,),(0,)),list_bytes()[:3]+b'\x01'+list_bytes()[4:]])
def test_incomplete_or_wrong_list(bad):
    with pytest.raises(ValueError): flash.decode_slots(bad,flash.decode_info(info_bytes()))

def test_only_free_and_verified_own_slots():
    data=store();assert flash.plan(data,[FRAME])==[{**TARGET,'reuse':False}]
    with pytest.raises(ValueError,match='Not enough FREE'): flash.plan(data,[FRAME,FRAME])
    previous=[{**TARGET,'slot':1}]
    assert [r['slot'] for r in flash.plan(data,[FRAME,FRAME],previous)]==[1,0]
    with pytest.raises(ValueError): flash.plan(data,[FRAME,FRAME],[{**previous[0],'sha256':'bad'}])
    with pytest.raises(ValueError): flash.plan(data,[b'wrong'])

def test_target_gate():
    fw={'major':3,'minor':4,'patch':0};d=NS(panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=4,instance_number=0,rotation=0)
    cfg=NS(displays=[d]);ident=NS(fw_target=5,proto_minor=9,displays=[d]);flash.check_target(fw,ident,cfg)
    for wrong in [{'major':3,'minor':5,'patch':0},None]:
        with pytest.raises(ValueError):flash.check_target(wrong,ident,cfg)
    with pytest.raises(ValueError):flash.check_target(fw,NS(fw_target=4,proto_minor=9,displays=[d]),cfg)
    d.rotation=90
    with pytest.raises(ValueError):flash.check_target(fw,ident,cfg)

@pytest.mark.parametrize('bad',[STREAM[:-1],STREAM+b'garbage',zlib.compress(FRAME+b'X'),zlib.compress(b'other'),b'corrupt'])
def test_compression_identity(bad):
    assert transport_guard.verified_stream(FRAME,STREAM)==STREAM
    with pytest.raises(ValueError):transport_guard.verified_stream(FRAME,bad)

@pytest.fixture
def protocol(monkeypatch):
    class Invalid(Exception):pass
    class Substituted(Exception):pass
    class Temp(Exception):pass
    codes=NS(DIRECT_WRITE_START=0x70,DIRECT_WRITE_END=0x72)
    def ack(data,command):
        if data!=bytes((0,command)):raise Invalid('NACK')
    def start(mode,refresh,*,uncompressed_size,first_chunk):
        return bytes((0,0x85,mode,refresh,1,0,0))+uncompressed_size.to_bytes(4,'little')+first_chunk
    def parse(data):
        if len(data)!=5 or data[:2]!=b'\x00\x85':raise Invalid('bad ACK')
        return tuple(data[2:])
    for name,attrs in {
        'opendisplay':{},'opendisplay.device':{},'opendisplay.protocol':{'CommandCode':codes,'validate_ack_response':ack},
        'opendisplay.protocol.commands':{'build_drive_write_start':start,'build_direct_write_end_command':lambda refresh:bytes((0,0x72,refresh))},
        'opendisplay.protocol.responses':{'parse_drive_write_start':parse},
        'opendisplay.exceptions':{'DriveModeSubstitutedError':Substituted,'DriveModeTemperatureError':Temp,'InvalidResponseError':Invalid},
        'opendisplay.device.drive_write':{'end_timeout':lambda passes:90,'start_timeout':lambda *a,**kw:10},
        'opendisplay.device.upload':{'Uploader':NS(TIMEOUT_FIRST_CHUNK=10)},
    }.items():
        mod=types.ModuleType(name);mod.__dict__.update(attrs);monkeypatch.setitem(sys.modules,name,mod)
    return Invalid,Substituted

class Wire:
    supports_compression=True
    def __init__(self,ack=b'\x00\x85\x06\x01\x1b',*,arm=True,free=True,crc=CRC,auto=False):
        self.events=[];self.ack=ack;self.arm=arm;self.free=free;self.crc=crc;self.auto=auto;self.stored=False;self._channel=self;self._uploader=self
    async def write(self,data):self.events.append(data)
    async def read(self,timeout):
        self.events.append('ack')
        if self.events[-2][:2]==b'\x00\x85':return self.ack
        return self.events[-2][:2]
    async def send_data_chunks(self,data,progress):
        assert data==STREAM;self.events.append('stream');return self.auto
    async def await_refresh_complete(self):self.events.append('done');self.stored=True
    async def send_raw(self,raw,**kw):
        self.events.append(raw)
        if raw==b'\x00\x47':return info_bytes()
        if raw==b'\x00\x48':return list_bytes((252 if self.stored or not self.free else 255,252,254),(self.crc,CRC,0xffffffff))
        if raw==b'\x00\x4a\x00' and not self.arm:return b'\xff\x4a'
        return raw

@pytest.mark.parametrize('ack,ok',[(b'\x00\x85\x06\x01\x1b',True),(b'\x00\x85\x00\x01\x1f',False),(b'\x00\x85\x06\x03\x1b',False),(b'\xff\x85',False)])
def test_named_compressed_header_before_pixels(protocol,ack,ok):
    w=Wire(ack);mode=NS(mode_index=6,passes=1,name='faster_warm',temp_min_c=25,temp_max_c=30)
    coro=transport_guard.guarded_drive_write(w,w,mode,FRAME,stream=STREAM,refresh=NS(value=0))
    if ok:
        assert asyncio.run(coro)==27
        assert w.events[2:]==['stream',b'\x00\x72\x00','ack','done']
    else:
        with pytest.raises(protocol):asyncio.run(coro)
        assert len(w.events)==2
    assert w.events[0]==b'\x00\x85\x06\x00\x01\x00\x00'+len(FRAME).to_bytes(4,'little')

def test_preload_and_queue(protocol):
    w=Wire();assert asyncio.run(flash.preload_one(w,FRAME,STREAM,TARGET))==TARGET
    assert w.events==[b'\x00\x47',b'\x00\x48',b'\x00\x4a\x00',b'\x00\x70'+len(FRAME).to_bytes(4,'little'),'ack','stream',b'\x00\x72\x00','ack','done',b'\x00\x47',b'\x00\x48']
    w.events.clear();r=asyncio.run(flash.display_slot(w,TARGET));assert r['status']=='queued' and not r['confirmed'];assert w.events==[b'\x00\x47',b'\x00\x48',b'\x00\x4b\x00']

@pytest.mark.parametrize('kwargs,expected',[(dict(free=False),'no longer free'),(dict(arm=False),'arm refused'),(dict(crc=0),'did not verify'),(dict(auto=True),'Unexpected auto-END')])
def test_preload_refusal_no_retry(protocol,kwargs,expected):
    w=Wire(**kwargs)
    with pytest.raises((RuntimeError,ValueError),match=expected):asyncio.run(flash.preload_one(w,FRAME,STREAM,TARGET))
    assert w.events.count(b'\x00\x4a\x00')<=1
    if not w.free or not w.arm:assert 'stream' not in w.events
    assert not any(isinstance(x,bytes) and x[:2]==b'\x00\x49' for x in w.events)

def test_display_checks_current_crc():
    w=Wire(free=False,crc=0)
    with pytest.raises(ValueError):asyncio.run(flash.display_slot(w,TARGET))
    assert w.events==[b'\x00\x47',b'\x00\x48']

@pytest.mark.parametrize('frame',[FRAME, bytes(range(256))*750, (b'\x11'*399+b'\x00')*480])
def test_optimized_stream_same_frame_no_larger(frame):
    original=zlib.compress(frame,wbits=9)
    selected,method=transport_guard.optimize_stream(frame,original)
    assert selected[0]==0x18 and zlib.decompress(selected)==frame
    assert len(selected)<=len(original) and method in ('baseline','level9','filtered','rle')
    assert transport_guard.optimize_stream(frame,original)==(selected,method)


def test_optimizer_rejects_wider_window_or_wrong_frame():
    with pytest.raises(ValueError):transport_guard.optimize_stream(FRAME,zlib.compress(FRAME))
    with pytest.raises(ValueError):transport_guard.optimize_stream(FRAME,zlib.compress(b'wrong',wbits=9))


def test_guarded_timing_only_completed_phases(protocol):
    mode=NS(mode_index=6,passes=1,name='faster_warm',temp_min_c=25,temp_max_c=30)
    for ack,ok in [(b'\x00\x85\x06\x01\x1b',True),(b'\x00\x85\x00\x01\x1f',False)]:
        w=Wire(ack); w.direct_chunk_size=lambda:100; m={}
        co=transport_guard.guarded_drive_write(w,w,mode,FRAME,stream=STREAM,refresh=NS(value=0),metrics=m)
        if ok:
            assert asyncio.run(co)==27
            assert all(m[key]>=0 for key in ('start_ack_s','data_ack_s','end_ack_s','refresh_notification_s'))
        else:
            with pytest.raises(protocol):asyncio.run(co)
            assert 'start_ack_s' in m and 'data_ack_s' not in m and 'end_ack_s' not in m
        if ok: assert m['chunk_count']==(len(STREAM)+99)//100
        else: assert 'chunk_count' not in m
