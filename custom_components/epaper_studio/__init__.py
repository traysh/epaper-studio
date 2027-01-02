"""Local photo laboratory complementing native OpenDisplay."""
from __future__ import annotations
from pathlib import Path
import asyncio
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
from .external import parse_external
from .pages import Pages
from .render_actions import register_actions
from .entity import StudioCoordinator
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store

PLATFORMS=(Platform.SENSOR,Platform.BINARY_SENSOR)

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
    if op=="send_start" and isinstance(a.get("request_id"),str) and a["request_id"] in studio.requests:
        connection.send_result(msg["id"],studio.send_status(a["request_id"])); return
    bulk=op in ("preview","compare","send_start","send","history","reuse","sent_preview","feedback","swatches","recipe_profile","comparison_metrics","correct_calibration","mixture_preview","mixture_measurements","pages_add_photo","pages_add_history","pages_create_recipe","pages_preview","pages_thumbnails","pages_delete","pages_create_gallery","pages_buttons")
    if studio.closed or (bulk and (studio.bulk_busy or (op != "sent_preview" and (studio.jobs or studio.request_tasks)))):
        connection.send_error(msg["id"],"studio_busy","Another image operation is active; retry after it finishes"); return
    if bulk: studio.bulk_busy=True
    task=asyncio.current_task()
    studio.operation_tasks.add(task)
    try:
        result=None
        if op=="state": result=studio.public_state()
        elif op=="pages_state": result=studio.pages.summary(a.get("device_id"))
        elif op=="pages_create_gallery": result=await studio.pages.create_gallery(a["name"])
        elif op=="pages_add_history": result=await studio.pages.add_history(a["collection"],a["history_id"])
        elif op=="pages_add_photo": result=await studio.pages.add_photo(a["collection"],a["device_id"],decode64(a["image"]),a["label"])
        elif op=="pages_create_recipe": result=await studio.pages.create_recipe(a.get("text"),a.get("recipe"),a.get("large",False),a.get("font","classic"),a.get("compact",False))
        elif op=="pages_preview": result=await studio.pages.preview(a["collection"],a["index"])
        elif op=="pages_thumbnails": result=await studio.pages.thumbnails(a["collection"],a.get("offset",0),a.get("limit",12))
        elif op=="pages_delete": await studio.pages.delete(a["collection"],a.get("page"))
        elif op=="pages_buttons": await studio.pages.set_buttons(a["device_id"],a["mapping"])
        elif op=="pages_command": result=await studio.pages.command(a["device_id"],a["action"],a.get("collection"),a.get("index",0),a.get("interval",300),a.get("shuffle",False),a.get("wait_seconds",0),a.get("fast",False),a.get("strategy"))
        elif op=="refresh_benchmark": result=await studio.pages.benchmark(a["device_id"],a["collection"],a["mode"])
        elif op=="refresh_approve": result=await studio.pages.approve_benchmark(a["device_id"],a["id"],a["approved"])
        elif op=="pages_probe": result=await studio.pages.probe_flash(a["device_id"])
        elif op=="pages_flash_initialize": result=await studio.pages.flash_operation(a["device_id"],"initialize",index=a.get("confirmation"))
        elif op=="pages_flash_slideshow": result=await studio.pages.flash_operation(a["device_id"],"slideshow",a["collection"])
        elif op=="pages_flash_legacy": result=await studio.pages.flash_operation(a["device_id"],"legacy")
        elif op=="pages_flash_preload": result=await studio.pages.flash_operation(a["device_id"],"preload",a["collection"])
        elif op=="pages_flash_erase": result=await studio.pages.flash_operation(a["device_id"],"erase",a["collection"],{"index":a["index"],"confirmation":a["confirmation"]})
        elif op=="pages_flash_attach": result=await studio.pages.flash_operation(a["device_id"],"attach",a["collection"])
        elif op=="pages_flash_display": result=await studio.pages.flash_operation(a["device_id"],"display",a["collection"],a["index"])
        elif op=="preview": result=await studio.preview(a.get("device_id"),decode64(a["image"]),Settings.parse(a.get("settings")),a.get("temperature"))
        elif op=="recipe_profile": result=await studio.recipe_profile(a["device_id"],a.get("palette24",""),a.get("temperature"))
        elif op=="mixture_preview": result=await studio.mixture_preview(a["device_id"],a.get("palette24",""),a["pairs"],a.get("temperature"))
        elif op=="mixture_measurements": result=await studio.mixture_measurements(a["device_id"],a.get("palette24",""),a["recipe_token"],a["pairs"],a["measured"],a.get("temperature"))
        elif op=="comparison_metrics":
            if not isinstance(a.get("previews"),list) or not 1<=len(a["previews"])<=4: raise ValueError("Compare up to four previews")
            result=await studio.comparison_metrics(decode64(a["reference"]),[decode64(x) for x in a["previews"]])
        elif op=="compare": result=await studio.compare(a.get("device_id"),decode64(a["image"]),Settings.parse(a.get("settings")),a.get("temperature"))
        elif op=="send_start":
            settings=Settings.parse(a.get("settings"))
            external=parse_external(a.get("external"),settings,a.get("expected_frame"))
            result=studio.start_send(a["request_id"],a["device_id"],decode64(a["image"]),settings,a.get("temperature"),a.get("expected_frame"),external=external)
        elif op=="send_status": result=studio.send_status(a["request_id"])
        elif op=="sent_preview": result=await studio.sent_preview(a["request_id"])
        elif op=="send": result=await studio.send(a["device_id"],decode64(a["image"]),Settings.parse(a.get("settings")),a.get("temperature"),expected_frame=a.get("expected_frame"))
        elif op=="set_colour24_profile": await studio.set_colour24_profile(a["device_id"],a.get("readback"))
        elif op=="set_temperature_source": await studio.set_temperature_source(a["device_id"],a.get("entity_id"))
        elif op=="save_preset": await studio.save_preset(a["name"],a["settings"])
        elif op=="correct_calibration":
            from .quality import correct_calibration
            result=await studio.process(correct_calibration,a["rgb"],a["correction"])
        elif op=="save_palette": await studio.save_palette(a["device_id"],a["name"],a["rgb"],a.get("temperature"),a.get("mode","full"),a.get("chart_id"),a.get("correction"))
        elif op=="history": result=await studio.history_detail(a["id"])
        elif op=="reuse": result=await studio.reuse(a["id"])
        elif op=="feedback": await studio.feedback(a["id"],a["notes"],a.get("photo"))
        elif op=="delete": await studio.delete(a["kind"],a["id"])
        elif op=="swatches":
            e=studio.entry(a["device_id"]); d=e.runtime_data.device_config.displays[0]
            mode=a.get("mode","full")
            if mode not in ("full","colour24"): raise ValueError("Unknown calibration mode")
            if mode=="full" and getattr(d,"color_scheme",None) not in (4,8): raise ValueError("Calibration chart is for Spectra 6")
            data=await studio.io(swatches,d.pixel_width,d.pixel_height)
            settings=Settings(mode="colour24",dither="none",engine="colour24-chart") if mode=="colour24" else Settings(dither="none",measured=False,fit="stretch")
            result=await studio.send(a["device_id"],data,settings,a.get("temperature"),chart=True)
        else: raise ValueError("Unknown operation")
        connection.send_result(msg["id"],result)
    except (ValueError,RuntimeError,KeyError,TypeError) as err:
        _LOGGER.warning("Studio operation %s failed (%s): %s",op,type(err).__name__,str(err)[:400] if op in ("preview", "state") else "See panel error")
        connection.send_error(msg["id"],"studio_error",str(err)[:400])
    except Exception as err:
        _LOGGER.warning("Studio operation %s failed: %s",op,type(err).__name__)
        connection.send_error(msg["id"],"studio_error",type(err).__name__)
    finally:
        if bulk: studio.bulk_busy=False
        studio.operation_tasks.discard(task)

async def async_setup(hass,config):
    websocket_api.async_register_command(hass,rpc)
    path=Path(__file__).parent / "frontend" / "panel.js"
    await hass.http.async_register_static_paths([
        StaticPathConfig(PANEL_PATH,str(path),False),
        StaticPathConfig("/epaper_studio/epd-engine-v0.2.1.mjs",str(path.parent/"epd-engine-v0.2.1.mjs"),False),
        StaticPathConfig("/epaper_studio/epdoptimize-1.4.2",str(path.parent/"epdoptimize-1.4.2"),True),
    ])
    register_actions(hass,_media_bytes)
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
    studio=Studio(hass); await studio.load()
    studio.pages=Pages(studio,Store(hass,1,DOMAIN+"_pages",private=True)); await studio.pages.load()
    hass.data[DOMAIN]=studio
    studio.status_coordinator=StudioCoordinator(hass,entry,studio)
    async def upload(call):
        if call.context.user_id:
            user=await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin: raise Unauthorized()
        if studio.bulk_busy or studio.jobs or studio.request_tasks or studio.processing.locked():
            raise HomeAssistantError("Another image operation is active")
        studio.bulk_busy=True
        task=asyncio.current_task(); studio.operation_tasks.add(task)
        try:
            presets=PRESETS|studio.data["presets"]
            if call.data["preset"] not in presets: raise ValueError("Unknown preset")
            settings=Settings.parse(presets[call.data["preset"]]|call.data["settings"])
            data=await _media_bytes(hass,call.data["image"])
            await studio.send(call.data["device_id"],data,settings,call.data.get("temperature"),call.data.get("temperature_entity"))
        except Exception as err:
            raise HomeAssistantError(str(err)[:400]) from None
        finally:
            studio.bulk_busy=False
            studio.operation_tasks.discard(task)
    async def authorize(call):
        if call.context.user_id:
            user=await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin: raise Unauthorized()
    async def page_control(call):
        await authorize(call)
        d=call.data
        try: await studio.pages.command(d["device_id"],d["action"],d.get("collection"),d.get("index",0),d.get("interval",300),d.get("shuffle",False),d.get("wait_seconds",0),d.get("fast",False),d.get("strategy"))
        except Exception as err: raise HomeAssistantError(str(err)[:400]) from None
    async def show_recipe(call):
        await authorize(call)
        d=call.data
        if studio.bulk_busy or studio.jobs or studio.request_tasks: raise HomeAssistantError("Another image operation is active")
        try:
            studio.entry(d["device_id"])
            studio.bulk_busy=True
            try: cid=await studio.pages.create_recipe(d.get("markdown"),d.get("recipe"),d.get("large",False),d.get("font","classic"),d.get("compact",False))
            finally: studio.bulk_busy=False
            await studio.pages.command(d["device_id"],"open",cid)
        except Exception as err: raise HomeAssistantError(str(err)[:400]) from None
    try:
        await panel_custom.async_register_panel(hass,webcomponent_name="epaper-studio-panel",frontend_url_path=DOMAIN,sidebar_title="ePaper Studio",sidebar_icon="mdi:image-multiple",module_url=PANEL_PATH+"?v="+VERSION,require_admin=True)
        hass.services.async_register(DOMAIN,"upload_image",upload,schema=SERVICE_SCHEMA)
        hass.services.async_register(DOMAIN,"page_control",page_control,schema=vol.Schema({vol.Required("device_id"):cv.string,vol.Required("action"):vol.In(("open","start","previous","next","center","play","pause","exit","stop","resend","strategy","sync")),vol.Optional("collection"):cv.string,vol.Optional("index",default=0):int,vol.Optional("interval",default=300):int,vol.Optional("shuffle",default=False):bool,vol.Optional("wait_seconds",default=0):int,vol.Optional("fast",default=False):bool,vol.Optional("strategy"):vol.In(("quality","fast","quick","experimental","partial","auto"))}))
        hass.services.async_register(DOMAIN,"show_recipe",show_recipe,schema=vol.Schema({vol.Required("device_id"):cv.string,vol.Exclusive("markdown","recipe_input"):cv.string,vol.Exclusive("recipe","recipe_input"):dict,vol.Optional("large",default=False):bool,vol.Optional("compact",default=False):bool,vol.Optional("font",default="classic"):vol.In(("classic","atkinson"))}))
        await studio.status_coordinator.async_config_entry_first_refresh()
        await hass.config_entries.async_forward_entry_setups(entry,PLATFORMS)
        studio.pages.start()
    except Exception:
        await studio.pages.close()
        await studio.close()
        for service in ("upload_image","page_control","show_recipe"): hass.services.async_remove(DOMAIN,service)
        frontend.async_remove_panel(hass,DOMAIN)
        hass.data.pop(DOMAIN,None); raise
    return True

async def async_unload_entry(hass,entry):
    if not await hass.config_entries.async_unload_platforms(entry,PLATFORMS): return False
    studio=hass.data.get(DOMAIN)
    if studio:
        await studio.pages.close()
        await studio.close()
    for service in ("upload_image","page_control","show_recipe"): hass.services.async_remove(DOMAIN,service)
    frontend.async_remove_panel(hass,DOMAIN)
    hass.data.pop(DOMAIN,None)
    return True
