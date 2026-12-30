"""ePaper Studio managed session and upload status sensors."""
from homeassistant.components.sensor import SensorEntity,SensorDeviceClass
from homeassistant.const import PERCENTAGE
from .entity import StudioEntity,add_discovered

DESCRIPTIONS=(
    ('session','Studio session','mdi:image-multiple'),
    ('collection','Studio collection','mdi:bookshelf'),
    ('page','Studio page','mdi:book-open-page-variant'),
    ('page_count','Studio page count','mdi:book-open-outline'),
    ('progress','Studio upload progress','mdi:progress-upload'),
    ('last_attempt','Studio last upload attempt','mdi:clock-outline'),
    ('last_render','Studio last render','mdi:file-image-outline'),
    ('last_result','Studio last upload result','mdi:information-outline'),
)

class StudioSensor(StudioEntity,SensorEntity):
    def __init__(self,coordinator,device,key,name,icon):
        super().__init__(coordinator,device,key,name,icon)
        if key in ('last_attempt','last_render'): self._attr_device_class=SensorDeviceClass.TIMESTAMP
        if key=='progress': self._attr_native_unit_of_measurement=PERCENTAGE
    @property
    def native_value(self): return self.snapshot.get(self.key)
    @property
    def extra_state_attributes(self):
        s=self.snapshot
        if self.key=='collection': return {'collection_id':s.get('collection_id')}
        if self.key=='last_render': return {'collection_id':s.get('last_render_id'),'title':s.get('last_render_title'),'kind':s.get('last_render_kind'),'page_count':s.get('last_render_pages')}
        if self.key=='last_result': return {'mode':s.get('last_mode'),'history_id':s.get('last_history_id')}
        return None

async def async_setup_entry(hass,entry,async_add_entities):
    add_discovered(hass,entry,async_add_entities,StudioSensor,DESCRIPTIONS)
