"""Admin-only server render actions; compact, JSON-safe response receipts."""
from __future__ import annotations
import asyncio
from pathlib import PurePosixPath
from .const import DOMAIN,MAX_IMAGE
from .pipeline import Settings,PRESETS


def resolve_settings(studio,preset,overrides):
    presets=PRESETS|studio.data['presets']
    if preset not in presets: raise ValueError('Unknown preset')
    return Settings.parse(presets[preset]|overrides)


async def perform_render(studio,data,kind,read_image=None):
    """One exclusive operation, with explicit opt-in display after saving.

    No images in the response or state machine. Commit before opening a page;
    if transmission fails the saved collection remains available for retry.
    """
    if studio.closed or studio.bulk_busy or studio.jobs or studio.request_tasks or studio.processing.locked() or studio.pages.lock.locked():
        raise RuntimeError('Another image/page operation is active')
    dev=data['device_id']; studio.entry(dev)
    task=asyncio.current_task(); studio.operation_tasks.add(task); studio.bulk_busy=True
    try:
        if kind=='image':
            if ('image' in data)==('camera_entity' in data): raise ValueError('Choose exactly one image or camera entity')
            s=resolve_settings(studio,data.get('preset','baseline'),data.get('settings',{}))
            if data.get('camera_entity') and not data['camera_entity'].startswith('camera.'):
                raise ValueError('Camera entity must belong to camera domain')
            label=data.get('title') or (data['camera_entity'] if 'camera_entity' in data else PurePosixPath(data['image']['media_content_id']).name[:120]) or 'Image'
            image=await read_image(data)
            if not isinstance(image,bytes) or not 0<len(image)<=MAX_IMAGE: raise ValueError('Image exceeds 5 MiB or is empty')
            cid=await studio.pages.render_action_image(dev,image,label,s,data.get('slot'))
        else:
            cid=await studio.pages.render_action_document(dev,text=data.get('markdown') if kind=='recipe' else data.get('text'),raw=data.get('recipe'),title=data.get('title'),large=data.get('large',False),slot=data.get('slot'),recipe=kind=='recipe',font_style=data.get('font','classic'),compact=data.get('compact',False))
        result=studio.pages.render_receipt(cid)|{'device_id':dev,'shown':False}
        if data.get('show',False):
            studio.bulk_busy=False
            try: await studio.pages.command(dev,'open',cid)
            except Exception as err: raise RuntimeError(f'Render saved as {cid}; display failed: {str(err)[:240]}') from None
            result['shown']=True
        return result
    finally:
        studio.bulk_busy=False; studio.operation_tasks.discard(task)


def register_actions(hass,media_bytes):
    import probatio as vol
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import HomeAssistantError,Unauthorized
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.selector import MediaSelector,MediaSelectorConfig
    shared={vol.Required('device_id'):cv.string,vol.Optional('slot'):cv.string,vol.Optional('show',default=False):bool}
    image_schema=vol.Schema(shared|{vol.Exclusive('image','image_source'):MediaSelector(MediaSelectorConfig(accept=['image/*'])),vol.Exclusive('camera_entity','image_source'):cv.entity_id,vol.Optional('title'):cv.string,vol.Optional('preset',default='baseline'):cv.string,vol.Optional('settings',default={}):dict})
    recipe_schema=vol.Schema(shared|{vol.Optional('compact',default=False):bool,vol.Exclusive('markdown','recipe_input'):cv.string,vol.Exclusive('recipe','recipe_input'):dict,vol.Optional('large',default=False):bool,vol.Optional('font',default='classic'):vol.In(('classic','atkinson'))})
    text_schema=vol.Schema(shared|{vol.Required('text'):cv.string,vol.Optional('title'):cv.string,vol.Optional('large',default=False):bool,vol.Optional('font',default='classic'):vol.In(('classic','atkinson'))})
    async def get_studio(call):
        if call.context.user_id:
            user=await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin: raise Unauthorized()
        studio=hass.data.get(DOMAIN)
        if studio is None or studio.closed: raise HomeAssistantError('ePaper Studio is not loaded')
        return studio
    async def read_image(data):
        if 'camera_entity' in data:
            from homeassistant.components.camera import async_get_image
            result=await async_get_image(hass,data['camera_entity'],timeout=15)
            return result.content
        return await media_bytes(hass,data['image'])
    def handler(kind):
        async def service(call):
            studio=await get_studio(call)
            try: result=await perform_render(studio,call.data,kind,read_image)
            except Exception as err: raise HomeAssistantError(str(err)[:400]) from None
            return result if call.return_response else None
        return service
    for name,kind,schema in [('render_image','image',image_schema),('render_recipe','recipe',recipe_schema),('render_text','document',text_schema)]:
        hass.services.async_register(DOMAIN,name,handler(kind),schema=schema,supports_response=SupportsResponse.OPTIONAL)
    async def list_collections(call):
        studio=await get_studio(call)
        return studio.pages.list_collections(call.data.get('kind'))
    hass.services.async_register(DOMAIN,'list_collections',list_collections,schema=vol.Schema({vol.Optional('kind'):vol.In(('gallery','recipe','document'))}),supports_response=SupportsResponse.ONLY)
