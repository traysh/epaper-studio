import asyncio
import json
import struct
from types import SimpleNamespace as NS

import pytest
from studio_under_test import migration as m


def listing(ids=(),nxt=255,caps=0x38):
    return b'\x00\x58\x01'+struct.pack('<HBB',caps,nxt,len(ids))+bytes(ids)


def info(i=0,flags=0x903,state=4,binding=b'private!',slots=10):
    return b'\x00\x58\x02'+struct.pack('<BBBBHBIIII8s',i,1,3,state,flags,slots,192000,192512,2097152,4096,binding)


def test_list_and_info():
    assert m.parse_list(listing((0,2)),0,32)==(0x38,255,[0,2])
    r=m.parse_info(info(),0)
    assert r['slots']==10 and r['state']=='available' and r['location']=='carrier'
    assert r['binding_present'] and 'display' in r['advertised_flags']
    assert 'private!' not in json.dumps(r)


@pytest.mark.parametrize('bad',[b'',b'\xff\x58',b'\x00\x58\xfe',listing((0,0)),listing((2,0)),listing((255,)),listing((),1),listing((1,),1),listing((0,))[:-1],listing((0,))+b'X'])
def test_bad_list(bad):
    with pytest.raises(ValueError): m.parse_list(bad,0,32)


@pytest.mark.parametrize('bad',[info()[:-1],info()+b'X',info(2),info(binding=b'\0'*8),info(flags=0x100),info(slots=200),info(flags=1)])
def test_bad_info(bad):
    with pytest.raises(ValueError): m.parse_info(bad,0)


def test_slideshow_independent_cursor_and_glass():
    r=m.parse_slideshow(b'\x00\x58\x0f\x01\x02\x00\x02\x03'+b'\x00private!\x04'+b'\x02private!\x05'+struct.pack('<II',123,456))
    assert r['cursor']=={'store_id':0,'slot':4} and r['glass']=={'store_id':2,'slot':5,'crc32':123,'mode_fingerprint':456}
    assert 'private!' not in json.dumps(r)
    assert m.parse_slideshow(b'\x00\x58\x0f\x00\x00\x00')['glass'] is None


@pytest.mark.parametrize('bad',[b'\x00\x58\x0f\x01\x00\x00',b'\x00\x58\x0f\x00\x01\x00\x00',b'\x00\x58\x0f\x01\x01\xff\x00',b'\x00\x58\x0f\x00\x00\x04',b'\x00\x58\x0f\x00\x00\x01',b'\x00\x58\x0f\x00\x00\x01\x00'+b'\0'*9])
def test_bad_slideshow(bad):
    with pytest.raises(ValueError): m.parse_slideshow(bad)


class Wire:
    def __init__(self,replies):self.replies=iter(replies);self.calls=[]
    async def send_raw(self,raw,**kw):self.calls.append(raw);return next(self.replies)


def test_discovery_only_read_commands():
    w=Wire([listing((0,),1),listing((2,)),info(),info(2),b'\x00\x58\x0f\x00\x00\x00'])
    r=asyncio.run(m.inspect_qualified(w,NS(proto_minor=10)))
    assert w.calls==[b'\x00\x58\x01\x00\x20',b'\x00\x58\x01\x01\x20',b'\x00\x58\x02\x00',b'\x00\x58\x02\x02',b'\x00\x58\x0f']
    assert len(r['stores'])==2 and r['writes_enabled'] is False


def test_refusal_stops_without_fallback():
    w=Wire([listing((0,2)),b'\xff\x58\x03\x02'])
    with pytest.raises(ValueError):asyncio.run(m.inspect_qualified(w,NS(proto_minor=10)))
    assert len(w.calls)==2
    w=Wire([])
    with pytest.raises(ValueError):asyncio.run(m.inspect_qualified(w,NS(proto_minor=9)))
    assert not w.calls


def test_preflight_sanitized_and_never_approves_upgrade():
    ident=NS(fw_target=5,proto_minor=9,displays=[NS(panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=4)])
    fw={'major':3,'minor':4,'patch':0,'sha':'secret'}
    device=NS(security=NS(status=NS(state=2,uid=b'secret'),sec2_session_open=True),legacy=NS(_conn=NS(max_frame=244),mac_address='secret'))
    r=m.preflight(fw,ident,device,'8.3.1',True)
    assert r['owner_session_open'] and r['auth_write_budget_candidate'] and not r['migration_authorized']
    assert 'secret' not in json.dumps(r)
    device.security.sec2_session_open=False;device.security.status.state=0;device.legacy._conn.max_frame=20
    r=m.preflight(fw,ident,device,'8.3.1',False)
    assert not r['auth_write_budget_candidate'] and len(r['blockers'])==3


@pytest.mark.parametrize('version',[(3,4,0),(3,5,0)])
def test_live_probe_dispatch_and_native_reservation(monkeypatch,version):
    import sys,types
    from contextlib import asynccontextmanager
    from studio_under_test.pages import Pages
    events=[]
    panel=NS(panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=4,instance_number=0,rotation=0)
    ident=NS(fw_target=5,proto_minor=10 if version[1]==5 else 9,displays=[panel])
    fw=dict(zip(('major','minor','patch'),version))
    class Legacy:
        _conn=NS(max_frame=244)
        async def read_firmware_version(self):return fw
        async def read_ident(self):return ident
        @asynccontextmanager
        async def _transaction(self):yield
        async def send_raw(self,raw,**kw):
            events.append(raw)
            if version[1]==5:
                assert raw[:3]==b'\x00\x58\x01'
                return listing((),caps=0)
            if raw==b'\x00\x47':return raw+struct.pack('<BBII',1,1,192512,2097152)
            assert raw==b'\x00\x48';return b'\x00\x48\x01'+struct.pack('<BBI',0,255,0)
    runtime=NS(upload_task=None)
    entry=NS(runtime_data=runtime,unique_id='address',data={'encryption_key':'00'*16})
    @asynccontextmanager
    async def connect(**kw):
        assert kw['rotate_legacy_key'] is False
        assert runtime.upload_task is asyncio.current_task()
        yield NS(legacy=Legacy(),config=NS(cached=NS(displays=[panel])),security=NS(status=NS(state=2),sec2_session_open=True))
    for name,attrs in {'opendisplay':{'__version__':'8.3.1','connect':connect},'homeassistant.components.bluetooth':{'async_ble_device_from_address':lambda *a,**kw:object()}}.items():
        mod=types.ModuleType(name);mod.__dict__.update(attrs);monkeypatch.setitem(sys.modules,name,mod)
    stub=NS(studio=NS(entry=lambda _:entry),hass=object(),tasks=set())
    report=asyncio.run(Pages._flash_operation(stub,'d','probe',None,0))
    assert runtime.upload_task is None and not stub.tasks and report['migration']['owner_session_open']
    if version[1]==5:assert report['status']=='read_qualified' and len(events)==1
    else:assert report['status']=='read' and report['free_slots']==1 and len(events)==2
