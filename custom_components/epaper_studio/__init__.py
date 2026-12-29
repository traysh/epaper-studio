"""Local photo laboratory complementing native OpenDisplay."""
from __future__ import annotations
from pathlib import Path
import logging
import probatio as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.media_source import async_get_media_image, async_resolve_media
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import MediaSelector, MediaSelectorConfig
from .const import DOMAIN, PANEL_PATH, VERSION, MAX_IMAGE
from .pipeline import Settings, PRESETS, decode64, swatches
from .studio import Studio

_LOGGER=logging.getLogger(__name__)
CONFIG_SCHEMA=cv.config_entry_only_config_schema(DOMAIN)

@websocket_api.websocket_command({"type":DOMAIN+"/rpc",vol.Required("op"):str,vol.Optional("args",default={}):dict})
@websocket_api.require_admin
@websocket_api.async_response
async def rpc(hass,connection,msg):
    studio=hass.data.get(DOMAIN)
    if not isinstance(studio,Studio):
        connection.send_error(msg["id"],"not_loaded","Add ePaper Studio in Settings first"); return
    a=msg["args"]; op=msg["op"]
    try:
        result=None
        if op=="state": result=studio.public_state()
        elif op=="preview": result=await studio.preview(a.get("device_id"),decode64(a["image"]),Settings.parse(a.get("settings")))
        elif op=="send_start": result=studio.start_send(a["request_id"],a["device_id"],decode64(a["image"]),Settings.parse(a.get("settings")),a.get("temperature"))
        elif op=="send_status": result=studio.send_status(a["request_id"])
        elif op=="sent_preview": result=studio.sent_preview(a["request_id"])
        elif op=="send": result=await studio.send(a["device_id"],decode64(a["image"]),Settings.parse(a.get("settings")),a.get("temperature"))
        elif op=="set_colour24_profile": await studio.set_colour24_profile(a["device_id"],a.get("readback"))
        elif op=="set_temperature_source": await studio.set_temperature_source(a["device_id"],a.get("entity_id"))
        elif op=="save_preset": await studio.save_preset(a["name"],a["settings"])
        elif op=="save_palette": await studio.save_palette(a["device_id"],a["name"],a["rgb"],a.get("temperature"))
        elif op=="history": result=studio.get_history(a["id"])
        elif op=="feedback": await studio.feedback(a["id"],a["notes"],a.get("photo"))
        elif op=="delete": await studio.delete(a["kind"],a["id"])
        elif op=="swatches":
            e=studio.entry(a["device_id"]); d=e.runtime_data.device_config.displays[0]
            if getattr(d,"color_scheme",None) not in (4,8): raise ValueError("Calibration chart is for Spectra 6")
            data=await hass.async_add_executor_job(swatches,d.pixel_width,d.pixel_height)
            result=await studio.send(a["device_id"],data,Settings(dither="none",measured=False,fit="stretch"),a.get("temperature"))
        else: raise ValueError("Unknown operation")
        connection.send_result(msg["id"],result)
    except (ValueError,RuntimeError,KeyError,TypeError) as err:
        _LOGGER.warning("Studio operation %s failed (%s): %s",op,type(err).__name__,str(err)[:400] if op in ("preview", "state") else "See panel error")
        connection.send_error(msg["id"],"studio_error",str(err)[:400])
    except Exception as err:
        _LOGGER.warning("Studio operation %s failed: %s",op,type(err).__name__)
        connection.send_error(msg["id"],"studio_error",type(err).__name__)

async def async_setup(hass,config):
    websocket_api.async_register_command(hass,rpc)
    path=Path(__file__).parent / "frontend" / "panel.js"
    await hass.http.async_register_static_paths([StaticPathConfig(PANEL_PATH,str(path),False)])
    return True

SERVICE_SCHEMA=vol.Schema({vol.Required("device_id"):cv.string,vol.Required("image"):MediaSelector(MediaSelectorConfig(accept=["image/*"])),vol.Optional("preset",default="baseline"):cv.string,vol.Optional("settings",default={}):dict,vol.Optional("temperature"):vol.Coerce(float),vol.Optional("temperature_entity"):cv.entity_id})

def _read_limited(path):
    with open(path,"rb") as f: return f.read(MAX_IMAGE+1)

async def _media_bytes(hass,image):
    media_id=image["media_content_id"]
    if not media_id.startswith("media-source://"): raise ValueError("Use a Home Assistant media-source image")
    media=await async_get_media_image(hass,media_id)
    if media is not None: data=media.content
    else:
        resolved=await async_resolve_media(hass,media_id,None)
        if resolved.path is None: raise ValueError("Only local media is supported by this release")
        data=await hass.async_add_executor_job(_read_limited,str(resolved.path))
    if not data or len(data)>MAX_IMAGE: raise ValueError("Image exceeds 5 MiB or is empty")
    return data

async def async_setup_entry(hass,entry):
    studio=Studio(hass); await studio.load(); hass.data[DOMAIN]=studio
    async def upload(call):
        if call.context.user_id:
            user=await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin: raise Unauthorized()
        try:
            presets=PRESETS|studio.data["presets"]
            if call.data["preset"] not in presets: raise ValueError("Unknown preset")
            settings=Settings.parse(presets[call.data["preset"]]|call.data["settings"])
            data=await _media_bytes(hass,call.data["image"])
            await studio.send(call.data["device_id"],data,settings,call.data.get("temperature"),call.data.get("temperature_entity"))
        except Exception as err:
            raise HomeAssistantError(str(err)[:400]) from None
    try:
        await panel_custom.async_register_panel(hass,webcomponent_name="epaper-studio-panel",frontend_url_path=DOMAIN,sidebar_title="ePaper Studio",sidebar_icon="mdi:image-multiple",module_url=PANEL_PATH+"?v="+VERSION,require_admin=True)
        hass.services.async_register(DOMAIN,"upload_image",upload,schema=SERVICE_SCHEMA)
    except Exception:
        hass.data.pop(DOMAIN,None); raise
    return True

async def async_unload_entry(hass,entry):
    studio=hass.data.get(DOMAIN)
    if studio: await studio.close()
    hass.services.async_remove(DOMAIN,"upload_image")
    frontend.async_remove_panel(hass,DOMAIN)
    hass.data.pop(DOMAIN,None)
    return True
