"""Studio readiness and advisory managed-state binary sensors."""
from homeassistant.components.binary_sensor import BinarySensorEntity
from .entity import StudioEntity,add_discovered

DESCRIPTIONS=(
    ('busy','Studio busy','mdi:progress-clock'),
    ('slideshow','Studio slideshow active','mdi:play-box-multiple-outline'),
    ('page_confirmed','Studio page upload confirmed','mdi:check-decagram-outline'),
    ('colour24_eligible','Studio Colour24 temperature eligible','mdi:thermometer-check'),
)

class StudioBinarySensor(StudioEntity,BinarySensorEntity):
    @property
    def is_on(self): return self.snapshot.get(self.key)
    @property
    def available(self):
        return super().available and self.is_on is not None
    @property
    def extra_state_attributes(self):
        if self.key=='colour24_eligible':
            return {'min_temperature_c':self.snapshot.get('colour24_min'),'max_temperature_c':self.snapshot.get('colour24_max'),'advisory':True}
        if self.key=='page_confirmed': return {'scope':'Last managed Studio upload; not a physical screen readback'}
        return None

async def async_setup_entry(hass,entry,async_add_entities):
    add_discovered(hass,entry,async_add_entities,StudioBinarySensor,DESCRIPTIONS)
