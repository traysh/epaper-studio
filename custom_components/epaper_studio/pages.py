"""Private persistent page collections, HA-driven navigation and read-only hardware diagnostics."""
from __future__ import annotations
import asyncio
import base64
import copy
import hashlib
import io
import logging
import random
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from .assets import Assets, MAX_DISK
from .pipeline import Settings
from .recipes import parse_recipe, from_json, render, validate_font
from .documents import parse_document, render_document
from .colour24 import bodies, mode_header
from .refresh import STRATEGIES, BENCHMARK_MODES, candidates

_LOGGER=logging.getLogger(__name__)
NATIVE=asdict(Settings(engine='native-png',dither='none'))
LIMIT=500


def native_cache(prepared,cfg):
    """Re-encode cached indexed six-ink image, check raw bytes before accepting."""
    from PIL import Image
    from .quality import NOMINAL
    from opendisplay.encoding import encode_image
    from opendisplay.device.imaging import _capabilities_from_config
    caps=_capabilities_from_config(cfg)
    if int(caps.color_scheme) not in (4,8) or caps.rotation or not isinstance(prepared,tuple) or len(prepared)!=3: return None
    frame,_,processed=prepared
    if processed.mode!='P' or processed.size!=(caps.width,caps.height) or processed.getextrema()[1]>5: return None
    if encode_image(processed,caps.color_scheme)!=frame: return None
    im=processed.copy(); im.putpalette([v for c in NOMINAL for v in c]+[0]*750)
    buf=io.BytesIO(); im.convert('RGB').save(buf,format='PNG'); return buf.getvalue()


def plan_refresh(previous,current,*,same_identity=False,verified_transport=False,temp=None,window=None,partial_count=0):
    """Never infer on-glass identity from a successful upload or a cached file.

    This is planning/diagnostics only in 0.3.0; the pinned transport cannot
    atomically verify the old frame before a write. No HOLD codes are sent.
    """
    if previous is None or len(previous)!=len(current) or not same_identity or not verified_transport:
        return {'mode':'full','changed':None,'reason':'No verified previous frame / transport'}
    changed=sum(a!=b for a,b in zip(previous,current))
    if not changed: return {'mode':'none','changed':0,'reason':'Verified identical frame'}
    if temp is None or window is None or not window[0]<=temp<=window[1] or partial_count>=4 or changed>len(current)//3:
        return {'mode':'full','changed':changed,'reason':'Temperature, refresh budget or changed area requires full'}
    return {'mode':'partial','changed':changed,'reason':'Eligible only on a verified etag-aware transport'}


def fast_mode_eligible(config,temp):
    """Require the actual single-pass six-ink fast mode; no LUT or raw writes."""
    displays=getattr(config,'displays',None) or []
    if not displays: return False
    d=displays[0]
    if getattr(d,'color_scheme',None) not in (4,8): return False
    for body in bodies(config,0xae):
        try: m=mode_header(body)
        except ValueError: continue
        if m.name!='fast' or m.instance_number!=getattr(d,'instance_number',0) or m.passes!=1 or m.color_scheme!=int(d.color_scheme): continue
        if m.temp_policy==0 and m.temp_min_c==m.temp_max_c==0: return True
        if type(temp) in (float,int) and m.temp_min_c<=temp<=m.temp_max_c: return True
    return False


def hardware_info(config,temp):
    modes=[]
    for body in bodies(config,0xae):
        try: m=mode_header(body)
        except ValueError: continue
        if m.name in (*BENCHMARK_MODES,'partialcool','colour24'):
            modes.append({'name':m.name,'index':m.mode_index,'min':m.temp_min_c,'max':m.temp_max_c,
                          'unrestricted':m.temp_policy==0 and m.temp_min_c==m.temp_max_c==0,
                          'within_window':True if m.temp_policy==0 and m.temp_min_c==m.temp_max_c==0 else None if temp is None else m.temp_min_c<=temp<=m.temp_max_c})
    return {'modes':modes,'partial_enabled':False,'partial_reason':'Partial unavailable: pinned transport has no verified on-glass frame identity',
            'refresh_policy':plan_refresh(None,b'',temp=temp),'flash':'Experimental explicit preload into FREE slots only; qualified carrier on 3.5.0; local buttons not provisioned'}


def collect_records(data):
    return [p for c in data['collections'].values() for p in c['pages']]


def event_pressed(old,new):
    return bool(old is not None and new is not None and old.state!=new.state and old.state not in ('unknown','unavailable') and new.state not in ('unknown','unavailable') and new.attributes.get('event_type') in ('press_start','button_down'))


class Pages:
    def __init__(self,studio,store):
        self.studio=studio; self.hass=studio.hass; self.store=store
        self.assets=Assets(self.hass.config.path('.storage','epaper_studio_pages_assets'))
        self.data={'collections':{},'sessions':{},'buttons':{},'refresh_benchmarks':{},'flash_pages':{}}
        self.lock=asyncio.Lock(); self.tasks=set(); self.closed=False; self.timer=None; self.unsubscribe=None
        self.due={}; self.last_press={}; self.errors={}

    async def load(self):
        self.data.update(await self.store.async_load() or {})
        # Never resume unattended writes after restart. Persisted position is a bookmark, not proof of glass state.
        for s in self.data['sessions'].values(): s.update(playing=False,confirmed=False)
        for rows in self.data['refresh_benchmarks'].values():
            for row in rows:
                if row.get('timing',{}).get('transport')!='guarded-zlib-v2': row['approved']=False
        await self.studio.io(self.assets.collect,collect_records(self.data))

    async def commit(self,data):
        # Drop stale host references only; never erase actual slots.
        for dev,collections in list(data.get('flash_pages',{}).items()):
            for cid,rows in list(collections.items()):
                ids={p['id'] for p in data['collections'].get(cid,{}).get('pages',[])}
                collections[cid]=[r for r in rows if r.get('page_id') in ids]
                if not collections[cid]: collections.pop(cid)
            if not collections: data['flash_pages'].pop(dev)
        records=collect_records(data)
        if len(records)>LIMIT or self.assets.size(records)>MAX_DISK: raise ValueError('Page library exceeds 500 pages or 256 MiB')
        async def save():
            await self.store.async_save(data); self.data=data
            try: await self.studio.io(self.assets.collect,records)
            except OSError: _LOGGER.warning('Page asset cleanup deferred')
        task=asyncio.create_task(save()); cancelled=False
        while not task.done():
            try: await asyncio.shield(task)
            except asyncio.CancelledError: cancelled=True
        task.result()
        if cancelled: raise asyncio.CancelledError

    def start(self):
        from homeassistant.core import callback
        @callback
        def listener(event): self.on_event(event)
        self.unsubscribe=self.hass.bus.async_listen('state_changed',listener)
        self.timer=asyncio.create_task(self.loop())

    def spawn(self,coro):
        task=asyncio.create_task(coro); self.tasks.add(task); task.add_done_callback(self.tasks.discard)

    async def close(self):
        self.closed=True
        if self.unsubscribe: self.unsubscribe(); self.unsubscribe=None
        tasks=list(self.tasks)
        if self.timer: tasks.append(self.timer)
        for t in tasks: t.cancel()
        if tasks: await asyncio.gather(*tasks,return_exceptions=True)

    def on_event(self,event):
        if self.closed or self.lock.locked() or self.studio.bulk_busy or self.studio.jobs or self.studio.request_tasks: return
        ent=event.data.get('entity_id')
        if not event_pressed(event.data.get('old_state'),event.data.get('new_state')): return
        for dev,mapping in self.data['buttons'].items():
            for action,entity in mapping.items():
                if ent==entity and dev in self.data['sessions'] and (not self.data['sessions'][dev].get('flash_queued') or self.data['sessions'][dev].get('carrier_navigation')):
                    now=time.monotonic()
                    if now-self.last_press.get(entity,-10)<0.6: return
                    self.last_press[entity]=now; self.spawn(self.safe_command(dev,action)); return

    async def safe_command(self,dev,action):
        try: await self.command(dev,action)
        except Exception as err: self.errors[dev]=str(err)[:300]

    async def loop(self):
        while not self.closed:
            await asyncio.sleep(2)
            if self.lock.locked() or self.studio.bulk_busy or self.studio.jobs or self.studio.request_tasks: continue
            for dev,s in list(self.data['sessions'].items()):
                if s.get('playing') and self.due.get(dev,float('inf'))<=time.monotonic():
                    # No uncontrolled retry loop on failure. Pause on error.
                    try: await self.command(dev,'tick')
                    except Exception as err:
                        self.errors[dev]=str(err)[:300]
                        async with self.lock:
                            new=copy.deepcopy(self.data); new['sessions'][dev]['playing']=False
                            try: await self.commit(new)
                            except Exception: self.data['sessions'][dev]['playing']=False
                    break

    def collection(self,cid):
        if cid not in self.data['collections']: raise ValueError('Unknown collection')
        return self.data['collections'][cid]

    def summary(self,dev):
        cfg=self.studio.entry(dev).runtime_data.device_config if dev else None
        temp=self.studio.temperature_snapshot(dev)['device_temperature'] if dev else None
        if cfg is not None:
            try: cfg,_=self.studio.colour24_config(dev,cfg)
            except (ValueError,TypeError): pass
        return {'collections':[{**{k:v for k,v in c.items() if k not in ('pages','recipe','document')},'count':len(c['pages']),
                  'pages':[{'id':p['id'],'label':p['label'],'section':p.get('section'),'mode':p['settings']['mode']} for p in c['pages']]} for c in self.data['collections'].values()],
                'session':self.data['sessions'].get(dev),'buttons':self.data['buttons'].get(dev,{}),'candidates':self.candidates(dev) if dev else [],
                'hardware':hardware_info(cfg,temp) if cfg else {},'benchmarks':self.data['refresh_benchmarks'].get(dev,[]),'flash_pages':self.data['flash_pages'].get(dev,{}),'error':self.errors.get(dev),'bytes':self.assets.size(collect_records(self.data))}

    def candidates(self,dev):
        from homeassistant.helpers import entity_registry as er
        entry=self.studio.entry(dev); registry=er.async_get(self.hass)
        return sorted(x.entity_id for x in er.async_entries_for_device(registry,dev,include_disabled_entities=False) if x.platform=='opendisplay' and x.config_entry_id==entry.entry_id and x.entity_id.startswith('event.'))

    async def set_buttons(self,dev,mapping):
        if not isinstance(mapping,dict) or set(mapping)-{'previous','center','next'}: raise ValueError('Invalid button mapping')
        allowed=self.candidates(dev); values=[v for v in mapping.values() if v]
        if not all(isinstance(v,str) for v in values): raise ValueError('Invalid event ID')
        if len(set(values))!=len(values) or any(v not in allowed for v in values): raise ValueError('Choose distinct native button events for this device')
        async with self.lock:
            new=copy.deepcopy(self.data); new['buttons'][dev]={k:v for k,v in mapping.items() if v}; await self.commit(new)

    @staticmethod
    def title(name):
        if not isinstance(name,str) or not name.strip() or len(name)>120: raise ValueError('Name must contain 1–120 characters')
        return name.strip()

    async def create_gallery(self,name):
        async with self.lock:
            if len(self.data['collections'])>=100: raise ValueError('Collection limit reached')
            cid=uuid.uuid4().hex; new=copy.deepcopy(self.data); new['collections'][cid]={'id':cid,'kind':'gallery','name':self.title(name),'pages':[]}; await self.commit(new); return cid

    async def add_history(self,cid,hid):
        async with self.lock:
            c=self.collection(cid)
            if c['kind']!='gallery': raise ValueError('Select a gallery')
            if len(collect_records(self.data))>=LIMIT: raise ValueError('Page limit reached')
            async with self.studio.storage_lock:
                h=self.studio.get_history(hid)
                if h.get('status')!='sent' or not h.get('frame_sha256') or h.get('calibration_chart'): raise ValueError('Only confirmed photo uploads with a frame hash can be saved')
                def copy_page():
                    cached=h.get('page_source'); s=asdict(Settings.parse(h['settings']))
                    if cached: s=NATIVE.copy()
                    p={'id':uuid.uuid4().hex,'label':h.get('at','Photo'),'device_id':h['device_id'],'settings':s,'frame_sha256':h['frame_sha256'],
                       'palette_snapshot':None if cached else h.get('palette_snapshot'),'source':self.assets.put(self.studio.assets.read(cached or h['source']))}
                    if cached and (h.get('external_source') or h.get('source')): p['page_original']=self.assets.put(self.studio.assets.read(h.get('external_source') or h['source']))
                    if h.get('preview'): p['preview']=self.assets.put(self.studio.assets.read(h['preview']))
                    if not cached and h.get('external_render') and h.get('external_source'):
                        p['external_source']=self.assets.put(self.studio.assets.read(h['external_source'])); p['external_render']=h['external_render']
                    return p
                p=await self.studio.io(copy_page)
            new=copy.deepcopy(self.data); new['collections'][cid]['pages'].append(p); new['collections'][cid].pop('render_slot',None); await self.commit(new); return p['id']

    async def add_photo(self,cid,dev,data,label):
        from .pipeline import prepare
        async with self.lock:
            c=self.collection(cid)
            if c['kind']!='gallery' or len(collect_records(self.data))>=LIMIT: raise ValueError('Select a gallery with room')
            cfg=self.studio.entry(dev).runtime_data.device_config
            settings=Settings(); result,prepared=await self.studio.process(prepare,data,cfg,settings,None)
            if not result.get('frame_sha256'): raise ValueError('Renderer did not return frame hash')
            try: cached=await self.studio.io(native_cache,prepared,cfg)
            except Exception: cached=None  # Exact cache is optional, replay is hash checked.
            p={'id':uuid.uuid4().hex,'label':self.title(label),'device_id':dev,'settings':NATIVE.copy() if cached else asdict(settings),'frame_sha256':result['frame_sha256'],'source':await self.studio.io(self.assets.put,cached or data),'preview':await self.studio.io(self.assets.put,result['preview'])}
            if cached: p['page_original']=await self.studio.io(self.assets.put,data)
            new=copy.deepcopy(self.data); new['collections'][cid]['pages'].append(p); new['collections'][cid].pop('render_slot',None); await self.commit(new); return p['id']

    async def create_recipe(self,text=None,raw=None,large=False,font_style="classic",compact=False):
        validate_font(font_style)
        if type(large) is not bool: raise ValueError('Invalid layout')
        if (text is None)==(raw is None): raise ValueError('Provide Markdown or structured JSON')
        recipe=parse_recipe(text) if text is not None else from_json(raw)
        async with self.lock:
            if len(self.data['collections'])>=100: raise ValueError('Collection limit reached')
            start=time.monotonic()
            images=await self.studio.process(render,recipe,large,font_style,compact)
            render_seconds=round(time.monotonic()-start,3)
            if len(collect_records(self.data))+len(images)>LIMIT: raise ValueError('Page limit reached')
            pages=[]
            for i,(section,png) in enumerate(images):
                ref=await self.studio.io(self.assets.put,png)
                pages.append({'id':uuid.uuid4().hex,'label':f'{i+1} · {section}','section':section,'settings':NATIVE.copy(),'source':ref,'preview':ref})
            cid=uuid.uuid4().hex; new=copy.deepcopy(self.data); new['collections'][cid]={'id':cid,'name':recipe.title,'kind':'recipe','pages':pages,'recipe':asdict(recipe),'large':large,'compact':compact,'font':font_style,'render_seconds':render_seconds}; await self.commit(new); return cid

    def _render_destination(self,kind,dev,slot):
        # Only action-owned collections can be replaced. A named slot is scoped
        # to a device and content type, never to an arbitrary user album.
        if slot is not None:
            if not isinstance(slot,str) or not 1<=len(slot)<=64 or not slot.strip():
                raise ValueError('Render slot must contain 1–64 characters')
            for cid,c in self.data['collections'].items():
                if (c.get('kind'),c.get('render_device'),c.get('render_slot'))==(kind,dev,slot):
                    return cid
        if len(self.data['collections'])>=100: raise ValueError('Collection limit reached; delete unused collections or reuse a render slot')
        return uuid.uuid4().hex

    def _replace_render(self,cid,record):
        new=copy.deepcopy(self.data)
        new['collections'][cid]=record
        # Replacing a render changes the bookmark, not the physical screen.
        # Do not let the slideshow advance a replaced, unconfirmed page.
        for session in new['sessions'].values():
            for bookmark in (session,session.get('return')):
                if bookmark and bookmark.get('collection')==cid:
                    bookmark.update(index=0,playing=False,confirmed=False)
        return new

    async def render_action_image(self,dev,data,label,settings,slot=None):
        """Prepare and persist a verified frame without initiating a BLE write."""
        from .pipeline import prepare
        async with self.lock:
            if settings.engine in ('colour24-chart','colour24-recipe'):
                raise ValueError('Calibration/recipe-index images require their dedicated validated workflow')
            label=self.title(label)
            cid=self._render_destination('gallery',dev,slot)
            cfg=self.studio.entry(dev).runtime_data.device_config
            _,palette=self.studio.palette_record(settings,dev) if settings.palette or settings.palette24 else (None,None)
            raw_palette=(palette if settings.mode=='colour24' else palette['rgb']) if palette else None
            if settings.mode=='colour24':
                from .colour24 import is_panel35
                if is_panel35(cfg): cfg,_=self.studio.colour24_config(dev,cfg)
            result,prepared=await self.studio.process(prepare,data,cfg,settings,raw_palette)
            if not result.get('frame_sha256'): raise ValueError('Renderer did not return frame hash')
            try: cached=await self.studio.io(native_cache,prepared,cfg)
            except Exception: cached=None
            # Cache only native six-ink frames whose bytes are proven equivalent.
            # Keep original settings and palette snapshot for exact re-render otherwise.
            p={'id':uuid.uuid4().hex,'label':label,'device_id':dev,'settings':NATIVE.copy() if cached else asdict(settings),
               'render_settings':asdict(settings),'frame_sha256':result['frame_sha256'],
               'palette_snapshot':None if cached else palette,'source':await self.studio.io(self.assets.put,cached or data),
               'preview':await self.studio.io(self.assets.put,result['preview'])}
            if cached: p['page_original']=await self.studio.io(self.assets.put,data)
            record={'id':cid,'name':label,'kind':'gallery','pages':[p],'render_device':dev,'render_slot':slot,'rendered_at':datetime.now(timezone.utc).isoformat()}
            await self.commit(self._replace_render(cid,record))
            return cid

    async def render_action_document(self,dev,*,text=None,raw=None,title=None,large=False,slot=None,recipe=False,font_style="classic",compact=False):
        """Server-side text/recipe action, same bounded library as the panel."""
        validate_font(font_style)
        if type(large) is not bool: raise ValueError('Invalid layout')
        d=self.studio.entry(dev).runtime_data.device_config.displays[0]
        if (d.pixel_width,d.pixel_height)!=(800,480) or int(d.color_scheme) not in (4,8):
            raise ValueError('Documents currently require 800×480 Spectra 6')
        if recipe:
            if (text is None)==(raw is None): raise ValueError('Provide Markdown or structured JSON')
            parsed=parse_recipe(text) if text is not None else from_json(raw)
            name=parsed.title; kind='recipe'; fn=render; args=(parsed,large,font_style,compact)
        else:
            name,lines=parse_document(text,title); kind='document'; fn=render_document; args=(name,lines,large,font_style)
        async with self.lock:
            cid=self._render_destination(kind,dev,slot)
            start=time.monotonic()
            images=await self.studio.process(fn,*args)
            render_seconds=round(time.monotonic()-start,3)
            pages=[]
            for i,(section,png) in enumerate(images):
                ref=await self.studio.io(self.assets.put,png)
                pages.append({'id':uuid.uuid4().hex,'label':f'{i+1} · {section}','section':section,'settings':NATIVE.copy(),'source':ref,'preview':ref,'device_id':dev})
            record={'id':cid,'name':name,'kind':kind,'pages':pages,'large':large,'font':font_style,'render_seconds':render_seconds,'render_device':dev,'render_slot':slot,'rendered_at':datetime.now(timezone.utc).isoformat()}
            if recipe: record.update(recipe=asdict(parsed),compact=compact)
            else: record['document']=text
            await self.commit(self._replace_render(cid,record))
            return cid

    def render_receipt(self,cid):
        c=self.collection(cid)
        return {'collection_id':cid,'kind':c['kind'],'title':c['name'],'page_count':len(c['pages']),
                'frame_sha256':c['pages'][0].get('frame_sha256') if len(c['pages'])==1 else None}

    def list_collections(self,kind=None):
        return {'collections':[self.render_receipt(cid) for cid,c in self.data['collections'].items() if kind is None or c['kind']==kind]}

    def invalidate_external(self,dev):
        # Manual Studio uploads stop managed navigation. No proof of glass state;
        # persisted sessions are always marked unconfirmed on startup as well.
        if dev in self.data['sessions']:
            self.data['sessions'][dev].update(confirmed=False,playing=False)
            self.due.pop(dev,None)

    async def preview(self,cid,index):
        async with self.lock:
            c=self.collection(cid)
            if type(index) is not int or not 0<=index<len(c['pages']): raise ValueError('Invalid page')
            p=c['pages'][index]; data=await self.studio.io(self.assets.read,p.get('preview') or p['source']); return base64.b64encode(data).decode('ascii')

    async def thumbnails(self,cid,offset,limit):
        """One bounded, read-only batch from cached previews; never re-render photos."""
        if type(offset) is not int or type(limit) is not int or offset<0 or not 1<=limit<=12:
            raise ValueError('Thumbnail request must contain 1–12 pages')
        async with self.lock:
            c=self.collection(cid)
            if offset>len(c['pages']): raise ValueError('Invalid thumbnail offset')
            selected=c['pages'][offset:offset+limit]
            def read_batch():
                from PIL import Image, ImageOps
                result=[]
                for p in selected:
                    encoded=None
                    if p.get('preview'):
                        try:
                            data=self.assets.read(p['preview'])
                            with Image.open(io.BytesIO(data)) as im:
                                if im.width*im.height>4_000_000: raise ValueError('Preview too large for thumbnail')
                                im.draft('RGB',(180,108)); im.thumbnail((180,108),Image.Resampling.LANCZOS)
                                thumb=ImageOps.contain(im.convert('RGB'),(180,108))
                                out=io.BytesIO();thumb.save(out,format='JPEG',quality=78)
                                encoded=base64.b64encode(out.getvalue()).decode('ascii')
                                if len(encoded)>65536: encoded=None
                        except (OSError,ValueError,Image.DecompressionBombError):
                            # A corrupt/missing thumbnail does not prevent navigation or full preview.
                            encoded=None
                    result.append({'id':p['id'],'image':encoded})
                return result
            return await self.studio.io(read_batch)

    async def delete(self,cid,page=None):
        async with self.lock:
            self.collection(cid)
            if any(s.get('collection')==cid or (s.get('return') or {}).get('collection')==cid for s in self.data['sessions'].values()): raise ValueError('Stop/exit the active collection before deleting')
            new=copy.deepcopy(self.data)
            if page is None: del new['collections'][cid]
            elif self.collection(cid)['kind']!='gallery': raise ValueError('Delete the entire recipe, not individual numbered pages')
            else:
                new['collections'][cid]['pages']=[p for p in new['collections'][cid]['pages'] if p['id']!=page]
                new['collections'][cid].pop('render_slot',None)
            await self.commit(new)

    async def command(self,dev,action,cid=None,index=0,interval=300,shuffle=False,wait_seconds=0,fast=False,strategy=None):
        if self.closed or self.lock.locked() or self.studio.bulk_busy or self.studio.jobs or self.studio.request_tasks: raise RuntimeError('Another image/page operation is active')
        self.studio.entry(dev)
        if type(wait_seconds) is not int or not 0<=wait_seconds<=300: raise ValueError('Thermal wait must be 0–300 seconds')
        if type(fast) is not bool: raise ValueError('Fast refresh must be boolean')
        if strategy is not None and strategy not in STRATEGIES: raise ValueError('Invalid refresh strategy')
        async with self.lock:
            self.studio.bulk_busy=True
            try: return await self._command(dev,action,cid,index,interval,shuffle,wait_seconds,fast,strategy)
            finally: self.studio.bulk_busy=False

    async def _command(self,dev,action,cid,index,interval,shuffle,wait_seconds,fast=False,strategy=None,benchmark_mode=None):
        new=copy.deepcopy(self.data); old=new['sessions'].get(dev); s=old
        if old and old.get('carrier_navigation') and action not in ('open','start','stop','exit'):
            if benchmark_mode is not None: raise ValueError('Open native session for refresh benchmark')
            if action not in ('previous','next','center','resend','sync'):
                raise ValueError('Carrier session supports manual navigation only; open a native session for refresh strategies or timed slideshow')
            return await self._flash_operation(dev,'navigate',old['collection'],action)
        if action=='stop':
            new['sessions'].pop(dev,None); await self.commit(new); self.due.pop(dev,None); return
        if action in ('open','start'):
            c=self.collection(cid)
            if action=='start' and c['kind']!='gallery': raise ValueError('Slideshow is for galleries only')
            if not c['pages'] or type(index) is not int or not 0<=index<len(c['pages']): raise ValueError('Select a valid page')
            if type(interval) is not int or not 60<=interval<=86400 or type(shuffle) is not bool: raise ValueError('Interval must be 60–86400 seconds')
            ret=None
            if c['kind'] in ('recipe','document') and old:
                ret=old.get('return') if self.collection(old['collection'])['kind'] in ('recipe','document') else {**old,'playing':False,'return':None}
            s={'collection':cid,'index':index,'playing':action=='start','interval':interval,'shuffle':shuffle,'return':ret,'confirmed':False,'fast':fast and c['kind'] in ('recipe','document'),'fast_count':0,'strategy':(strategy or ('fast' if fast else 'quality')) if c['kind'] in ('recipe','document') else 'quality'}
        else:
            if old is None: raise ValueError('Open a collection first')
            if old.get('flash_queued'): raise ValueError('Stored-page refresh was queued; wait for the screen, then open a regular session or show another stored page')
            c=self.collection(old['collection']); n=len(c['pages']); s=copy.deepcopy(old)
            if action=='strategy':
                if c['kind'] not in ('recipe','document') or strategy is None: raise ValueError('Select a text refresh strategy')
                s['strategy']=strategy; s['fast']=strategy=='fast'; new['sessions'][dev]=s; await self.commit(new); return s
            if action=='exit':
                if not s.get('return'):
                    new['sessions'].pop(dev,None); await self.commit(new); return
                s=s['return']; c=self.collection(s['collection'])
            elif action in ('play','pause') or (action=='center' and c['kind']=='gallery'):
                if c['kind']!='gallery': raise ValueError('Slideshow is for galleries only')
                s['playing']=not s['playing'] if action=='center' else action=='play'; new['sessions'][dev]=s; await self.commit(new)
                self.due[dev]=time.monotonic()+s['interval']; return s
            elif action in ('previous','next','tick'):
                if action=='tick' and not s['playing']: return s
                if action=='tick' and s['shuffle'] and n>1: s['index']=random.choice([i for i in range(n) if i!=s['index']])
                else:
                    dest=s['index']+(-1 if action=='previous' else 1)
                    s['index']=dest%n if c['kind']=='gallery' else max(0,min(n-1,dest))
                if s['index']==old['index'] and old.get('confirmed'): self.due[dev]=time.monotonic()+s['interval']; return s
            elif action=='center' and c['kind']=='document':
                s['index']=0
            elif action=='center' and c['kind']=='recipe':
                sections=[p.get('section') for p in c['pages']]; target='ingredients' if sections[s['index']]=='steps' else 'steps'
                if target not in sections: return s
                s['index']=sections.index(target)
            elif action=='resend': pass
            else: raise ValueError('Unknown page action')
        # Normal native send (including restoring a gallery bookmark) is not
        # a carrier session; never retain its pending queue or routing flags.
        for field in ('carrier_navigation','carrier_pending','flash_queued','last_carrier_queue_s'):
            s.pop(field,None)
        c=self.collection(s['collection']); p=c['pages'][s['index']]
        if p.get('device_id') and p['device_id']!=dev: raise ValueError('Photo was prepared for another display')
        if c['kind'] in ('recipe','document'):
            d=self.studio.entry(dev).runtime_data.device_config.displays[0]
            if (d.pixel_width,d.pixel_height)!=(800,480) or int(d.color_scheme) not in (4,8): raise ValueError('Recipes currently require 800×480 Spectra 6')
        if p['settings']['mode']=='colour24' and wait_seconds:
            deadline=time.monotonic()+wait_seconds
            cfg=self.studio.entry(dev).runtime_data.device_config
            try: cfg,_=self.studio.colour24_config(dev,cfg)
            except (ValueError,TypeError): pass
            while True:
                temp=self.studio.temperature_snapshot(dev)['device_temperature']
                mode=next((m for m in hardware_info(cfg,temp)['modes'] if m['name']=='colour24'),None)
                if mode is None or mode['within_window'] is None: raise ValueError('No verified temperature window or device sensor; retry manually without waiting')
                if mode['within_window']: break
                if time.monotonic()>=deadline: raise ValueError('Device sensor remains outside Colour24 window; no frames sent')
                await asyncio.sleep(min(5,max(0,deadline-time.monotonic())))
        data=await self.studio.io(self.assets.read,p['source']); external=None
        if p.get('external_source'): external=(await self.studio.io(self.assets.read,p['external_source']),p['external_render'])
        # Failed or interrupted writes never advance the confirmed page. Do not retry automatically.
        try:
            # Native FAST is opt-in for text only. Start from full, and periodically
            # refresh fully; never reuse HOLD codes or claim partial update.
            selected=s.get('strategy','fast' if s.get('fast') else 'quality')
            can_accelerate=bool(c['kind'] in ('recipe','document') and old and old.get('confirmed') and old.get('collection')==s['collection'] and old.get('fast_count',0)<4 and action in ('next','previous','center'))
            use_fast=can_accelerate and selected=='fast'
            kwargs={}
            if benchmark_mode is not None:
                kwargs['benchmark_mode']=benchmark_mode
            elif can_accelerate and selected not in ('quality','fast'):
                kwargs['refresh_strategy']=selected
                if selected=='auto': kwargs['approved_refresh']=self.data['refresh_benchmarks'].get(dev,[])
            result=await self.studio.send(dev,data,Settings.parse(p['settings']),expected_frame=p.get('frame_sha256'),external=external,frozen_palette=p.get('palette_snapshot'),freeze_palette=True,page_managed=True,fast_refresh=use_fast,**kwargs)
            if result.get('status')!='sent': raise RuntimeError('Page not confirmed')
        except BaseException:
            if old:
                # Record uncertainty in memory immediately; persist pause on normal failures.
                self.data['sessions'][dev]['confirmed']=False; self.data['sessions'][dev]['playing']=False
            raise
        s['confirmed']=True
        s['fast_count']=old.get('fast_count',0)+1 if old and result.get('refresh_requested') in ('fast','full_quick','faster_cool','faster_warm') else 0
        s['last_timing']=result.get('timing',{})
        s['last_refresh']=result.get('refresh_requested','full')
        s['last_refresh_fallback']=result.get('refresh_fallback')
        s['last_refresh_actual']=result.get('refresh_actual')
        s['last_refresh_signature']=result.get('refresh_signature')
        s['last_panel_temperature']=result.get('reported_panel_temperature')
        s['last_frame_sha256']=result.get('frame_sha256')
        new['sessions'][dev]=s
        try: await self.commit(new)
        except BaseException:
            if dev in self.data['sessions']: self.data['sessions'][dev].update(playing=False,confirmed=False)
            raise
        self.due[dev]=time.monotonic()+s['interval']; self.errors.pop(dev,None); return s

    async def benchmark(self,dev,cid,mode):
        """One explicit trial: full page 1, same page 2 in requested mode.

        No unattended repeated refreshes. Record refusal/failure; no retry after
        START. User must visually approve the result before Auto may use it.
        """
        if mode not in BENCHMARK_MODES: raise ValueError('Unsupported benchmark mode')
        if self.closed or self.lock.locked() or self.studio.bulk_busy or self.studio.jobs or self.studio.request_tasks: raise RuntimeError('Another image/page operation is active')
        async with self.lock:
            c=self.collection(cid)
            if c['kind'] not in ('recipe','document') or len(c['pages'])<2 or c['pages'][0]['source']==c['pages'][1]['source']:
                raise ValueError('Benchmark requires two distinct text pages')
            cfg=self.studio.entry(dev).runtime_data.device_config
            temp=self.studio.temperature_snapshot(dev)['device_temperature']
            # Cached declarations are hints only. May be incomplete; live send
            # performs authoritative validation. Never use imported LUT config.
            known=candidates(cfg,temp).get(mode)
            if known is not None and not known.eligible: raise ValueError('Device sensor outside benchmark mode temperature window')
            self.studio.bulk_busy=True
            record={'id':uuid.uuid4().hex,'at':datetime.now(timezone.utc).isoformat(),'mode':mode,'collection':cid,
                    'from_page':c['pages'][0]['id'],'to_page':c['pages'][1]['id'],'approved':False,'status':'failed','sensor_temperature':temp}
            try:
                try:
                    await self._command(dev,'open',cid,0,300,False,0,strategy='quality')
                    result=await self._command(dev,'next',cid,0,300,False,0,benchmark_mode=mode)
                    record.update(status='sent',actual=result.get('last_refresh_actual'),signature=result.get('last_refresh_signature'),
                                  panel_temperature=result.get('last_panel_temperature'),timing=result.get('last_timing',{}),frame_sha256=result.get('last_frame_sha256'))
                    record['total_s']=record['timing'].get('total_s')
                except Exception as err:
                    record['error']=str(err)[:300]
                new=copy.deepcopy(self.data); rows=new['refresh_benchmarks'].setdefault(dev,[]); rows.append(record); del rows[:-30]
                await self.commit(new)
                return record
            finally: self.studio.bulk_busy=False

    async def approve_benchmark(self,dev,rid,approved):
        if type(approved) is not bool: raise ValueError('Approval must be boolean')
        if self.lock.locked(): raise RuntimeError('Display busy')
        async with self.lock:
            new=copy.deepcopy(self.data)
            rows=new['refresh_benchmarks'].get(dev,[])
            row=next((x for x in rows if x['id']==rid),None)
            if row is None or row.get('status')!='sent' or row.get('actual')!=row.get('mode') or not row.get('signature') or not row.get('total_s') or row.get('timing',{}).get('transport')!='guarded-zlib-v2':
                raise ValueError('Only a confirmed compressed named-mode trial can be approved; re-run older benchmarks')
            # Latest explicit assessment supersedes earlier approvals of this mode.
            for previous in rows:
                if previous.get('mode')==row['mode']: previous['approved']=False
            row['approved']=approved
            await self.commit(new)
            return row

    async def probe_flash(self,dev):
        return await self.flash_operation(dev,'probe')

    async def flash_operation(self,dev,action,cid=None,index=0):
        """Explicit operation only. No refresh fallback, auto-erase or config writes."""
        if self.closed or self.lock.locked() or self.studio.bulk_busy or self.studio.jobs or self.studio.request_tasks: raise RuntimeError('Display busy')
        if action not in ('probe','preload','display','initialize','slideshow','legacy','attach','erase'): raise ValueError('Unknown flash operation')
        async with self.lock:
            self.studio.bulk_busy=True
            try: return await self._flash_operation(dev,action,cid,index)
            finally: self.studio.bulk_busy=False

    async def _flash_operation(self,dev,action,cid,index):
        import opendisplay as od
        from homeassistant.components.bluetooth import async_ble_device_from_address
        from . import flash
        from .colour24 import firmware_triplet
        from .pipeline import prepare
        from .refresh import validate_prepared
        from .transport_guard import verified_stream
        if getattr(od,'__version__',None)!='8.3.1': raise ValueError('Flash adapter requires py-opendisplay 8.3.1')
        e=self.studio.entry(dev); runtime=e.runtime_data
        if not hasattr(runtime,'upload_task'): raise RuntimeError('Unsupported native runtime')
        prev=runtime.upload_task
        if prev is not None and not prev.done(): raise RuntimeError('Native upload active')
        c=self.collection(cid) if action in ('preload','display','slideshow','attach','navigate','erase') else None
        if c and (c['kind'] not in ('recipe','document','gallery') or not 1<=len(c['pages'])<=32):
            raise ValueError('Flash experiment supports 1–32 exact native pages only')
        if action=='erase':
            if not isinstance(index,dict) or set(index)!={'index','confirmation'} or type(index['index']) is not int or not 0<=index['index']<len(c['pages']): raise ValueError('Invalid erase page')
            if self.data['sessions'].get(dev,{}).get('flash_queued'): raise ValueError('Resolve the pending stored refresh before erasing')
        if action=='display' and (type(index) is not int or not 0<=index<len(c['pages'])): raise ValueError('Invalid page')
        async def read():
            ble=async_ble_device_from_address(self.hass,e.unique_id,connectable=True)
            if ble is None: raise RuntimeError('Display not reachable')
            raw=e.data.get('encryption_key'); key=bytes.fromhex(raw) if raw is not None else None
            async with od.connect(address=e.unique_id,ble_device=ble,encryption_key=key,rotate_legacy_key=False) as device:
                fw=await device.legacy.read_firmware_version()
                from . import migration
                triplet=firmware_triplet(fw)
                if triplet not in ((3,4,0),(3,5,0)): raise RuntimeError('Unqualified firmware; no store commands sent')
                ident=await device.legacy.read_ident(); cfg=device.config.cached
                diagnostic=migration.preflight(fw,ident,device,od.__version__,key is not None)
                modern=triplet==(3,5,0)
                from . import qualified
                if modern:
                    if ident.fw_target!=5: raise ValueError('Qualified store restricted to nRF52840')
                    if action!='probe': qualified.require_device(fw,ident,cfg,diagnostic)
                else:
                    flash.check_target(fw,ident,cfg)
                    if action in ('initialize','slideshow','legacy','attach','navigate','erase'): raise ValueError('Qualified operation requires firmware 3.5.0')
                    if c and c['kind']=='gallery': raise ValueError('Legacy storage supports native text pages only')
                legacy=device.legacy
                async with legacy._transaction():
                    if modern:
                        if action=='probe':
                            result=await migration.inspect_qualified(legacy,ident)
                            carrier=next((x for x in result['stores'] if x['id']==2 and x['state']=='available' and 'slot_list' in x['advertised_flags']),None)
                            if carrier:
                                live,ref,rows=await qualified.inventory(legacy)
                                result['carrier_slots']=rows
                                result['carrier_free_slots']=sum(r['state']=='free' for r in rows)
                                if 'slideshow' in result['qualified_capabilities']:
                                    result['slideshow']=await qualified.read_glass(legacy,ref)
                                result['stored_page']=qualified.match_glass(result,self.data['collections'],self.data['flash_pages'].get(dev,{}))
                            if 'slideshow' in result['qualified_capabilities']:
                                result['action_runner']=await qualified.inspect_actions(legacy)
                            result['carrier_write_candidate']=bool(diagnostic['owner_session_open'] and diagnostic['ha_key_present'] and diagnostic['security_state']=='claimed' and ident.proto_minor==11)
                            result['note']='Read-only discovery. Carrier mutations require separate explicit actions; no automatic initialization.'
                            return {**result,'migration':diagnostic}
                        # Stop managed slideshow before explicitly changing device storage/navigation.
                        if action in ('initialize','slideshow','legacy','display'):
                            self.invalidate_external(dev)
                            new=copy.deepcopy(self.data)
                            if dev in new['sessions'] and action in ('display','slideshow'):
                                new['sessions'][dev]['flash_queued']=True
                                new['sessions'][dev].pop('carrier_navigation',None)
                                new['sessions'][dev].pop('carrier_pending',None)
                            await self.commit(new)
                        if action=='initialize': return await qualified.initialize(legacy,index)
                        if action=='legacy':
                            result=await qualified.restore_legacy(legacy)
                            new=copy.deepcopy(self.data)
                            if new['sessions'].get(dev,{}).get('carrier_navigation'): new['sessions'].pop(dev)
                            elif dev in new['sessions']: new['sessions'][dev].pop('flash_queued',None)
                            await self.commit(new)
                            return result
                        caps=await qualified.discover(legacy)
                        if action in ('attach','navigate','erase') and not caps&8: raise ValueError('Slideshow not advertised')
                        info,ref,live_rows=await qualified.inventory(legacy)
                        if action=='preload': await qualified.require_preload_idle(legacy)
                    else:
                        info=await flash.inspect_store(legacy)
                        if action=='probe': return {'status':'read',**info,'migration':diagnostic}
                        if not info['mounted']: raise ValueError('Flash not mounted')
                    if not legacy._uploader.supports_compression and action=='preload': raise ValueError('Compressed upload unavailable; no slots armed')
                    async def prepare_page(p):
                        if p.get('device_id') and p['device_id']!=dev: raise ValueError('Cached page belongs to a different display')
                        settings=Settings.parse(p['settings'])
                        if settings.engine!='native-png' or settings.mode!='full' or p.get('external_source') or p.get('palette_snapshot'):
                            raise ValueError('Only exact cached six-colour native pages can be preloaded')
                        data=await self.studio.io(self.assets.read,p['source'])
                        result,prepared=await self.studio.process(prepare,data,cfg,settings,None)
                        frame=validate_prepared(prepared,result)
                        if p.get('frame_sha256') and result['frame_sha256']!=p['frame_sha256']: raise ValueError('Saved page hash changed')
                        return frame,await self.studio.process(verified_stream,frame,prepared[1])
                    saved=[x for x in self.data['flash_pages'].get(dev,{}).get(cid,[]) if (x.get('store_id')==2 if modern else x.get('store_id') is None)]
                    if action in ('attach','navigate'):
                        if not modern: raise ValueError('Carrier navigation requires firmware 3.5.0')
                        # Page IDs are immutable; saved SHA is the verified preload identity.
                        # Re-encode every page on attach, and current/target on navigation.
                        targets=[]
                        for p in c['pages']:
                            matches=[x for x in saved if x.get('page_id')==p['id'] and (not p.get('frame_sha256') or p['frame_sha256']==x.get('sha256'))]
                            if len(matches)!=1: raise ValueError('Preload complete collection first')
                            targets.append(matches[0])
                        current=await qualified.navigation_position(legacy,info,ref,live_rows,targets)
                        old=self.data['sessions'].get(dev)
                        if action=='navigate':
                            if not old or not old.get('carrier_navigation') or old['collection']!=cid:
                                raise ValueError('Attach stored navigation first')
                            if old.get('carrier_pending') is not None and current!=old['carrier_pending']:
                                raise ValueError('Last queued page not confirmed; wait, then sync. If uncertain, explicitly reattach after screen stabilizes')
                            if index not in ('previous','next','center','resend','sync'): raise ValueError('Invalid carrier navigation action')
                        else:
                            for p,t in zip(c['pages'],targets):
                                frame,_=await prepare_page(p)
                                if hashlib.sha256(frame).hexdigest()!=t['sha256']: raise ValueError('Preloaded page hash changed')
                        # Reuse the native collection semantics: gallery wraps, text clamps,
                        # center toggles recipe sections or returns to first document page.
                        dest=current
                        if action=='navigate':
                            if index in ('previous','next'):
                                delta=-1 if index=='previous' else 1
                                dest=(current+delta)%len(targets) if c['kind']=='gallery' else max(0,min(len(targets)-1,current+delta))
                            elif index=='center':
                                if c['kind']=='recipe':
                                    sections=[p.get('section') for p in c['pages']]
                                    section='ingredients' if sections[current]=='steps' else 'steps'
                                    if section in sections: dest=sections.index(section)
                                elif c['kind']=='document': dest=0
                                else: raise ValueError('Stored gallery is manual; use Next/Previous')
                            for i in {current,dest}:
                                frame,_=await prepare_page(c['pages'][i])
                                if hashlib.sha256(frame).hexdigest()!=targets[i]['sha256']: raise ValueError('Preloaded page hash changed')
                        ret=old.get('return') if old else None
                        if action=='attach' and old and old['collection']!=cid and c['kind'] in ('recipe','document') and self.collection(old['collection'])['kind']=='gallery':
                            # Returning restores the prior gallery via its normal native path.
                            ret={k:v for k,v in old.items() if k not in ('carrier_navigation','carrier_pending','flash_queued')}
                            ret.update(playing=False,confirmed=False);ret['return']=None
                        session={'collection':cid,'index':current,'confirmed':True,'playing':False,'interval':300,'shuffle':False,'return':ret,'fast':False,'fast_count':0,'strategy':'quality','carrier_navigation':True}
                        if old and old.get('carrier_navigation') and old['collection']==cid and 'last_carrier_queue_s' in old:
                            session['last_carrier_queue_s']=old['last_carrier_queue_s']
                        new=copy.deepcopy(self.data);new['sessions'][dev]=session
                        if action=='navigate' and dest!=current:
                            # Persist intent before sending, including lost-ACK cases. No automatic replay.
                            session.pop('last_carrier_queue_s',None)
                            session.update(confirmed=False,carrier_pending=dest,flash_queued=True)
                            await self.commit(new)
                            t0=time.monotonic()
                            await qualified.display(legacy,targets[dest])
                            saved_state=copy.deepcopy(self.data)
                            saved_state['sessions'][dev]['last_carrier_queue_s']=round(time.monotonic()-t0,3)
                            await self.commit(saved_state)
                            session=saved_state['sessions'][dev]
                        else: await self.commit(new)
                        self.due.pop(dev,None);self.errors.pop(dev,None)
                        return session
                    if action=='erase':
                        p=c['pages'][index['index']];frame,_=await prepare_page(p)
                        candidates=[x for x in saved if x.get('page_id')==p['id'] and x.get('sha256')==hashlib.sha256(frame).hexdigest()]
                        if len(candidates)!=1: raise ValueError('Only a known preloaded ordinary page can be erased')
                        target=candidates[0]
                        # No automatic deletion or overwrite; keep local content. Drop all
                        # references to this exact slot only after verified physical erase.
                        result=await qualified.erase(legacy,target,index['confirmation'])
                        new=copy.deepcopy(self.data)
                        for rows in new['flash_pages'].get(dev,{}).values():
                            rows[:]=[x for x in rows if not (x.get('store_id')==2 and x['slot']==target['slot'])]
                        await self.commit(new)
                        return result
                    if action=='slideshow':
                        targets=[]
                        for p in c['pages']:
                            frame,_=await prepare_page(p)
                            target=next((x for x in saved if x.get('page_id')==p['id'] and x.get('sha256')==hashlib.sha256(frame).hexdigest()),None)
                            if target is None: raise ValueError('Preload every page first')
                            targets.append(target)
                        return await qualified.configure_slideshow(legacy,targets)
                    if action=='display':
                        p=c['pages'][index];frame,_=await prepare_page(p)
                        target=next((x for x in saved if x.get('page_id')==p['id'] and x.get('sha256')==hashlib.sha256(frame).hexdigest()),None)
                        if target is None: raise ValueError('Preload this page first')
                        # Queue-only response: stop slideshow, invalidate any previous on-glass claim.
                        self.invalidate_external(dev)
                        new=copy.deepcopy(self.data)
                        if dev in new['sessions']: new['sessions'][dev]['flash_queued']=True
                        await self.commit(new)
                        return await (qualified.display(legacy,target) if modern else flash.display_slot(legacy,target))
                    # Preflight entire collection before arming any slot. At most 32 x 192000 bytes.
                    prepared=[await prepare_page(p) for p in c['pages']]
                    planned=qualified.plan(info,live_rows,[f for f,_ in prepared],saved) if modern else flash.plan(info,[f for f,_ in prepared],saved)
                    if modern:
                        for target in planned: await qualified.verify_target(legacy,target,valid=target['reuse'])
                    # Persist each verified slot; an interrupted operation can resume without erasing others.
                    for p,(frame,stream),target in zip(c['pages'],prepared,planned):
                        if not target['reuse']: await (qualified.preload_one(legacy,frame,stream,target) if modern else flash.preload_one(legacy,frame,stream,target))
                        elif modern: await qualified.verify_target(legacy,target,valid=True)
                        else:
                            live=await flash.inspect_store(legacy)
                            if not any(x['slot']==target['slot'] and x['state']=='valid' and x['crc32']==target['crc32'] for x in live['slots']):
                                raise RuntimeError('Previously stored slot changed; no retry')
                        new=copy.deepcopy(self.data); rows=new['flash_pages'].setdefault(dev,{}).setdefault(cid,[])
                        rows[:]=[x for x in rows if x.get('store_id')!=target.get('store_id') or (x.get('page_id')!=p['id'] and x.get('slot')!=target['slot'])]
                        rows.append({**target,'page_id':p['id']}); await self.commit(new)
                    return {'status':'stored','pages':len(planned),'slots':planned,'note':'Slots verified by device CRC; not displayed'}
        task=asyncio.create_task(read()); runtime.upload_task=task; self.tasks.add(task)
        try: return await task
        finally:
            if runtime.upload_task is task: runtime.upload_task=None
            self.tasks.discard(task)
