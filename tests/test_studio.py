"""Exercise ownership, cancellation, and transmission routing with explicit doubles."""
import asyncio
import sys
import types
from enum import Enum
import pytest
from studio_under_test.pipeline import Settings, swatches

@pytest.fixture
def adapter(monkeypatch):
    modules={name:types.ModuleType(name) for name in ('homeassistant','homeassistant.components','homeassistant.components.bluetooth','homeassistant.config_entries','homeassistant.helpers','homeassistant.helpers.device_registry','homeassistant.helpers.entity_registry','homeassistant.helpers.storage')}
    for name,m in modules.items(): monkeypatch.setitem(sys.modules,name,m)
    modules['homeassistant.components.bluetooth'].async_ble_device_from_address=lambda *a,**kw: object()
    modules['homeassistant.config_entries'].ConfigEntryState=Enum('ConfigEntryState',{'LOADED':1})
    modules['homeassistant.helpers'].device_registry=modules['homeassistant.helpers.device_registry']
    er=modules['homeassistant.helpers.entity_registry']; modules['homeassistant.helpers'].entity_registry=er
    er.async_get=lambda hass: hass
    er.async_entries_for_device=lambda *a,**kw: []
    class Store:
        def __init__(self,*a,**kw): self.data=None
        async def async_save(self,data): self.data=data
        async def async_load(self): return self.data
    modules['homeassistant.helpers.storage'].Store=Store
    sys.modules.pop('studio_under_test.studio',None)
    from studio_under_test import studio as mod
    monkeypatch.setattr(mod,'version',lambda _: '8.3.1-test-double')
    return mod

class Hass:
    def __init__(self):
        import tempfile
        from pathlib import Path
        self.tmp=tempfile.TemporaryDirectory()
        self.config=types.SimpleNamespace(path=lambda *parts: str(Path(self.tmp.name).joinpath(*parts)))
        self.states={}
    async def async_add_executor_job(self,fn,*a): return fn(*a)


def test_send_and_busy(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass()); runtime=types.SimpleNamespace(upload_task=None)
        entry=types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        studio.entry=lambda _:entry
        studio.palette=lambda *a:None
        started=asyncio.Event(); finish=asyncio.Event()
        async def fake(*args):
            started.set(); await finish.wait(); return {'status':'sent'}
        monkeypatch.setattr(studio,'_send',fake)
        task=asyncio.create_task(studio.send('d',b'data',Settings()))
        await started.wait()
        assert runtime.upload_task in studio.tasks
        with pytest.raises(RuntimeError,match='busy'): await studio.send('d',b'data',Settings())
        finish.set(); assert await task=={'status':'sent'}
        assert runtime.upload_task is None and not studio.jobs and not studio.tasks
    asyncio.run(run())


def test_native_can_cancel_studio(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass()); runtime=types.SimpleNamespace(upload_task=None)
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime)
        studio.palette=lambda *a:None
        started=asyncio.Event()
        async def fake(*args): started.set(); await asyncio.Future()
        monkeypatch.setattr(studio,'_send',fake)
        task=asyncio.create_task(studio.send('d',b'data',Settings())); await started.wait()
        runtime.upload_task.cancel()
        with pytest.raises(RuntimeError,match='interrupted'): await task
        assert runtime.upload_task is None and not studio.jobs
    asyncio.run(run())

@pytest.mark.parametrize('mode',['full','colour24'])
def test_prepared_frames_transmitted(adapter,monkeypatch,mode):
    async def run():
        studio=adapter.Studio(Hass()); runtime=types.SimpleNamespace(upload_task=None)
        cfg=types.SimpleNamespace(displays=[object()]); sent=[]; payload=object()
        async def send(frame,progress_callback):
            sent.append(frame); progress_callback(1,1); return 22
        class Connection:
            async def __aenter__(self):
                return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),profile=types.SimpleNamespace(drive_mode_names=['full']),legacy=types.SimpleNamespace(upload_prepared_image=send),display=types.SimpleNamespace(show_prepared=send))
            async def __aexit__(self,*a): pass
        od=types.ModuleType('opendisplay'); od.connect=lambda **kw:Connection(); monkeypatch.setitem(sys.modules,'opendisplay',od)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj','sha256':'hash'},payload))
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        studio.palette=lambda *a:None
        result=await studio.send('d',swatches(30,20),Settings(mode=mode),22)
        assert sent==[payload] and result['status']=='sent' and runtime.upload_task is None
        assert studio.data['history'][0]['settings']['mode']==mode
        assert studio.data['history'][0]['source']
        if mode=='colour24': assert result['reported_panel_temperature']==22
    asyncio.run(run())


def discovery_fixture(adapter, monkeypatch, configs):
    """Use native HA entry/registry relationships, without a BLE connection."""
    hass=Hass(); entries=[]; devices={}
    for i,cfg in enumerate(configs):
        key=f'e{i}'; did=f'd{i}'
        runtime=types.SimpleNamespace(device_config=cfg,upload_task=None)
        entries.append(types.SimpleNamespace(entry_id=key,title=f'Panel {i}',state=adapter.ConfigEntryState.LOADED,runtime_data=runtime))
        devices[did]=types.SimpleNamespace(id=did,config_entries={key},name_by_user=None,name=f'Frame {i}')
    hass.config_entries=types.SimpleNamespace(async_entries=lambda domain: entries if domain=='opendisplay' else [])
    registry=types.SimpleNamespace(devices=devices,async_get=devices.get)
    monkeypatch.setattr(adapter.dr,'async_get',lambda _:registry,raising=False)
    return adapter.Studio(hass),entries,devices


def test_discovery_optional_modes_and_empty_config(adapter,monkeypatch):
    disp=types.SimpleNamespace(pixel_width=800,pixel_height=480)
    cfg=types.SimpleNamespace(displays=[disp],display_modes=None)
    studio,entries,_=discovery_fixture(adapter,monkeypatch,[cfg,None,types.SimpleNamespace(displays=[])])
    state=studio.public_state()
    assert state['devices']==[{'id':'d0','name':'Frame 0','width':800,'height':480,'modes':['full'],'busy':False}]
    assert state['presets']['baseline']['dither']=='floyd-steinberg'
    assert [x['reason'] for x in state['discovery']]==['Available','Native entry not loaded or missing cached display configuration','Native entry not loaded or missing cached display configuration']
    assert studio.entry('d0') is entries[0]


def test_discovery_failure_does_not_hide_presets(adapter,monkeypatch):
    studio,_,_=discovery_fixture(adapter,monkeypatch,[])
    def fail(_): raise RuntimeError('registry not ready')
    monkeypatch.setattr(adapter.dr,'async_get',fail)
    state=studio.public_state()
    assert not state['devices'] and state['discovery'][0]['state']=='error'
    assert 'baseline' in state['presets']


def test_discovery_missing_registry_and_broken_metadata(adapter,monkeypatch):
    cfg=types.SimpleNamespace(displays=[types.SimpleNamespace(pixel_width=800,pixel_height=480)],display_modes=[types.SimpleNamespace(name='COLOUR24')])
    studio,_,devices=discovery_fixture(adapter,monkeypatch,[cfg,types.SimpleNamespace(displays=[object()]),cfg])
    devices.pop('d2')
    state=studio.public_state()
    assert len(state['devices'])==1 and state['devices'][0]['modes']==['full','colour24']
    assert 'AttributeError' in state['discovery'][1]['reason']
    assert 'no device registry' in state['discovery'][2]['reason']


def test_preview_without_device_is_read_only(adapter,monkeypatch):
    async def run():
        studio,_,_=discovery_fixture(adapter,monkeypatch,[])
        cfg=object(); calls=[]
        monkeypatch.setattr(adapter,'offline_spectra_config',lambda:cfg)
        def prep(data,config,settings,palette):
            calls.append((config,settings,palette)); return {'preview':'cG5n','original':'original'},object()
        monkeypatch.setattr(adapter,'prepare',prep)
        def no_ble(*a,**kw): raise AssertionError('Preview attempted BLE')
        monkeypatch.setattr(adapter,'async_ble_device_from_address',no_ble)
        for device_id in (None,''):
            r=await studio.preview(device_id,b'image',Settings())
            assert r['profile']=='offline_spectra6_800x480' and r['preview']=='cG5n'
        assert calls==[(cfg,Settings(),None)]*2
        for settings in (Settings(mode='colour24'),Settings(palette='custom')):
            with pytest.raises(ValueError,match='Offline Spectra 6'): await studio.preview(None,b'image',settings)
        with pytest.raises(ValueError,match='simulation cannot send'): await studio.send('',b'image',Settings())
        with pytest.raises(ValueError,match='simulation cannot send'): await studio.save_palette('', 'test', [],22)
        assert not studio.data['history'] and not studio.jobs
    asyncio.run(run())


def test_preview_real_device_does_not_fall_back(adapter,monkeypatch):
    async def run():
        cfg=types.SimpleNamespace(displays=[object()]); studio,_,_=discovery_fixture(adapter,monkeypatch,[cfg])
        def prep(data,config,s,p):
            assert config is cfg; return {'preview':'image'},object()
        monkeypatch.setattr(adapter,'prepare',prep)
        assert (await studio.preview('d0',b'image',Settings()))['profile']=='native_cached'
        with pytest.raises(ValueError,match='Unknown Home Assistant device'): await studio.preview('stale',b'image',Settings())
    asyncio.run(run())


def test_send_receipt_survives_lost_rpc_and_duplicate(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime)
        studio.palette=lambda *a:None
        started=asyncio.Event();finish=asyncio.Event();calls=[]
        async def fake(*args):
            calls.append(args);started.set();await finish.wait()
            await studio.record({'id':'history1','preview':'cG5n','source':'cHJpdmF0ZQ=='})
            return {'id':'history1','status':'sent','preview':'cG5n','source':'cHJpdmF0ZQ=='}
        monkeypatch.setattr(studio,'_send',fake)
        rid='1'*32
        first=studio.start_send(rid,'d',b'data',Settings())
        assert first['status']=='running' and 'source' not in first
        await started.wait()
        assert studio.send_status(rid)['status']=='running'
        assert studio.start_send(rid,'d',b'data',Settings())['status']=='running'
        with pytest.raises(RuntimeError,match='busy'):
            studio.start_send('2'*32,'d',b'data',Settings())
        finish.set();await asyncio.gather(*list(studio.request_tasks))
        r=studio.send_status(rid)
        assert r['status']=='sent' and r['history_id']=='history1' and len(calls)==1
        assert 'source' not in r and 'preview' not in r
        assert await studio.sent_preview(rid)=={'preview':'cG5n'}
        assert studio.start_send(rid,'d',b'data',Settings())['status']=='sent'
        assert studio.send_status('3'*32)['status']=='unknown'
        assert not studio.jobs and runtime.upload_task is None
    asyncio.run(run())


def test_receipt_distinguishes_failure_and_shutdown(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime)
        studio.palette=lambda *a:None
        async def fail(*args):raise RuntimeError('Radio unavailable')
        monkeypatch.setattr(studio,'_send',fail)
        rid='a'*32;studio.start_send(rid,'d',b'data',Settings())
        await asyncio.gather(*list(studio.request_tasks))
        assert studio.send_status(rid)['status']=='failed'
        assert 'Radio unavailable' in studio.send_status(rid)['error']
        with pytest.raises(ValueError):await studio.sent_preview(rid)
        started=asyncio.Event()
        async def block(*args):started.set();await asyncio.Future()
        monkeypatch.setattr(studio,'_send',block)
        rid='b'*32;studio.start_send(rid,'d',b'data',Settings());await started.wait()
        await studio.close()
        assert studio.send_status(rid)['status']=='interrupted'
        assert runtime.upload_task is None and not studio.jobs
    asyncio.run(run())


@pytest.mark.parametrize('cleanup_error,storage_error',[(True,False),(False,True),(True,True)])
def test_confirmed_upload_survives_cleanup_or_history_failure(adapter,monkeypatch,cleanup_error,storage_error):
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        cfg=types.SimpleNamespace(displays=[object()]);calls=[]
        async def send(frame,progress_callback):calls.append(frame)
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=types.SimpleNamespace(upload_prepared_image=send))
            async def __aexit__(self,*a):
                if cleanup_error:raise RuntimeError('disconnect failed')
        od=types.ModuleType('opendisplay');od.connect=lambda **kw:Connection();monkeypatch.setitem(sys.modules,'opendisplay',od)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj'},'frame'))
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        if storage_error:
            async def fail(*args):raise OSError('disk unavailable')
            monkeypatch.setattr(studio.store,'async_save',fail)
        rid='c'*32;studio.start_send(rid,'d',b'data',Settings());await asyncio.gather(*list(studio.request_tasks))
        r=studio.send_status(rid);assert r['status']=='sent' and calls==['frame']
        if cleanup_error:assert 'cleanup failed' in r['warning']
        if storage_error:assert 'history failed' in r['warning']
    asyncio.run(run())


def temp_state(value,unit='°C',device_class='temperature'):
    return types.SimpleNamespace(state=str(value),attributes={'unit_of_measurement':unit,'device_class':device_class})


def test_temperature_source_persistence_and_live_read(adapter,monkeypatch):
    async def run():
        cfg=types.SimpleNamespace(displays=[object()]);studio,_,_=discovery_fixture(adapter,monkeypatch,[cfg])
        studio.hass.states={'sensor.living_room':temp_state(21.3),'sensor.other':temp_state(77,'°F')}
        studio.data['presets']['custom']={'dither':'burkes'}
        await studio.set_temperature_source('d0','sensor.living_room')
        assert studio.resolve_temperature('d0')==(21.3,'sensor.living_room')
        studio.hass.states['sensor.living_room']=temp_state(23.4)
        assert studio.resolve_temperature('d0')==(23.4,'sensor.living_room')
        assert studio.resolve_temperature('d0',22)==(22.,None)
        assert studio.resolve_temperature('d0',entity_id='sensor.other')==(25.,'sensor.other')
        with pytest.raises(ValueError,match='not both'):studio.resolve_temperature('d0',22,'sensor.other')
        restored=adapter.Studio(studio.hass);restored.store=studio.store;await restored.load()
        assert restored.resolve_temperature('d0')==(23.4,'sensor.living_room')
        assert restored.data['presets']['custom']=={'dither':'burkes'}
        await restored.set_temperature_source('d0',None)
        assert restored.resolve_temperature('d0')==(None,None)
        assert restored.resolve_temperature('d1')==(None,None)
    asyncio.run(run())


@pytest.mark.parametrize('bad',[temp_state('unavailable'),temp_state('unknown'),temp_state('nan'),temp_state('inf'),temp_state(51),temp_state(21,'W'),temp_state(21,device_class='humidity')])
def test_unavailable_temperature_does_not_prevent_send(adapter,monkeypatch,bad):
    async def run():
        studio,entries,_=discovery_fixture(adapter,monkeypatch,[types.SimpleNamespace(displays=[object()])]);studio.hass.states={'sensor.temp':bad}
        studio.data['temperature_sources']['d0']='sensor.temp'
        async def proceed(*a):
            assert a[5] is None
            assert a[7]["ambient_temperature"] is None
            return {"status":"sent"}
        monkeypatch.setattr(studio,'_send',proceed)
        assert (await studio.send('d0',b'data',Settings()))["status"]=="sent"
        with pytest.raises(ValueError,match="calibration temperature"):
            await studio.save_palette('d0','cal',[[0,0,0],[255,255,255],[255,255,0],[255,0,0],[0,0,255],[0,255,0]])
        assert entries[0].runtime_data.upload_task is None and not studio.jobs
        assert studio.resolve_temperature('d0',22)==(22.,None)
    asyncio.run(run())


def test_temperature_history_and_calibration(adapter,monkeypatch):
    async def run():
        cfg=types.SimpleNamespace(displays=[object()]);studio,entries,_=discovery_fixture(adapter,monkeypatch,[cfg]);entries[0].unique_id='address';entries[0].data={}
        studio.hass.states={'sensor.temp':temp_state(295.15,'K')}
        await studio.set_temperature_source('d0','sensor.temp')
        async def send(frame,progress_callback):pass
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=types.SimpleNamespace(upload_prepared_image=send))
            async def __aexit__(self,*a):pass
        od=types.ModuleType('opendisplay');od.connect=lambda **kw:Connection();monkeypatch.setitem(sys.modules,'opendisplay',od)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj'},'frame'))
        result=await studio.send('d0',b'data',Settings())
        assert result['temperature']==pytest.approx(22) and result['temperature_entity']=='sensor.temp'
        rgb=[[0,0,0],[255,255,255],[255,255,0],[255,0,0],[0,0,255],[0,255,0]]
        await studio.save_palette('d0','measured',rgb)
        assert studio.data['palettes']['measured']['temperature_entity']=='sensor.temp'
        assert studio.data['palettes']['measured']['temperature']==pytest.approx(22)
    asyncio.run(run())


def test_compressed_mode_discovery_cache(adapter,monkeypatch):
    # The actual legacy header is 37 bytes; seq_len 0x807a (compressed flag)
    # was misread as 32890, yielding 32927 bytes. No live guard is bypassed.
    import struct
    body=struct.pack('<BB12sBBbbB8s8sH',0,1,b'colour24',4,3,25,30,0,b'\0'*8,b'\0'*8,0x807a)+b'\0'*126
    class Config:
        displays=[types.SimpleNamespace(pixel_width=800,pixel_height=480)]
        def __init__(self):self.length_prefixed_packets=[types.SimpleNamespace(packet_type=0xae,body=body)];self.reads=0
        @property
        def display_modes(self):self.reads+=1;return []
    cfg=Config();studio,entries,_=discovery_fixture(adapter,monkeypatch,[cfg]);monkeypatch.setattr(adapter,'version',lambda _:'8.3.1')
    for _ in range(10):
        state=studio.public_state();assert state['devices'][0]['modes']==['full'];assert 'compressed drive-mode' in state['discovery'][0]['reason']
    assert cfg.reads==1
    cfg.length_prefixed_packets[0].body+=b'\0';studio.public_state();assert cfg.reads==2
    new=Config();entries[0].runtime_data.device_config=new;studio.public_state();assert new.reads==1
    entries.clear();studio.public_state();assert studio.mode_cache=={}


def test_legacy_colour24_inferred_attempt_without_inline_frames(adapter,monkeypatch):
    from studio_under_test.pipeline import LegacyDriveFrames
    from studio_under_test.colour24 import Mode
    from contextlib import asynccontextmanager
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        cfg=types.SimpleNamespace(displays=[object()]); sent=[]
        mode=Mode(0,6,'colour24',4,3,25,30,0,'calibration-inferred')
        payload=LegacyDriveFrames(mode,b'three prepared frames')
        @asynccontextmanager
        async def transaction():yield
        legacy=types.SimpleNamespace(_uploader=types.SimpleNamespace(supports_compression=True),_channel=object(),_transaction=transaction)
        @asynccontextmanager
        async def connect(**kwargs):
            yield types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=legacy,profile=types.SimpleNamespace(drive_mode_names=['full']))
        od=types.ModuleType('opendisplay');od.connect=connect;od.RefreshMode=types.SimpleNamespace(FULL=object());monkeypatch.setitem(sys.modules,'opendisplay',od)
        encoder=types.ModuleType('opendisplay.encoding');encoder.FIRMWARE_ZLIB_WINDOW_BITS=9
        def fail_compress(*a,**kw):raise AssertionError('No inline data before START confirmation')
        encoder.compress_image_data=fail_compress;monkeypatch.setitem(sys.modules,'opendisplay.encoding',encoder)
        drive=types.ModuleType('opendisplay.device.drive_write')
        async def write(uploader,channel,actual,frames,*,stream,refresh,progress_callback):
            assert actual is mode and stream is None
            sent.append(frames);return 22
        drive.drive_write=write;monkeypatch.setitem(sys.modules,'opendisplay.device.drive_write',drive)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj','colour24_mode_source':mode.source},payload))
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        result=await studio.send('d',swatches(30,20),Settings(mode='colour24'),22)
        assert sent==[payload.frames] and result['status']=='sent' and result['colour24_mode_source']=='calibration-inferred'
        async def reject(*a,**kw):raise RuntimeError('Firmware refused START')
        drive.drive_write=reject
        with pytest.raises(RuntimeError,match='Firmware refused START'):await studio.send('d',swatches(30,20),Settings(mode='colour24'),22)
        assert studio.data['history'][0]['status']=='failed' and len(sent)==1
    asyncio.run(run())


def test_failed_colour24_preserves_live_and_cached_metadata(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass())
        def cfg(scheme):
            return types.SimpleNamespace(displays=[types.SimpleNamespace(instance_number=0,color_scheme=scheme,pixel_width=800,pixel_height=480,panel_ic_type=35)],length_prefixed_packets=[])
        cached=cfg(4);live=cfg(7);runtime=types.SimpleNamespace(upload_task=None,device_config=cached)
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        studio.palette=lambda *a:None
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=live))
            async def __aexit__(self,*a):pass
        od=types.ModuleType('opendisplay');od.__version__='8.3.1';od.connect=lambda **kw:Connection()
        monkeypatch.setitem(sys.modules,'opendisplay',od)
        def fail(*a):raise RuntimeError('legacy non-Spectra encoder')
        monkeypatch.setattr(adapter,'prepare',fail)
        with pytest.raises(RuntimeError,match='legacy non-Spectra'):await studio.send('d',swatches(30,20),Settings(mode='colour24'),22)
        rec=await studio.history_detail(studio.data['history'][0]['id'])
        assert rec['status']=='failed' and rec['studio_version']==adapter.VERSION
        assert rec['colour24_live_config']['displays'][0]['color_scheme']==7
        assert rec['colour24_cached_config']['displays'][0]['color_scheme']==4
        assert rec['colour24_library_runtime']=='8.3.1'
        assert not studio.jobs and runtime.upload_task is None
    asyncio.run(run())


def test_imported_profile_persistence_preview_and_isolation(adapter,monkeypatch):
    from test_colour24 import captured_readback,incomplete_panel35
    from studio_under_test.colour24 import resolve
    async def run():
        cfg=incomplete_panel35();studio,_,_=discovery_fixture(adapter,monkeypatch,[cfg,incomplete_panel35()])
        await studio.set_colour24_profile('d0',captured_readback())
        def prep(data,config,s,p):
            assert resolve(config)[0].mode_index==9
            return {'preview':'image'},object()
        monkeypatch.setattr(adapter,'prepare',prep)
        assert (await studio.preview('d0',b'image',Settings(mode='colour24')))['profile']=='imported-readback'
        assert 'display_packets' not in studio.public_state()['colour24_profiles']['d0']
        assert studio.store.data['colour24_profiles']['d0']['mode_index']==9
        with pytest.raises(ValueError,match='Import this display'):await studio.preview('d1',b'image',Settings(mode='colour24'))
        await studio.set_colour24_profile('d0',None)
        assert studio.data['colour24_profiles']=={}
        assert cfg.displays[0].color_scheme==0
    asyncio.run(run())


@pytest.mark.parametrize('reread_valid,firmware_changed',[(True,False),(False,False),(False,True)])
def test_colour24_real_capture_send_preparation(adapter,monkeypatch,reread_valid,firmware_changed):
    from test_colour24 import captured_readback,incomplete_panel35
    from studio_under_test.colour24 import resolve,validate_readback,imported_config
    from contextlib import asynccontextmanager
    async def run():
        cfg=incomplete_panel35();raw=captured_readback();studio,entries,_=discovery_fixture(adapter,monkeypatch,[cfg])
        e=entries[0];e.unique_id='address';e.data={}
        await studio.set_colour24_profile('d0',raw)
        from studio_under_test.pipeline import LegacyDriveFrames
        called=[];frames=bytes(576000)
        async def read():
            called.append('read')
            return imported_config(validate_readback(raw,cfg),cfg) if reread_valid else cfg
        async def firmware():
            called.append('firmware')
            return dict(major=3,minor=5 if firmware_changed else 4,patch=0)
        @asynccontextmanager
        async def transaction():yield
        legacy=types.SimpleNamespace(read_firmware_version=firmware,_transaction=transaction,_uploader=types.SimpleNamespace(supports_compression=True),_channel=object())
        @asynccontextmanager
        async def connect(**kw):
            assert kw['rotate_legacy_key'] is False
            yield types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg,read=read),legacy=legacy)
        od=types.ModuleType('opendisplay');od.__version__='8.3.1';od.connect=connect;od.RefreshMode=types.SimpleNamespace(FULL=object());monkeypatch.setitem(sys.modules,'opendisplay',od)
        encoding=types.ModuleType('opendisplay.encoding');encoding.FIRMWARE_ZLIB_WINDOW_BITS=9
        def fail_compress(*a,**kw):raise AssertionError('No frame data inline in START')
        encoding.compress_image_data=fail_compress;monkeypatch.setitem(sys.modules,'opendisplay.encoding',encoding)
        drive=types.ModuleType('opendisplay.device.drive_write')
        async def write(uploader,channel,mode,data,*,stream,refresh,progress_callback):
            assert (mode.mode_index,mode.passes)==(9,3) and data is frames and stream is None
            called.append('sent');return 26
        drive.drive_write=write;monkeypatch.setitem(sys.modules,'opendisplay.device.drive_write',drive)
        def prep(data,config,s,p):
            mode,cal=resolve(config);assert (mode.mode_index,mode.passes)==(9,3)
            called.append('prepare');return {'preview':'YWJj'},LegacyDriveFrames(mode,frames)
        monkeypatch.setattr(adapter,'prepare',prep)
        if firmware_changed:
            with pytest.raises(RuntimeError,match='Firmware changed'):await studio.send('d0',swatches(30,20),Settings(mode='colour24'),23.6)
            assert called==['read','firmware']
        else:
            rec=await studio.send('d0',swatches(30,20),Settings(mode='colour24'),23.6)
            assert rec['colour24_config_source']==('native' if reread_valid else 'imported-readback')
            assert called==(['read','prepare','sent'] if reread_valid else ['read','firmware','prepare','sent'])
        rec=await studio.history_detail(studio.data['history'][0]['id'])
        assert rec['colour24_reread_config']['displays'][0]['color_scheme']==(4 if reread_valid else 0)
        assert 'colour24_reread_config' not in studio.public_state()['history'][0]
        assert cfg.displays[0].color_scheme==0
        if not firmware_changed:
            class DriveModeSubstitutedError(Exception):
                actual=0;temp_c=23
            async def refuse(*a,**kw):raise DriveModeSubstitutedError()
            drive.drive_write=refuse
            sent_count=called.count('sent')
            with pytest.raises(RuntimeError,match='firmware selected mode 0 instead of colour24 at panel temperature 23 °C; no image frames sent'):
                await studio.send('d0',swatches(30,20),Settings(mode='colour24'),23.6)
            assert called.count('sent')==sent_count
            failed=studio.data['history'][0]
            assert failed['status']=='failed' and failed['reported_panel_temperature']==23 and failed['actual_drive_mode']==0
    asyncio.run(run())


def native_temp_fixture(adapter,monkeypatch,studio):
    registry=sys.modules['homeassistant.helpers.entity_registry']
    entries=[types.SimpleNamespace(entity_id='sensor.odc44e73_temperatura',platform='opendisplay',config_entry_id='e0',original_device_class='temperature'),
             types.SimpleNamespace(entity_id='sensor.fake',platform='template',config_entry_id='e0',original_device_class='temperature'),
             types.SimpleNamespace(entity_id='sensor.other_display',platform='opendisplay',config_entry_id='e1',original_device_class='temperature')]
    monkeypatch.setattr(registry,'async_entries_for_device',lambda *a,**kw:entries)
    studio.hass.states={'sensor.odc44e73_temperatura':temp_state(27),'sensor.room':temp_state(23.7),'sensor.fake':temp_state(99)}
    return entries


def test_automatic_device_temperature_separate_from_room(adapter,monkeypatch):
    async def run():
        studio,_,_=discovery_fixture(adapter,monkeypatch,[types.SimpleNamespace(displays=[types.SimpleNamespace(pixel_width=800,pixel_height=480,color_scheme=4)])]); native_temp_fixture(adapter,monkeypatch,studio)
        await studio.set_temperature_source('d0','sensor.room')
        s=studio.temperature_snapshot('d0')
        assert s=={'device_temperature':27.,'device_temperature_entity':'sensor.odc44e73_temperatura','ambient_temperature':23.7,'ambient_temperature_entity':'sensor.room'}
        assert studio.resolve_temperature('d0')==(27.,'sensor.odc44e73_temperatura')
        assert studio.public_state()['temperatures']['d0']==s
        studio.hass.states['sensor.odc44e73_temperatura']=temp_state('unavailable')
        assert studio.resolve_temperature('d0')==(23.7,'sensor.room')
        assert studio.temperature_snapshot('d0')['device_temperature'] is None
        await studio.set_temperature_source('d0','sensor.odc44e73_temperatura')
        assert studio.temperature_snapshot('d0')['ambient_temperature_entity'] is None
    asyncio.run(run())


def test_temperature_is_not_guessed_when_ambiguous(adapter,monkeypatch):
    studio,_,_=discovery_fixture(adapter,monkeypatch,[types.SimpleNamespace(displays=[object()])]); entries=native_temp_fixture(adapter,monkeypatch,studio)
    entries.append(types.SimpleNamespace(entity_id='sensor.second',platform='opendisplay',config_entry_id='e0',original_device_class='temperature'))
    assert studio.device_temperature_entity('d0') is None


def test_migration_preserves_exact_assets_and_metadata(adapter):
    async def run():
        import base64,json
        studio=adapter.Studio(Hass()); encoded=base64.b64encode(b'original photo bytes').decode()
        original={'presets':{'a':{'dither':'burkes'}},'history':[{'id':'one','source':encoded,'preview':encoded,'colour24_live_config':{'displays':[{'panel':35}]}}]}
        studio.store.data=original
        await studio.load()
        assert studio.data['presets']==original['presets']
        assert isinstance(studio.data['history'][0]['source'],dict)
        assert isinstance(studio.data['history'][0]['colour24_live_config'],dict)
        detail=await studio.history_detail('one',('source','preview','colour24_live_config'))
        assert detail['source']==encoded and detail['preview']==encoded
        assert detail['colour24_live_config']==original['history'][0]['colour24_live_config']
        assert len(list(studio.assets.path.iterdir()))==2
        assert encoded not in json.dumps(studio.store.data)
        restored=adapter.Studio(studio.hass);restored.store=studio.store;await restored.load()
        assert await restored.history_detail('one',('source','preview','colour24_live_config'))==detail
    asyncio.run(run())


def test_migration_failure_keeps_old_store_and_retries(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());old={'history':[{'id':'old','source':'YQ==','preview':'Yg=='}]};studio.store.data=old
        async def fail(*a):raise OSError('disk full')
        original_save=studio.store.async_save;monkeypatch.setattr(studio.store,'async_save',fail)
        with pytest.raises(OSError): await studio.load()
        assert studio.store.data is old and studio.data['history'][0]['source']=='YQ=='
        monkeypatch.setattr(studio.store,'async_save',original_save)
        await studio.load(); assert (await studio.history_detail('old',('source',)))['source']=='YQ=='
    asyncio.run(run())


def test_failed_commit_and_delete_never_collect_live_asset(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());await studio.record({'id':'a','source':b'original'})
        ref=studio.get_history('a')['source']; original_save=studio.store.async_save
        async def fail(*a):raise OSError('metadata write failed')
        monkeypatch.setattr(studio.store,'async_save',fail)
        with pytest.raises(OSError):await studio.delete('history','a')
        assert studio.assets.read(ref)==b'original' and studio.get_history('a')
        with pytest.raises(OSError):await studio.record({'id':'b','source':b'new'})
        assert [x['id'] for x in studio.data['history']]==['a']
        monkeypatch.setattr(studio.store,'async_save',original_save)
        await studio.delete('history','a');assert not list(studio.assets.path.iterdir())
    asyncio.run(run())


def test_asset_budget_and_deduplication(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());monkeypatch.setattr(adapter,'MAX_DISK',8)
        await studio.record({'id':'a','source':b'abc','preview':'YWJj'})
        await studio.record({'id':'b','source':b'abc','preview':'ZGVm'})
        assert studio.assets.size(studio.data['history'])==6
        await studio.record({'id':'c','source':b'123456'})
        assert [x['id'] for x in studio.data['history']]==['c']
        assert studio.assets.size(studio.data['history'])==6 and len(list(studio.assets.path.iterdir()))==1
        with pytest.raises(ValueError,match='disk budget'):await studio.record({'id':'big','source':b'123456789'})
        assert studio.get_history('c')
        await studio.record({'id':'d','source':b'123456'})
        assert len(list(studio.assets.path.iterdir()))==1
    asyncio.run(run())


def test_executor_cancel_does_not_release_processor(adapter):
    async def run():
        studio=adapter.Studio(Hass()); started=asyncio.Event(); release=asyncio.Event()
        async def executor(*a):started.set();await release.wait();return 'result'
        studio.hass.async_add_executor_job=executor
        task=asyncio.create_task(studio.process(lambda:None));await started.wait();task.cancel()
        await asyncio.sleep(0);assert studio.processing.locked() and not task.done()
        with pytest.raises(RuntimeError,match='busy'):await studio.process(lambda:None)
        task.cancel();await asyncio.sleep(0);assert studio.processing.locked()
        release.set()
        with pytest.raises(asyncio.CancelledError):await task
        assert not studio.processing.locked() and not studio.executor_tasks
    asyncio.run(run())


def test_cancelled_commit_finishes_before_collect(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());await studio.record({'id':'old','source':b'old'})
        started=asyncio.Event(); release=asyncio.Event(); save=studio.store.async_save
        async def delayed(data):started.set();await release.wait();await save(data)
        monkeypatch.setattr(studio.store,'async_save',delayed)
        task=asyncio.create_task(studio.delete('history','old'));await started.wait();task.cancel();await asyncio.sleep(0)
        assert studio.get_history('old') and not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):await task
        assert studio.store.data['history']==studio.data['history']==[] and not list(studio.assets.path.iterdir())
    asyncio.run(run())


def test_restore_deleted_palette_snapshot(adapter):
    async def run():
        studio=adapter.Studio(Hass());rgb=[[0,0,0],[255,255,255],[255,255,0],[255,0,0],[0,0,255],[0,255,0]]
        saved={'device_id':'d0','mode':'full','rgb':rgb,'temperature':27.,'temperature_kind':'device','temperature_entity':'sensor.display'}
        await studio.record({'id':'a','device_id':'d0','settings':{'palette':'@auto'},'source':b'abc','palette_snapshot':saved})
        r=await studio.reuse('a');assert r['source']=='YWJj'
        name=r['settings']['palette'];assert studio.data['palettes'][name]==saved
        assert (await studio.reuse('a'))['settings']['palette']==name
    asyncio.run(run())


def test_auto_palette_bound_to_native_sensor(adapter,monkeypatch):
    async def run():
        studio,_,_=discovery_fixture(adapter,monkeypatch,[types.SimpleNamespace(displays=[types.SimpleNamespace(color_scheme=4)])]);native_temp_fixture(adapter,monkeypatch,studio)
        rgb=[[0,0,0],[255,255,255],[255,255,0],[255,0,0],[0,0,255],[0,255,0]]
        await studio.save_palette('d0','warm',rgb)
        assert studio.data['palettes']['warm']['temperature_kind']=='device'
        assert studio.palette_record(Settings(palette='@auto'),'d0')[0]=='warm'
        studio.hass.states['sensor.odc44e73_temperatura']=temp_state(22)
        with pytest.raises(ValueError,match='within 3'):studio.palette_record(Settings(palette='@auto'),'d0')
    asyncio.run(run())


def test_custom_colour24_requires_recorded_matching_chart(adapter,monkeypatch):
    async def run():
        studio,_,_=discovery_fixture(adapter,monkeypatch,[types.SimpleNamespace(displays=[object()])]);native_temp_fixture(adapter,monkeypatch,studio)
        rgb=[[i*9,i*5,i*3] for i in range(24)]
        with pytest.raises(ValueError,match='chart first'):await studio.save_palette('d0','no',rgb,mode='colour24')
        await studio.record({'id':'chart','device_id':'d0','settings':{'mode':'colour24'},'status':'sent','calibration_chart':True,'temperature':23.7,'device_temperature':27.,'device_temperature_entity':'sensor.odc44e73_temperatura','colour24_calibration_signature':'sig'})
        await studio.save_palette('d0','measured24',rgb,mode='colour24',chart_id='chart')
        p=studio.palette(Settings(mode='colour24',palette24='measured24'),'d0')
        assert p['signature']=='sig' and p['temperature']==27 and p['rgb']==rgb
        with pytest.raises(ValueError,match='device and mode'):studio.palette(Settings(palette='measured24'),'d0')
    asyncio.run(run())


def test_preview_hash_refuses_different_live_frame(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        cfg=types.SimpleNamespace(displays=[object()]); calls=[]
        async def send(frame,progress_callback):calls.append(frame)
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=types.SimpleNamespace(upload_prepared_image=send))
            async def __aexit__(self,*a):pass
        od=types.ModuleType('opendisplay');od.connect=lambda **kw:Connection();monkeypatch.setitem(sys.modules,'opendisplay',od)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj','frame_sha256':'b'*64},'frame'))
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        with pytest.raises(RuntimeError,match='differs from the preview'):await studio.send('d',b'data',Settings(),expected_frame='a'*64)
        assert not calls and studio.data['history'][0]['status']=='failed'
        assert (await studio.send('d',b'data',Settings(),expected_frame='b'*64))['status']=='sent' and calls==['frame']
    asyncio.run(run())


def test_missing_store_never_collects_orphaned_history_on_startup(adapter):
    async def run():
        studio=adapter.Studio(Hass());ref=studio.assets.put(b'old source')
        assert studio.store.data is None
        await studio.load()
        assert studio.assets.read(ref)==b'old source'
    asyncio.run(run())


def test_comparison_single_source_four_sequential_scores(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());cfg=object();data=b'one source';seen=[]
        monkeypatch.setattr(adapter,'offline_spectra_config',lambda:cfg)
        def prep(payload,c,s,p,score):
            assert c is cfg and score is True and payload is data
            seen.append(s.dither)
            return {'preview':'abc','frame_sha256':'a'*64,'metrics':{'mean_delta_e76_blur2':2}},object()
        monkeypatch.setattr(adapter,'prepare',prep)
        results=await studio.compare(None,data,Settings())
        assert seen==['floyd-steinberg','burkes','stucki','jarvis-judice-ninke']
        assert [x['name'] for x in results]==seen and all(x['metrics']['mean_delta_e76_blur2']==2 for x in results)
    asyncio.run(run())


def test_external_render_send_keeps_original_and_exact_replay(adapter,monkeypatch):
    from test_external import sample,NATIVE,HASH
    from studio_under_test.external import parse_external
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        cfg=types.SimpleNamespace(displays=[object()]);sent=[];payload=object()
        async def send(frame,progress_callback):sent.append(frame)
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=types.SimpleNamespace(upload_prepared_image=send))
            async def __aexit__(self,*a):pass
        od=types.ModuleType('opendisplay');od.connect=lambda **kw:Connection();monkeypatch.setitem(sys.modules,'opendisplay',od)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj','frame_sha256':HASH,'original':'YWJj'},payload))
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={});studio.palette=lambda *a:None
        data,x=sample();ext=parse_external(x,NATIVE,HASH)
        rid='e'*32;studio.start_send(rid,'d',data,NATIVE,expected_frame=HASH,external=ext);await asyncio.gather(*list(studio.request_tasks))
        receipt=studio.send_status(rid);assert receipt['status']=='sent' and sent==[payload]
        rec=studio.get_history(receipt['history_id']);assert rec['external_source']==rec['source'] and rec['external_render']['version']=='1.4.2'
        replay=await studio.reuse(rec['id']);assert replay['external']==x and replay['source']==x['source']
        assert (await studio.history_detail(rec['id']))['original_mime']=='image/jpeg'
        # A stale preview must never dispatch a physical write.
        with pytest.raises(RuntimeError,match='differs from the preview'):await studio.send('d',data,NATIVE,expected_frame='b'*64,external=ext)
        assert sent==[payload] and runtime.upload_task is None
    asyncio.run(run())


def test_epd_summary_excludes_source_and_detailed_options(adapter):
    h={'id':'h','source':{'sha256':'a','size':1},'external_source':{'sha256':'b','size':2},'external_render':{'version':'1.4.2','settings':{'preset':'balanced','fit':'cover'},'effective_options':{'long':'secret'},'palette':[1,2,3]},'preview':'ignored'}
    assert adapter.Studio.history_summary(h)=={'id':'h','external_render':{'version':'1.4.2','settings':{'preset':'balanced'}}}


def test_colour24_epd_recipe_actual_prepare_send_replay_and_refusal(adapter,monkeypatch):
    """Use actual recipe preparation and a wire-packing double; no BLE hardware."""
    from test_recipe24 import cfg,marker,png,recipe_settings,encoder_double
    from studio_under_test.recipe24 import profile
    from studio_under_test.external import parse_external
    from contextlib import asynccontextmanager
    import base64,copy
    async def run():
        live=cfg();studio,entries,_=discovery_fixture(adapter,monkeypatch,[live]);entry=entries[0];entry.unique_id='address';entry.data={}
        p=await studio.recipe_profile('d0');assert p==profile(live)
        s=recipe_settings(p);data=png(marker());encoder_double(monkeypatch)
        actual=await studio.preview('d0',data,s);expected=actual['frame_sha256'];sent=[]
        source=swatches(800,480);meta={'version':'1.4.2','settings':dict(palette='colour24:',preset='balanced',algorithm='preset',matching='preset',fit='cover',rotation=0,engine='auto',serpentine=True,refine=False),'palette':p['palette'],'effective_options':{},'width':800,'height':480,'recipe_token':p['token']}
        x={'source':base64.b64encode(source).decode(),'metadata':meta};ext=parse_external(x,s,expected)
        @asynccontextmanager
        async def transaction():yield
        legacy=types.SimpleNamespace(_transaction=transaction,_uploader=types.SimpleNamespace(supports_compression=True),_channel=object())
        @asynccontextmanager
        async def connect(**kw):yield types.SimpleNamespace(config=types.SimpleNamespace(cached=live),legacy=legacy)
        od=types.ModuleType('opendisplay');od.__version__='8.3.1';od.connect=connect;od.RefreshMode=types.SimpleNamespace(FULL=object());monkeypatch.setitem(sys.modules,'opendisplay',od)
        encoding=types.ModuleType('opendisplay.encoding');encoding.FIRMWARE_ZLIB_WINDOW_BITS=9
        def fail_compress(*a,**kw):raise AssertionError('No inline frames before firmware START confirmation')
        encoding.compress_image_data=fail_compress;monkeypatch.setitem(sys.modules,'opendisplay.encoding',encoding)
        drive=types.ModuleType('opendisplay.device.drive_write')
        async def write(uploader,channel,mode,data,*,stream,refresh,progress_callback):
            import hashlib
            assert stream is None and (mode.mode_index,mode.passes)==(9,3) and len(data)==576000
            assert hashlib.sha256(data).hexdigest()==expected;sent.append(data);return 27
        drive.drive_write=write;monkeypatch.setitem(sys.modules,'opendisplay.device.drive_write',drive)
        rec=await studio.send('d0',data,s,expected_frame=expected,external=ext)
        assert len(sent)==1 and rec['reported_panel_temperature']==27 and rec['status']=='sent'
        replay=await studio.reuse(rec['id']);assert replay['external']==x and base64.b64decode(replay['source'])==data
        assert (await studio.preview('d0',base64.b64decode(replay['source']),Settings.parse(replay['settings'])))['frame_sha256']==expected
        with pytest.raises(RuntimeError,match='differs from the preview'):await studio.send('d0',data,s,expected_frame='a'*64,external=ext)
        with pytest.raises(ValueError,match='validate the Colour24'):await studio.send('d0',data,s,external=ext)
        invalid=copy.deepcopy(x);invalid['metadata']['palette'][1]['color']='#123456'
        with pytest.raises(RuntimeError,match='provenance differs'):await studio.send('d0',data,s,expected_frame=expected,external=parse_external(invalid,s,expected))
        class DriveModeSubstitutedError(Exception):actual=0;temp_c=23
        async def refuse(*a,**kw):raise DriveModeSubstitutedError()
        drive.drive_write=refuse
        with pytest.raises(RuntimeError,match='firmware selected mode 0 instead of colour24'):await studio.send('d0',data,s,expected_frame=expected,external=ext)
        assert len(sent)==1 and entry.runtime_data.upload_task is None
    asyncio.run(run())


def test_manual_send_invalidates_managed_session_only(adapter,monkeypatch):
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime)
        studio.palette=lambda *a:None
        invalidated=[];studio.pages=types.SimpleNamespace(invalidate_external=invalidated.append)
        async def fake(*args):return {'status':'sent'}
        monkeypatch.setattr(studio,'_send',fake)
        await studio.send('d',b'data',Settings(),page_managed=True);assert not invalidated
        await studio.send('d',b'data',Settings());assert invalidated==['d']
    asyncio.run(run())


@pytest.mark.parametrize('eligible',[True,False])
def test_fast_refresh_native_api_and_timing(adapter,monkeypatch,eligible):
    from test_colour24 import config,mode_packet
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        cfg=config(mode_packet(name=b'fast' if eligible else b'full',passes=1))
        studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        studio.palette=lambda *a:None
        studio.temperature_snapshot=lambda *a,**kw:{'device_temperature':27,'device_temperature_entity':'sensor.test'}
        payload=object();sent=[]
        refresh=Enum('RefreshMode',{'FULL':0,'FAST':1})
        async def send(frame,progress_callback,refresh_mode=refresh.FULL):
            sent.append((frame,refresh_mode));progress_callback(10,10)
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=types.SimpleNamespace(upload_prepared_image=send))
            async def __aexit__(self,*a):pass
        od=types.ModuleType('opendisplay');od.connect=lambda **kw:Connection();od.RefreshMode=refresh
        monkeypatch.setitem(sys.modules,'opendisplay',od)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj','sha256':'hash'},payload))
        s=Settings(engine='native-png',dither='none')
        result=await studio.send('d',b'data',s,page_managed=True,fast_refresh=True)
        assert sent==[(payload,refresh.FAST if eligible else refresh.FULL)]
        assert result['refresh_requested']==('fast' if eligible else 'full')
        assert result['timing']['total_s']>=0
        assert 'after_transfer_callback_s' in result['timing']
        with pytest.raises(ValueError,match='managed native text'):await studio.send('d',b'data',Settings(),fast_refresh=True)
    asyncio.run(run())


@pytest.mark.parametrize('scenario',['quick','experimental','benchmark','partial','temperature','wrong-library','substituted','bad-frame','missing-benchmark'])
def test_named_refresh_no_inline_and_no_retry(adapter,monkeypatch,scenario):
    import hashlib, zlib
    from contextlib import asynccontextmanager
    from test_refresh import capture
    async def run():
        studio=adapter.Studio(Hass());runtime=types.SimpleNamespace(upload_task=None)
        cfg=capture(); studio.entry=lambda _:types.SimpleNamespace(runtime_data=runtime,unique_id='address',data={})
        studio.palette=lambda *a:None
        studio.temperature_snapshot=lambda *a,**kw:{'device_temperature':31 if scenario in ('temperature','missing-benchmark') else 27,'device_temperature_entity':'sensor.test'}
        frame=b'\x11'*192000;prepared=(frame,zlib.compress(frame,wbits=9),None);calls=[]
        refresh=Enum('RefreshMode',{'FULL':0,'FAST':1})
        @asynccontextmanager
        async def transaction():
            yield
        async def legacy_send(payload,progress_callback):
            calls.append(('legacy',payload));progress_callback(10,10)
        async def drive_write(uploader,channel,mode,frames,*,stream,refresh,progress_callback,metrics=None):
            calls.append(('named',mode.name,frames,stream,refresh))
            if scenario=='substituted':
                class DriveModeSubstitutedError(Exception): pass
                err=DriveModeSubstitutedError();err.actual=0;err.temp_c=31;raise err
            progress_callback(len(frames),len(frames));return 27
        legacy=types.SimpleNamespace(upload_prepared_image=legacy_send,_transaction=transaction,_uploader=object(),_channel=object())
        class Connection:
            async def __aenter__(self):return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),legacy=legacy)
            async def __aexit__(self,*a):pass
        od=types.ModuleType('opendisplay');od.__version__='8.3.2' if scenario=='wrong-library' else '8.3.1';od.connect=lambda **kw:Connection();od.RefreshMode=refresh
        from studio_under_test import transport_guard
        monkeypatch.setitem(sys.modules,'opendisplay',od);monkeypatch.setattr(transport_guard,'guarded_drive_write',drive_write)
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'YWJj','sha256':'hash','frame_sha256':'invalid' if scenario=='bad-frame' else hashlib.sha256(frame).hexdigest()},prepared))
        s=Settings(engine='native-png',dither='none')
        kw={'benchmark_mode':'faster_warm'} if scenario in ('benchmark','missing-benchmark') else {'refresh_strategy':'partial' if scenario=='partial' else 'experimental' if scenario=='experimental' else 'quick'}
        if scenario in ('substituted','bad-frame','missing-benchmark'):
            with pytest.raises(RuntimeError):await studio.send('d',b'data',s,page_managed=True,**kw)
            assert len(calls)==(1 if scenario=='substituted' else 0)
        else:
            result=await studio.send('d',b'data',s,page_managed=True,**kw)
            if scenario in ('quick','experimental','benchmark'):
                expected='full_quick' if scenario=='quick' else 'faster_warm'
                assert len(calls)==1 and calls[0][:3]==('named',expected,frame) and calls[0][4]==refresh.FULL
                assert zlib.decompress(calls[0][3])==frame and len(calls[0][3])<=len(prepared[1])
                assert result['timing']['transport']=='guarded-zlib-v2'
                assert result['refresh_requested']==result['refresh_actual']==expected
                assert result['reported_panel_temperature']==27 and result['refresh_signature']
            else:
                assert calls==[('legacy',prepared)] and result['refresh_requested']=='full' and result['refresh_fallback']
                assert 'refresh_actual' not in result
        assert runtime.upload_task is None and not studio.jobs
    asyncio.run(run())
