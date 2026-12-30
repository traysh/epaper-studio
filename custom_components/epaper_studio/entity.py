"""One shared coordinator for all Studio entities; cached HA state only."""
from datetime import timedelta
import logging
from homeassistant.core import callback
from homeassistant.helpers.device_registry import async_get as device_registry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator,CoordinatorEntity
from .const import DOMAIN
from .status import device_snapshot


class StudioCoordinator(DataUpdateCoordinator):
    def __init__(self,hass,entry,studio):
        super().__init__(hass,logging.getLogger(__name__),name=DOMAIN,config_entry=entry,update_interval=timedelta(seconds=5),always_update=False)
        self.studio=studio

    async def _async_update_data(self):
        return {dev['id']:device_snapshot(self.studio,dev) for dev in self.studio.devices()}


class StudioEntity(CoordinatorEntity):
    _attr_has_entity_name=True
    def __init__(self,coordinator,device,key,name,icon):
        super().__init__(coordinator)
        self.device=device.id; self.key=key
        self._attr_unique_id=f'{device.id}_{key}'
        self._attr_translation_key=key
        self._attr_icon=icon
        # Reuse the native device registry identity, not a second fake device.
        self._attr_device_info={'identifiers':set(device.identifiers),'connections':set(device.connections)}

    @property
    def available(self):
        return super().available and self.device in (self.coordinator.data or {})

    @property
    def snapshot(self): return (self.coordinator.data or {}).get(self.device,{})


def add_discovered(hass,entry,async_add_entities,entity_type,descriptions):
    coordinator=hass.data[DOMAIN].status_coordinator
    seen=set()
    @callback
    def discover():
        registry=device_registry(hass); entities=[]
        for dev in (coordinator.data or {}):
            if dev in seen: continue
            device=registry.async_get(dev)
            if device is None or not (device.identifiers or device.connections): continue
            entities.extend(entity_type(coordinator,device,*desc) for desc in descriptions)
            seen.add(dev)
        if entities: async_add_entities(entities)
    discover()
    # Keep discovering if HA loads an OpenDisplay after Studio. Listener removed
    # when the entry unloads. No polling of actual BLE devices.
    entry.async_on_unload(coordinator.async_add_listener(discover))
