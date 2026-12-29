"""Exercise ownership, cancellation, and transmission routing with explicit doubles."""
import asyncio
import sys
import types
from enum import Enum
import pytest
from studio_under_test.pipeline import Settings, swatches

@pytest.fixture
def adapter(monkeypatch):
    modules={name:types.ModuleType(name) for name in ('homeassistant','homeassistant.components','homeassistant.components.bluetooth','homeassistant.config_entries','homeassistant.helpers','homeassistant.helpers.device_registry','homeassistant.helpers.storage')}
    for name,m in modules.items(): monkeypatch.setitem(sys.modules,name,m)
    modules['homeassistant.components.bluetooth'].async_ble_device_from_address=lambda *a,**kw: object()
    modules['homeassistant.config_entries'].ConfigEntryState=Enum('ConfigEntryState',{'LOADED':1})
    modules['homeassistant.helpers'].device_registry=modules['homeassistant.helpers.device_registry']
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
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'abc','sha256':'hash'},payload))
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
            calls.append((config,settings,palette)); return {'preview':'png','original':'original'},object()
        monkeypatch.setattr(adapter,'prepare',prep)
        def no_ble(*a,**kw): raise AssertionError('Preview attempted BLE')
        monkeypatch.setattr(adapter,'async_ble_device_from_address',no_ble)
        for device_id in (None,''):
            r=await studio.preview(device_id,b'image',Settings())
            assert r['profile']=='offline_spectra6_800x480' and r['preview']=='png'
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
            await studio.record({'id':'history1','preview':'png','source':'private'})
            return {'id':'history1','status':'sent','preview':'png','source':'private'}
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
        assert studio.sent_preview(rid)=={'preview':'png'}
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
        with pytest.raises(ValueError):studio.sent_preview(rid)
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
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'abc'},'frame'))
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
def test_invalid_temperature_prevents_send(adapter,monkeypatch,bad):
    async def run():
        studio,entries,_=discovery_fixture(adapter,monkeypatch,[types.SimpleNamespace(displays=[object()])]);studio.hass.states={'sensor.temp':bad}
        studio.data['temperature_sources']['d0']='sensor.temp'
        async def fail(*a):raise AssertionError('Physical send attempted with invalid temperature')
        monkeypatch.setattr(studio,'_send',fail)
        with pytest.raises(ValueError):await studio.send('d0',b'data',Settings())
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
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'abc'},'frame'))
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
        monkeypatch.setattr(adapter,'prepare',lambda *a:({'preview':'abc','colour24_mode_source':mode.source},payload))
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
        rec=studio.data['history'][0]
        assert rec['status']=='failed' and rec['studio_version']=='0.1.8'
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
            called.append('prepare');return {'preview':'abc'},LegacyDriveFrames(mode,frames)
        monkeypatch.setattr(adapter,'prepare',prep)
        if firmware_changed:
            with pytest.raises(RuntimeError,match='Firmware changed'):await studio.send('d0',swatches(30,20),Settings(mode='colour24'),23.6)
            assert called==['read','firmware']
        else:
            rec=await studio.send('d0',swatches(30,20),Settings(mode='colour24'),23.6)
            assert rec['colour24_config_source']==('native' if reread_valid else 'imported-readback')
            assert called==(['read','prepare','sent'] if reread_valid else ['read','firmware','prepare','sent'])
        rec=studio.data['history'][0]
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
