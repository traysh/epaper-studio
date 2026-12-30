"""Run against HA 2026.12.3, independently of the mocked unit suite."""
import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import types
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
package=types.ModuleType('studio_under_test');package.__path__=[str(ROOT/'custom_components/epaper_studio')];sys.modules['studio_under_test']=package
from homeassistant.core import HomeAssistant
from studio_under_test.render_actions import register_actions
from studio_under_test.sensor import StudioSensor
from studio_under_test.binary_sensor import StudioBinarySensor
from test_render_actions import make_studio

async def main():
    with tempfile.TemporaryDirectory() as tmp:
        hass=HomeAssistant(config_dir=tmp)
        s=await make_studio(Path(tmp));hass.data['epaper_studio']=s
        async def media(*args):raise AssertionError('No media needed')
        register_actions(hass,media)
        result=await hass.services.async_call('epaper_studio','render_text',{'device_id':'d','text':'Hello','slot':'test'},blocking=True,return_response=True)
        assert result['page_count']==1 and not result['shown']
        await hass.services.async_call('epaper_studio','render_text',{'device_id':'d','text':'Updated','slot':'test'},blocking=True)
        out=await hass.services.async_call('epaper_studio','list_collections',{},blocking=True,return_response=True)
        assert len(out['collections'])==1 and out['collections'][0]['collection_id']==result['collection_id']
        coordinator=SimpleNamespace(data={'d':{'session':'document','colour24_eligible':None}},last_update_success=True)
        device=SimpleNamespace(id='d',identifiers={('opendisplay','test')},connections=set())
        sensor=StudioSensor(coordinator,device,'session','Studio session','mdi:image')
        binary=StudioBinarySensor(coordinator,device,'colour24_eligible','Thermal','mdi:thermometer')
        assert sensor.available and sensor.native_value=='document' and sensor.unique_id=='d_session'
        assert not binary.available and binary.is_on is None
        assert sensor.device_info['identifiers']==device.identifiers
        print('HA service response, validation and entity API smoke passed')

if __name__=='__main__': asyncio.run(main())
