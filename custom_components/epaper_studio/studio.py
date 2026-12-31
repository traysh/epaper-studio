"""HA adapter, bounded private history, and coordinated BLE writes."""
from __future__ import annotations
import asyncio
from dataclasses import asdict, replace
from datetime import datetime, timezone
from importlib.metadata import version
import uuid
import logging
import math
import inspect
import time
from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from .const import DOMAIN, VERSION, HISTORY_LIMIT
from .assets import Assets, MAX_DISK, FIELDS, JSON_FIELDS
from .pipeline import Settings, PRESETS, prepare, load_image, validate_palette, validate_palette24, decode64, offline_spectra_config
from .external import prepare_external_original
from .colour24 import diagnostic_snapshot, is_panel35, resolve as resolve_colour24, validate_readback, imported_config


_LOGGER = logging.getLogger(__name__)

class Studio:
    def __init__(self,hass):
        self.hass=hass
        self.store=Store(hass,1,DOMAIN,private=True)
        self.assets=Assets(hass.config.path(".storage", DOMAIN+"_assets"))
        self.bulk_busy=False
        self.operation_tasks=set()
        self.executor_tasks=set()
        self.data={"presets":{},"palettes":{},"history":[],"temperature_sources":{},"colour24_profiles":{}}
        self.storage_lock=asyncio.Lock()
        self.processing=asyncio.Semaphore(1)
        self.jobs={}
        self.tasks=set()
        self.requests={}
        self.request_tasks=set()
        self.closed=False
        self.mode_cache={}

    async def load(self):
        loaded=await self.store.async_load()
        self.data.update(loaded or {})
        # Migrate legacy inline Base64 before GC. Do not truncate migration.
        if self.assets.needs_migration(self.data["history"]):
            await self.io(self.assets.backup_legacy,self.hass.config.path(".storage", DOMAIN))
            history=[]
            for h in self.data["history"]:
                history.append(await self.io(self.assets.compact,h))
            await self.commit_history(history, trim=False)
        elif loaded is not None:
            await self.io(self.assets.collect,self.data["history"])

    async def io(self,fn,*args):
        """Keep ownership of an executor job until it actually finishes."""
        task=asyncio.ensure_future(self.hass.async_add_executor_job(fn,*args))
        self.executor_tasks.add(task)
        cancelled=False
        try:
            while not task.done():
                try: await asyncio.shield(task)
                except asyncio.CancelledError: cancelled=True
            if cancelled:
                if not task.cancelled(): task.exception()
                raise asyncio.CancelledError
            return task.result()
        finally: self.executor_tasks.discard(task)

    async def commit_history(self,history,trim=True):
        if trim:
            history=history[:HISTORY_LIMIT]
            while len(history)>1 and self.assets.size(history)>MAX_DISK: history.pop()
        if self.assets.size(history)>MAX_DISK:
            raise ValueError("History exceeds disk budget; existing history was not changed")
        # Never collect the old references before the metadata is saved.
        snapshot={**self.data,"history":history}
        # Commit+publish+GC is itself cancellation-safe: a cancelled caller cannot
        # leave in-memory state older than the committed metadata.
        async def commit():
            await self.store.async_save(snapshot)
            self.data=snapshot
            try: await self.io(self.assets.collect,history)
            except OSError: _LOGGER.warning("Asset cleanup deferred until next save")
        task=asyncio.create_task(commit())
        cancelled=False
        while not task.done():
            try: await asyncio.shield(task)
            except asyncio.CancelledError: cancelled=True
        task.result()
        if cancelled: raise asyncio.CancelledError

    async def process(self,fn,*args):
        if self.processing.locked(): raise RuntimeError("Image processor busy; try again after the current operation")
        async with self.processing:
            return await self.io(fn,*args)

    def native_entries(self):
        return self.hass.config_entries.async_entries("opendisplay")

    @staticmethod
    def loaded_config(e):
        if e.state != ConfigEntryState.LOADED:
            return None
        cfg = getattr(getattr(e, "runtime_data", None), "device_config", None)
        return cfg if cfg is not None and getattr(cfg, "displays", None) else None

    def entries(self):
        return {e.entry_id:e for e in self.native_entries() if self.loaded_config(e) is not None}

    def entry(self,device_id):
        if not isinstance(device_id, str) or not device_id:
            raise ValueError("Select a real loaded native OpenDisplay device; simulation cannot send or calibrate")
        device=dr.async_get(self.hass).async_get(device_id)
        if device is None: raise ValueError("Unknown Home Assistant device")
        matches=[e for k,e in self.entries().items() if k in device.config_entries]
        if len(matches)!=1: raise ValueError("Select a loaded native OpenDisplay device")
        return matches[0]

    def cached_modes(self,entry_id,cfg):
        """Avoid re-decoding identical malformed 0xae packets on every UI poll.

        Cache only the drive-mode packet bodies, never security/config data. A
        changed packet or config object invalidates the diagnostic snapshot.
        Discovery is advisory; the upload protocol validates the selected mode.
        """
        packets=getattr(cfg,"length_prefixed_packets",None)
        if packets is None:
            return list(getattr(cfg,"display_modes",None) or ()),0
        bodies=tuple(bytes(p.body) for p in packets if p.packet_type==0xae)
        previous=self.mode_cache.get(entry_id)
        if previous is not None and previous[0] is cfg and previous[1]==bodies:
            return previous[2],previous[3]
        modes=list(getattr(cfg,"display_modes",None) or ())
        # v8.3.1 treats the compressed-sequence flag (high bit of LE seq_len
        # at offsets 35–36) as part of the length. Diagnostic only: do not
        # invent a drive mode or transmit unvalidated frames.
        compressed=sum(len(b)>=37 and bool(b[36]&0x80) for b in bodies)
        self.mode_cache[entry_id]=(cfg,bodies,modes,compressed)
        return modes,compressed

    def discovery(self):
        """Never let optional device metadata hide presets or offline previews."""
        result=[]; diagnostics=[]
        try:
            native=self.native_entries()
            registry=list(dr.async_get(self.hass).devices.values())
        except Exception as err:
            _LOGGER.exception("OpenDisplay discovery failed")
            return [], [{"state":"error", "reason":f"Discovery failed: {type(err).__name__}"}]
        self.mode_cache={k:v for k,v in self.mode_cache.items() if any(e.entry_id==k for e in native)}
        for e in native:
            info={"name":e.title, "state":str(e.state), "reason":""}
            diagnostics.append(info)
            try:
                cfg=self.loaded_config(e)
                if cfg is None:
                    info["reason"]="Native entry not loaded or missing cached display configuration"
                    continue
                matches=[d for d in registry if e.entry_id in d.config_entries]
                if not matches:
                    info["reason"]="Native entry has no device registry record"
                    continue
                disp=cfg.displays[0]; modes=["full"]
                decoded,compressed=self.cached_modes(e.entry_id,cfg)
                if any(str(getattr(m,"name","")).lower()=="colour24" for m in decoded):
                    modes.append("colour24")
                task=getattr(e.runtime_data,"upload_task",None)
                for d in matches:
                    result.append({"id":d.id,"name":d.name_by_user or d.name or e.title,"width":disp.pixel_width,"height":disp.pixel_height,"modes":modes,"busy":bool(task and not task.done())})
                info["reason"]="Available"
                if compressed and version("py-opendisplay")=="8.3.1":
                    info["reason"]+=f"; {compressed} compressed drive-mode packet(s), unsupported by parser 8.3.1. Studio can attempt Colour24 from raw mode/calibration data."
            except Exception as err:
                _LOGGER.exception("OpenDisplay entry discovery failed")
                info["reason"]=f"Could not read device metadata: {type(err).__name__}"
        return result,diagnostics

    def devices(self):
        return self.discovery()[0]

    def palette_record(self,s,device_id,snapshot=None):
        name=s.palette24 if s.mode=="colour24" else s.palette
        if not name: return None,None
        if name=="@auto":
            from .quality import nearest_palette
            snap=snapshot or self.temperature_snapshot(device_id)
            if snap["device_temperature"] is not None:
                kind="device"; t=snap["device_temperature"]; entity=snap["device_temperature_entity"]
            else:
                kind="ambient"; t=snap["ambient_temperature"]; entity=snap["ambient_temperature_entity"]
            name,p=nearest_palette(self.data["palettes"],device_id,s.mode,t,kind,entity)
        else: p=self.data["palettes"].get(name)
        if not p or p["device_id"]!=device_id or p.get("mode","full")!=s.mode:
            raise ValueError("Palette not found for this device and mode")
        cfg=self.entry(device_id).runtime_data.device_config
        if s.mode=="full" and getattr(cfg.displays[0],"color_scheme",None) not in (4,8):
            raise ValueError("Custom palettes currently support Spectra 6 only")
        return name,p

    def palette(self,s,device_id):
        _,p=self.palette_record(s,device_id)
        return (p if s.mode=="colour24" else p["rgb"]) if p else None

    @staticmethod
    def history_summary(h):
        summary={k:v for k,v in h.items() if k not in FIELDS and k!="external_render"}
        if h.get("external_render"):
            meta=h["external_render"]
            summary["external_render"]={"version":meta.get("version"),"settings":{"preset":meta.get("settings",{}).get("preset")}}
        return summary

    def public_state(self):
        devices, diagnostics = self.discovery()
        temperatures={d["id"]:self.temperature_snapshot(d["id"]) for d in devices}
        return {"devices":devices,"temperatures":temperatures,"discovery":diagnostics,"presets":PRESETS|self.data["presets"],"palettes":self.data["palettes"],"history":[self.history_summary(h) for h in self.data["history"]],"library":version("py-opendisplay"),"version":VERSION,"jobs":self.jobs,"history_bytes":self.assets.size(self.data["history"]),"temperature_sources":dict(self.data["temperature_sources"]),"colour24_profiles":{k:{j:v for j,v in p.items() if j!="display_packets"} for k,p in self.data["colour24_profiles"].items()}}

    @staticmethod
    def validate_temperature(value):
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=50:
            raise ValueError("Invalid room temperature (expected 0–50 °C)")
        return float(value)

    def temperature_entity_state(self,entity_id):
        if not isinstance(entity_id,str) or not entity_id.startswith("sensor."):
            raise ValueError("Select a temperature sensor entity")
        state=self.hass.states.get(entity_id)
        if state is None:
            raise ValueError(f"Temperature sensor {entity_id} not found")
        if state.attributes.get("device_class")!="temperature" or state.attributes.get("unit_of_measurement") not in ("°C","°F","K"):
            raise ValueError(f"Entity {entity_id} is not a temperature sensor with a supported unit")
        return state

    def device_temperature_entity(self,device_id):
        """Use native device/entry relation, not entity naming or UI locale."""
        from homeassistant.helpers import entity_registry as er
        try: entry=self.entry(device_id)
        except (ValueError,AttributeError): return None
        registry=er.async_get(self.hass)
        candidates=[]
        for item in er.async_entries_for_device(registry,device_id,include_disabled_entities=True):
            if item.platform!="opendisplay" or item.config_entry_id!=entry.entry_id: continue
            if not item.entity_id.startswith("sensor."): continue
            state=self.hass.states.get(item.entity_id)
            if (getattr(item,"original_device_class",None)=="temperature" or
                getattr(item,"device_class",None)=="temperature" or
                (state is not None and state.attributes.get("device_class")=="temperature")):
                candidates.append(item.entity_id)
        return candidates[0] if len(candidates)==1 else None

    def read_temperature(self,source):
        if source is None: return None,None
        try:
            state=self.temperature_entity_state(source)
            value=float(state.state)
            unit=state.attributes["unit_of_measurement"]
            if unit=="°F": value=(value-32)*5/9
            elif unit=="K": value-=273.15
            return self.validate_temperature(value),source
        except (ValueError,TypeError):
            return None,source

    def temperature_snapshot(self,device_id,manual=None,entity_id=None):
        source=self.device_temperature_entity(device_id)
        device_value,_=self.read_temperature(source)
        ambient_source=entity_id if entity_id is not None else self.data["temperature_sources"].get(device_id)
        ambient,ambient_source=self.read_temperature(ambient_source)
        if ambient_source==source and source is not None:
            ambient,ambient_source=None,None
        if manual is not None:
            if entity_id is not None: raise ValueError("Specify temperature or temperature_entity, not both")
            ambient,ambient_source=self.validate_temperature(manual),None
        return {"device_temperature":device_value,"device_temperature_entity":source,
                "ambient_temperature":ambient,"ambient_temperature_entity":ambient_source}

    def resolve_temperature(self,device_id,manual=None,entity_id=None):
        """Prefer the device sensor; manual/external values remain explicit fallbacks."""
        snapshot=self.temperature_snapshot(device_id,manual,entity_id)
        if manual is not None or entity_id is not None:
            return snapshot["ambient_temperature"],snapshot["ambient_temperature_entity"]
        if snapshot["device_temperature"] is not None:
            return snapshot["device_temperature"],snapshot["device_temperature_entity"]
        return snapshot["ambient_temperature"],snapshot["ambient_temperature_entity"]

    async def set_temperature_source(self,device_id,entity_id):
        self.entry(device_id)
        if entity_id is not None:
            self.temperature_entity_state(entity_id)
        async with self.storage_lock:
            if entity_id is None: self.data["temperature_sources"].pop(device_id,None)
            else: self.data["temperature_sources"][device_id]=entity_id
            await self.store.async_save(self.data)

    async def save_preset(self,name,raw):
        if not isinstance(name,str) or not name.strip() or len(name)>80 or name in PRESETS: raise ValueError("Invalid or reserved preset name")
        s=Settings.parse(raw)
        if s.engine=="colour24-recipe": raise ValueError("Recipe tokens are bound to a specific prepared image; save the experiment instead")
        async with self.storage_lock:
            if len(self.data["presets"])>=50 and name not in self.data["presets"]: raise ValueError("Preset limit reached")
            self.data["presets"][name]=asdict(s); await self.store.async_save(self.data)

    async def save_palette(self,device_id,name,rgb,temperature=None,mode="full",chart_id=None,correction=None):
        self.entry(device_id)
        if mode not in ("full","colour24"): raise ValueError("Unknown calibration mode")
        rgb=validate_palette24(rgb) if mode=="colour24" else validate_palette(rgb)
        if not isinstance(name,str) or not name.strip() or len(name)>80 or name=="@auto": raise ValueError("Invalid palette name")
        corrected=None
        if correction is not None:
            from .quality import correct_calibration
            corrected=await self.process(correct_calibration,rgb,correction)
            rgb=validate_palette24(corrected['rgb']) if mode=='colour24' else validate_palette(corrected['rgb'])
        signature=None
        if chart_id is not None:
            chart=self.get_history(chart_id)
            if chart["device_id"]!=device_id or chart["status"]!="sent" or chart["settings"]["mode"]!=mode or not chart.get("calibration_chart"):
                raise ValueError("Choose a successfully sent calibration chart from this display and mode")
            temperature=chart.get("device_temperature")
            source=chart.get("device_temperature_entity")
            if temperature is None: temperature,source=chart.get("temperature"),chart.get("temperature_entity")
            kind="device" if source and source==chart.get("device_temperature_entity") else "ambient"
            signature=chart.get("colour24_calibration_signature")
        else:
            temperature,source=self.resolve_temperature(device_id,temperature)
            kind="device" if source and source==self.device_temperature_entity(device_id) else "ambient"
        if mode=="colour24" and not signature: raise ValueError("Send and sample a Colour24 calibration chart first")
        if temperature is None: raise ValueError("Enter or select a calibration temperature; chart needs a known temperature at send time")
        async with self.storage_lock:
            if len(self.data["palettes"])>=50 and name not in self.data["palettes"]: raise ValueError("Palette limit reached")
            if name in self.data["palettes"]: raise ValueError("Palette name already exists; choose a new versioned name")
            self.data["palettes"][name]={"device_id":device_id,"rgb":rgb,"temperature":temperature,"temperature_entity":source,"temperature_kind":kind,"mode":mode,"signature":signature,"chart_id":chart_id,**({"correction":corrected} if corrected is not None else {})}; await self.store.async_save(self.data)

    async def set_colour24_profile(self,device_id,readback):
        e=self.entry(device_id)
        profile=None if readback is None else validate_readback(readback,e.runtime_data.device_config)
        async with self.storage_lock:
            if profile is None: self.data["colour24_profiles"].pop(device_id,None)
            else: self.data["colour24_profiles"][device_id]=profile
            await self.store.async_save(self.data)

    def colour24_config(self,device_id,cfg,firmware=None):
        """For panel 35 only: prefer usable current data, then explicit readback."""
        if not is_panel35(cfg): return cfg,"native"
        try:
            resolve_colour24(cfg)
            return cfg,"native"
        except (ValueError,TypeError):
            profile=self.data["colour24_profiles"].get(device_id)
            if profile is None:
                raise ValueError("Incomplete Colour24 configuration. Import this display's diagnostic JSON in the panel; no frames sent.") from None
            return imported_config(profile,cfg,firmware),"imported-readback"

    async def recipe_profile(self,device_id,palette24="",temperature=None):
        from .recipe24 import profile
        cfg=self.entry(device_id).runtime_data.device_config
        cfg,_=self.colour24_config(device_id,cfg)
        s=Settings(mode="colour24",palette24=palette24)
        _,p=self.palette_record(s,device_id,self.temperature_snapshot(device_id,temperature))
        return await self.process(profile,cfg,p)

    async def mixture_preview(self,device_id,palette24,pairs,temperature=None):
        from .recipe24 import mixture_chart
        from .pipeline import decode64
        p=await self.recipe_profile(device_id,palette24,temperature)
        data=await self.process(mixture_chart,pairs)
        settings=Settings(mode="colour24",dither="none",engine="colour24-recipe",palette24=palette24,recipe_token=p["token"])
        result=await self.preview(device_id,decode64(data),settings,temperature)
        return {"image":data,"settings":asdict(settings),"profile":p,"preview":result["preview"],"frame_sha256":result["frame_sha256"],"pairs":pairs}

    async def mixture_measurements(self,device_id,palette24,token,pairs,measured,temperature=None):
        from .recipe24 import mixture_measurements
        p=await self.recipe_profile(device_id,palette24,temperature)
        if token!=p["token"]: raise ValueError("Calibration changed; do not evaluate against a different appearance palette")
        return await self.process(mixture_measurements,p["palette"],pairs,measured)

    async def comparison_metrics(self,reference,previews):
        from .recipe24 import compare_previews
        return await self.process(compare_previews,reference,previews)

    async def preview(self,device_id,data,s,temperature=None,score=False):
        if device_id is None or device_id == "":
            if s.mode != "full" or s.palette:
                raise ValueError("Offline Spectra 6 simulation supports six native colours and the panel default palette only; select a real display for other modes")
            cfg=offline_spectra_config(); p=None; profile="offline_spectra6_800x480"
        else:
            e=self.entry(device_id); cfg=e.runtime_data.device_config; profile="native_cached"
            if s.palette=="@auto" or s.palette24=="@auto":
                _,selected=self.palette_record(s,device_id,self.temperature_snapshot(device_id,temperature))
                p=selected if s.mode=="colour24" else selected["rgb"]
            else: p=self.palette(s,device_id)
            if s.mode=="colour24" and is_panel35(cfg):
                cfg,origin=self.colour24_config(device_id,cfg)
                if origin=="imported-readback": profile=origin
        if self.closed or self.jobs or self.request_tasks: raise RuntimeError("Display busy; wait for its current upload")
        result,_=await self.process(prepare,data,cfg,s,p,*((True,) if score else ()))
        return {**result,"profile":profile}

    async def compare(self,device_id,data,s,temperature=None):
        if s.engine in ("native-png","colour24-chart","colour24-recipe"): raise ValueError("Prepared images do not need dithering comparisons")
        results=[]
        for name in ("floyd-steinberg","burkes","stucki","jarvis-judice-ninke"):
            result=await self.preview(device_id,data,replace(s,dither=name),temperature,score=True)
            results.append({"name":name,"preview":result["preview"],"frame_sha256":result.get("frame_sha256"),"metrics":result.get("metrics")})
        return results

    async def record(self,rec):
        async with self.storage_lock:
            compact=await self.io(self.assets.compact,rec)
            await self.commit_history([compact]+self.data["history"])

    def get_history(self,id):
        for h in self.data["history"]:
            if h["id"]==id: return h
        raise ValueError("Experiment no longer in history")

    async def history_detail(self,id,fields=("original","preview","result_photo")+JSON_FIELDS):
        async with self.storage_lock:
            return await self.io(self.assets.hydrate,self.get_history(id),fields,True)

    async def reuse(self,id):
        """Restore exact calibration snapshot, never re-resolve an old @auto selection."""
        async with self.storage_lock:
            rec=self.get_history(id)
            settings=dict(rec["settings"])
            saved=rec.get("palette_snapshot")
            if saved is None and rec.get("palette_rgb") is not None:
                saved={"device_id":rec["device_id"],"mode":"full","rgb":validate_palette(rec["palette_rgb"]),"temperature":rec.get("temperature"),"temperature_entity":rec.get("temperature_entity"),"temperature_kind":"ambient"}
            if saved is not None:
                import hashlib,json
                name=next((k for k,p in self.data["palettes"].items() if p==saved),None)
                if name is None:
                    name="Replay "+hashlib.sha256(json.dumps(saved,sort_keys=True).encode()).hexdigest()[:20]
                    if len(self.data["palettes"])>=50: raise ValueError("Palette limit reached; remove an unused palette to restore this snapshot")
                    if name in self.data["palettes"] and self.data["palettes"][name]!=saved: raise ValueError("Replay palette name collision")
                    snapshot={**self.data,"palettes":{**self.data["palettes"],name:saved}}
                    await self.store.async_save(snapshot); self.data=snapshot
                settings["palette24" if saved.get("mode")=="colour24" else "palette"]=name
            elif settings.get("palette") or settings.get("palette24"):
                raise ValueError("This experiment has no frozen palette; cannot faithfully replay it")
            detail=await self.io(self.assets.hydrate,rec,("source","original","preview","external_source"))
            return {"source":detail.get("source"),"original":detail.get("original"),"original_mime":detail.get("original_mime","image/png"),"preview":detail.get("preview"),"settings":settings,"device_id":rec["device_id"],**({"external":{"source":detail["external_source"],"metadata":rec["external_render"]}} if detail.get("external_source") and rec.get("external_render") else {})}

    async def feedback(self,id,notes,photo=None):
        if not isinstance(notes,str) or len(notes)>2000: raise ValueError("Notes too long")
        if photo is not None:
            data=decode64(photo); await self.process(load_image,data)
        async with self.storage_lock:
            h={**self.get_history(id),"notes":notes}
            if photo is not None: h["result_photo"]=await self.io(self.assets.put,data)
            # Keep updated record newest so budget eviction cannot remove it.
            await self.commit_history([h]+[r for r in self.data["history"] if r["id"]!=id])

    async def delete(self,kind,id):
        async with self.storage_lock:
            if kind=="history":
                await self.commit_history([h for h in self.data[kind] if h["id"]!=id]); return
            elif kind in ("presets","palettes"): self.data[kind].pop(id,None)
            else: raise ValueError("Invalid collection")
            await self.store.async_save(self.data)

    def send_status(self,request_id):
        """Small, repeatable receipt; never initiate or repeat a physical write."""
        self.validate_request_id(request_id)
        receipt=self.requests.get(request_id)
        if receipt is None:
            return {"request_id":request_id,"status":"unknown"}
        progress=self.jobs.get(receipt["device_id"],{}) if receipt["status"]=="running" else {}
        return {**receipt,"progress":dict(progress)}

    @staticmethod
    def validate_request_id(request_id):
        if not isinstance(request_id,str) or len(request_id)!=32 or any(c not in "0123456789abcdef" for c in request_id):
            raise ValueError("Invalid upload request ID")

    def start_send(self,request_id,device_id,data,s,temperature=None,expected_frame=None,external=None):
        self.validate_request_id(request_id)
        if request_id in self.requests:
            return self.send_status(request_id)
        if self.closed: raise RuntimeError("Studio is unloading")
        self.entry(device_id)
        if self.jobs or self.processing.locked() or any(r["status"]=="running" for r in self.requests.values()):
            raise RuntimeError("Display busy; wait for its current upload")
        if len(self.requests)>=32:
            old=next((k for k,r in self.requests.items() if r["status"]!="running"),None)
            if old is None: raise RuntimeError("Too many active uploads")
            del self.requests[old]
        receipt={"request_id":request_id,"device_id":device_id,"status":"running"}
        self.requests[request_id]=receipt
        # A browser RPC is only an acknowledgement. Its lifetime does not own BLE.
        task=asyncio.create_task(self._finish_request(receipt,data,s,temperature,expected_frame,external))
        self.request_tasks.add(task)
        task.add_done_callback(self.request_tasks.discard)
        return self.send_status(request_id)

    async def _finish_request(self,receipt,data,s,temperature,expected_frame=None,external=None):
        try:
            result=await self.send(receipt["device_id"],data,s,temperature,expected_frame=expected_frame,external=external)
            receipt.update(status="sent",history_id=result.get("id"))
            if result.get("warning"): receipt["warning"]=result["warning"]
        except asyncio.CancelledError:
            receipt.update(status="interrupted",error="Upload interrupted; physical state unknown")
            raise
        except Exception as err:
            receipt.update(status="failed",error=str(err)[:400] if isinstance(err,(ValueError,RuntimeError)) else type(err).__name__)

    async def sent_preview(self,request_id):
        receipt=self.send_status(request_id)
        if receipt["status"]!="sent" or not receipt.get("history_id"):
            raise ValueError("No saved preview for this upload")
        detail=await self.history_detail(receipt["history_id"],("preview",))
        return {"preview":detail.get("preview")}

    async def send(self,device_id,data,s,temperature=None,temperature_entity=None,expected_frame=None,chart=False,external=None,frozen_palette=None,freeze_palette=False,page_managed=False,fast_refresh=False,refresh_strategy=None,benchmark_mode=None,approved_refresh=()):
        if self.closed: raise RuntimeError("Studio is unloading")
        if type(fast_refresh) is not bool or (fast_refresh and (not page_managed or s.engine!="native-png" or s.mode!="full")): raise ValueError("Fast refresh is only for managed native text pages")
        from .refresh import STRATEGIES,BENCHMARK_MODES
        if refresh_strategy is not None and refresh_strategy not in STRATEGIES: raise ValueError("Invalid refresh strategy")
        if benchmark_mode is not None and benchmark_mode not in BENCHMARK_MODES: raise ValueError("Invalid benchmark mode")
        if (refresh_strategy is not None or benchmark_mode is not None) and (not page_managed or s.engine!="native-png" or s.mode!="full"):
            raise ValueError("Named refresh is only for managed native text pages")
        if s.engine=="colour24-recipe" and expected_frame is None: raise ValueError("Render and validate the Colour24 recipe before sending")
        if expected_frame is not None and (not isinstance(expected_frame,str) or len(expected_frame)!=64 or any(c not in "0123456789abcdef" for c in expected_frame)):
            raise ValueError("Invalid preview frame hash")
        e=self.entry(device_id); runtime=e.runtime_data
        if not hasattr(runtime,"upload_task"): raise RuntimeError("Unsupported native OpenDisplay runtime; refusing concurrent BLE access")
        prev=runtime.upload_task
        if self.jobs or self.processing.locked() or (prev is not None and not prev.done()): raise RuntimeError("Display busy; wait for its current upload")
        snapshot=self.temperature_snapshot(device_id,temperature,temperature_entity)
        if temperature is not None or temperature_entity is not None:
            temperature,source=snapshot["ambient_temperature"],snapshot["ambient_temperature_entity"]
        elif snapshot["device_temperature"] is not None:
            temperature,source=snapshot["device_temperature"],snapshot["device_temperature_entity"]
        else:
            temperature,source=snapshot["ambient_temperature"],snapshot["ambient_temperature_entity"]
        # Select a temperature-dependent palette once, using the same snapshot
        # that is recorded with the transmission. Freeze the actual calibration.
        if freeze_palette:
            palette_name,palette_rec=None,frozen_palette
            if (s.palette or s.palette24) and not palette_rec: raise ValueError("Saved page lacks its calibration snapshot")
            if palette_rec and (palette_rec.get("device_id")!=device_id or palette_rec.get("mode","full")!=s.mode): raise ValueError("Saved calibration is incompatible with display")
            p=(palette_rec if s.mode=="colour24" else validate_palette(palette_rec["rgb"])) if palette_rec else None
        else:
            palette_name,palette_rec=self.palette_record(s,device_id,snapshot) if s.palette or s.palette24 else (None,None)
            p=(palette_rec if s.mode=="colour24" else palette_rec["rgb"]) if palette_rec else self.palette(s,device_id)
        # No await between checking and reserving. Native uploads can cancel our child task.
        task=asyncio.create_task(self._send(e,device_id,data,s,p,temperature,source,snapshot,palette_name,palette_rec,expected_frame,chart,external,fast_refresh,refresh_strategy,benchmark_mode,approved_refresh))
        self.tasks.add(task)
        runtime.upload_task=task; self.jobs[device_id]={"state":"preparing","done":0,"total":0}
        if not page_managed and getattr(self,"pages",None) is not None:
            self.pages.invalidate_external(device_id)
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling(): raise
            raise RuntimeError("Upload interrupted by a native upload or integration unload") from None
        finally:
            if runtime.upload_task is task: runtime.upload_task=None
            self.jobs.pop(device_id,None)
            self.tasks.discard(task)

    async def _send(self,e,device_id,data,s,p,temperature,temperature_entity=None,snapshot=None,palette_name=None,palette_rec=None,expected_frame=None,chart=False,external=None,fast_refresh=False,refresh_strategy=None,benchmark_mode=None,approved_refresh=()):
        import opendisplay as od
        from .pipeline import checked_kwargs, LegacyDriveFrames
        rec={"id":uuid.uuid4().hex,"device_id":device_id,"at":datetime.now(timezone.utc).isoformat(),"settings":asdict(s),"temperature":temperature,"temperature_entity":temperature_entity,"library":version("py-opendisplay"),"studio_version":VERSION,"status":"failed","source":data,"palette_rgb":p.get("rgb") if isinstance(p,dict) else p,"palette_snapshot":palette_rec,"resolved_palette":palette_name,"calibration_chart":bool(chart)}
        rec.update(snapshot or {})
        started=time.monotonic(); timing={}; rec["timing"]=timing; rec["refresh_requested"]="full"
        try:
            external_original=None
            if external is not None:
                external_original,source_hash,external_preview=await self.process(prepare_external_original,external,data)
                rec.update(external_source=external[0],external_render=external[1],external_source_sha256=source_hash,original=external_original,original_mime="image/jpeg")
            address=e.unique_id
            if not address: raise RuntimeError("Native device has no BLE address")
            ble=async_ble_device_from_address(self.hass,address,connectable=True)
            if ble is None: raise RuntimeError("Display not reachable via Home Assistant Bluetooth")
            raw=e.data.get("encryption_key")
            if raw is not None and (not isinstance(raw,str) or len(raw)!=32): raise RuntimeError("Invalid native encryption key; reauthenticate OpenDisplay")
            key=bytes.fromhex(raw) if raw is not None else None
            connect_started=time.monotonic()
            async with od.connect(address=address,ble_device=ble,encryption_key=key,rotate_legacy_key=False) as dev:
                timing["connect_s"]=round(time.monotonic()-connect_started,3)
                prepare_started=time.monotonic()
                cfg=dev.config.cached
                if not cfg or not cfg.displays: raise RuntimeError("Device has no display configuration")
                if s.mode == "colour24":
                    # Snapshot both sources before preparation, even on failure.
                    # Exclude security packets, keys and device addresses.
                    rec["colour24_live_config"]=diagnostic_snapshot(cfg)
                    cached=getattr(e.runtime_data,"device_config",None)
                    if cached is not None:
                        rec["colour24_cached_config"]=diagnostic_snapshot(cached)
                    rec["colour24_library_runtime"]=getattr(od,"__version__","unknown")
                    if is_panel35(cfg) and getattr(cfg.displays[0],"color_scheme",None) in (0,4) and getattr(od,"__version__",None)=="8.3.1":
                        try: resolve_colour24(cfg)
                        except (ValueError,TypeError):
                            # The standalone diagnostic explicitly called config.read().
                            # Retry once on this connection before resorting to a user-bound readback.
                            cfg=await dev.config.read()
                            rec["colour24_reread_config"]=diagnostic_snapshot(cfg)
                            if not is_panel35(cfg): raise ValueError("Re-read panel identity differs; no frames sent")
                        try: resolve_colour24(cfg)
                        except (ValueError,TypeError):
                            if device_id in self.data["colour24_profiles"]:
                                fw=await dev.legacy.read_firmware_version()
                                # Match the capture's firmware release before using its mapping.
                                cfg,origin=self.colour24_config(device_id,cfg,fw)
                            else:
                                cfg,origin=self.colour24_config(device_id,cfg)
                        else: origin="native"
                        rec["colour24_config_source"]=origin
                        if origin=="imported-readback":
                            rec["colour24_effective_config"]=diagnostic_snapshot(cfg)
                            rec["colour24_profile_firmware"]=dict(self.data["colour24_profiles"][device_id]["firmware"])
                result,prepared=await self.process(prepare,data,cfg,s,p)
                if s.engine=="colour24-recipe" and external is not None and (external[1].get("palette")!=result.get("recipe_palette") or external[1].get("recipe_token")!=s.recipe_token):
                    raise ValueError("EPDOptimize provenance differs from current Colour24 calibration")
                rec.update(result)
                if external_original is not None:
                    rec.update(original=external_original,original_mime="image/jpeg",preview=external_preview,preview_model="epdoptimize-frozen-palette")
                if expected_frame is not None and result.get("frame_sha256")!=expected_frame:
                    raise ValueError("Prepared frame differs from the preview; render again with current configuration/temperature before sending")
                # Optional exact native-ink cache, built before any physical write.
                # A failed cache is not a failed rendering or upload.
                if s.mode=="full" and not chart and result.get("frame_sha256"):
                    try:
                        from .pages import native_cache
                        cached=await self.io(native_cache,prepared,cfg)
                        if cached: rec["page_source"]=cached
                    except Exception: _LOGGER.debug("Native page cache unavailable",exc_info=True)
                timing["prepare_s"]=round(time.monotonic()-prepare_started,3)
                self.jobs[device_id]["state"]="sending"
                upload_started=time.monotonic()
                def progress(done,total):
                    if total and done>=total:
                        timing["transfer_callback_s"]=round(time.monotonic()-upload_started,3)
                    job=self.jobs.get(device_id)
                    if job: job.update(done=done,total=total)
                if s.mode=="colour24":
                    if isinstance(prepared, LegacyDriveFrames):
                        # Exact 8.3.1 drive-write path from DisplayView.show, reusing already prepared frames.
                        from opendisplay.device.drive_write import drive_write
                        from opendisplay.encoding import compress_image_data, FIRMWARE_ZLIB_WINDOW_BITS
                        uploader=dev.legacy._uploader
                        stream=None
                        # For the local Spectra bridge, send a header-only START so the
                        # firmware confirms the index and pass count before any frame data.
                        from .colour24 import Mode as SpectraDriveMode
                        if uploader.supports_compression and not isinstance(prepared.mode, SpectraDriveMode):
                            from functools import partial
                            stream=await self.hass.async_add_executor_job(partial(compress_image_data,prepared.frames,level=6,window_bits=FIRMWARE_ZLIB_WINDOW_BITS))
                        async with dev.legacy._transaction():
                            reported=await drive_write(uploader,dev.legacy._channel,prepared.mode,prepared.frames,stream=stream,refresh=od.RefreshMode.FULL,progress_callback=progress)
                    else:
                        fn=dev.display.show_prepared
                        reported=await fn(prepared,**checked_kwargs(fn,{"progress_callback":progress}))
                    rec["reported_panel_temperature"]=reported if type(reported) in (int,float) else None
                else:
                    from .refresh import choose,validate_prepared
                    named=None
                    if benchmark_mode or refresh_strategy in ("quick","experimental","auto"):
                        if getattr(od,"__version__",None)=="8.3.1":
                            named=choose(benchmark_mode or refresh_strategy,cfg,(snapshot or {}).get("device_temperature"),approved_refresh)
                        if named is None:
                            if benchmark_mode: raise ValueError("Benchmark mode is not verified in live configuration, library or temperature; no test frames sent")
                            rec["refresh_fallback"]="No compatible/approved named mode in live configuration or temperature; using full"
                    elif refresh_strategy=="partial":
                        rec["refresh_fallback"]="Partial requires verified previous-frame identity; using full"
                    if named is not None:
                        from .transport_guard import guarded_drive_write, optimize_stream
                        frame=validate_prepared(prepared,result)
                        compression_start=time.monotonic()
                        stream,method=await self.process(optimize_stream,frame,prepared[1])
                        timing.update(compression_s=round(time.monotonic()-compression_start,3),baseline_payload_bytes=len(prepared[1]),compression_method=method)
                        timing.update(frame_bytes=len(frame),wire_payload_bytes=len(stream),compression='zlib',transport='guarded-zlib-v2')
                        rec["refresh_requested"]=named.mode.name
                        rec["refresh_signature"]=named.signature
                        # Compressed header-only START; all zlib bytes follow the ACK.
                        async with dev.legacy._transaction():
                            reported=await guarded_drive_write(dev.legacy._uploader,dev.legacy._channel,named.mode,frame,stream=stream,refresh=od.RefreshMode.FULL,progress_callback=progress,metrics=timing)
                        rec["refresh_actual"]=named.mode.name
                        rec["reported_panel_temperature"]=reported if type(reported) in (int,float) and math.isfinite(reported) else None
                    else:
                        fn=getattr(dev.legacy,"upload_prepared_image",None)
                        if fn is None: raise RuntimeError("Installed library lacks prepared-image upload; not sending a second-dithered preview")
                        kwargs={"progress_callback":progress}
                        if fast_refresh:
                            from .pages import fast_mode_eligible
                            if fast_mode_eligible(cfg,(snapshot or {}).get("device_temperature")) and "refresh_mode" in inspect.signature(fn).parameters and hasattr(od,"RefreshMode") and hasattr(od.RefreshMode,"FAST"):
                                kwargs["refresh_mode"]=od.RefreshMode.FAST
                                rec["refresh_requested"]="fast"
                            else: rec["refresh_fallback"]="Fast mode not verified in live configuration or library"
                        await fn(prepared,**checked_kwargs(fn,kwargs))
                timing["upload_and_refresh_s"]=round(time.monotonic()-upload_started,3)
                if "transfer_callback_s" in timing:
                    timing["after_transfer_callback_s"]=round(max(0,timing["upload_and_refresh_s"]-timing["transfer_callback_s"]),3)
                rec["status"]="sent"
        except asyncio.CancelledError:
            rec["status"]="interrupted"; rec["error"]="Upload cancelled; physical state unknown"
            await self.record(rec); raise
        except Exception as err:
            if rec["status"]=="sent":
                # The upload returned; a disconnect/cleanup failure cannot undo it.
                _LOGGER.warning("Image sent but BLE cleanup failed: %s",type(err).__name__)
                rec["warning"]="Display upload completed, but Bluetooth cleanup failed"
            else:
                # Never persist raw credential-bearing exceptions.
                rec["error"]=type(err).__name__
                if isinstance(err,(ValueError,RuntimeError)): rec["error"]+=": "+str(err)[:300]
                # These specific protocol errors contain only mode/temperature
                # metadata (never a connection address or key). Preserve the
                # distinction between ambient sensor and reported panel temp.
                elif (s.mode=="colour24" or rec.get("refresh_signature")) and type(err).__name__=="DriveModeSubstitutedError":
                    actual=getattr(err,"actual",None); temp=getattr(err,"temp_c",None)
                    rec["reported_panel_temperature"]=temp if type(temp) in (int,float) and math.isfinite(temp) else None
                    rec["actual_drive_mode"]=actual if type(actual) is int else None
                    rec["error"]+=f": firmware selected mode {rec['actual_drive_mode']} instead of {'colour24' if s.mode=='colour24' else rec['refresh_requested']}"
                    if rec["reported_panel_temperature"] is not None: rec["error"]+=f" at panel temperature {rec['reported_panel_temperature']} °C"
                    rec["error"]+="; no image frames sent"
                elif (s.mode=="colour24" or rec.get("refresh_signature")) and type(err).__name__=="DriveModeTemperatureError":
                    lo,hi=getattr(err,"temp_min_c",None),getattr(err,"temp_max_c",None)
                    rec["error"]+=": panel temperature outside requested mode window" if s.mode!="colour24" else ": panel temperature outside Colour24 window"
                    if type(lo) is int and type(hi) is int: rec["error"]+=f" ({lo}–{hi} °C)"
                    rec["error"]+="; no image frames sent"
                try:
                    await self.record(rec)
                except Exception as storage_err:
                    _LOGGER.error("Could not save failed experiment: %s",type(storage_err).__name__)
                raise RuntimeError(rec["error"]) from None
        timing["before_history_s"]=round(time.monotonic()-started,3)
        try:
            await self.record(rec)
        except Exception as err:
            _LOGGER.error("Image sent but experiment storage failed: %s",type(err).__name__)
            rec["warning"]=(rec.get("warning","")+"; saving experiment history failed").lstrip("; ")
        timing["total_s"]=round(time.monotonic()-started,3)
        _LOGGER.info("Studio upload timing (%s): %s",rec["refresh_requested"],timing)
        return {k:v for k,v in rec.items() if k not in ("source","external_source","page_source")}

    async def close(self):
        self.closed=True
        tasks=list((self.tasks | self.request_tasks | self.operation_tasks)-{asyncio.current_task()})
        for task in tasks: task.cancel()
        if tasks: await asyncio.gather(*tasks,return_exceptions=True)
        if self.executor_tasks: await asyncio.gather(*list(self.executor_tasks),return_exceptions=True)
