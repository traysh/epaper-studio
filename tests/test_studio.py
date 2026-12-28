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
                return types.SimpleNamespace(config=types.SimpleNamespace(cached=cfg),profile=types.SimpleNamespace(drive_mode_names=['colour24']),legacy=types.SimpleNamespace(upload_prepared_image=send),display=types.SimpleNamespace(show_prepared=send))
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
