"""HA adapter, bounded private history, and coordinated BLE writes."""
from __future__ import annotations
import asyncio
import base64
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import version
import uuid
import logging
import math
from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from .const import DOMAIN, VERSION, HISTORY_LIMIT
from .pipeline import Settings, PRESETS, prepare, load_image, validate_palette, decode64, offline_spectra_config
from .colour24 import diagnostic_snapshot, is_panel35, resolve as resolve_colour24, validate_readback, imported_config


_LOGGER = logging.getLogger(__name__)

class Studio:
    def __init__(self,hass):
        self.hass=hass
        self.store=Store(hass,1,DOMAIN,private=True)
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
        self.data.update(await self.store.async_load() or {})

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

    def palette(self,s,device_id):
        if not s.palette: return None
        p=self.data["palettes"].get(s.palette)
        if not p or p["device_id"]!=device_id: raise ValueError("Palette not found for this device")
        cfg=self.entry(device_id).runtime_data.device_config
        if getattr(cfg.displays[0],"color_scheme",None) not in (4,8):
            raise ValueError("Custom palettes currently support Spectra 6 only")
        return p["rgb"]

    def public_state(self):
        devices, diagnostics = self.discovery()
        return {"devices":devices,"discovery":diagnostics,"presets":PRESETS|self.data["presets"],"palettes":self.data["palettes"],"history":[{k:v for k,v in h.items() if k not in ("source","preview","original","result_photo","colour24_live_config","colour24_cached_config","colour24_reread_config","colour24_effective_config")} for h in self.data["history"]],"library":version("py-opendisplay"),"version":VERSION,"jobs":self.jobs,"temperature_sources":dict(self.data["temperature_sources"]),"colour24_profiles":{k:{j:v for j,v in p.items() if j!="display_packets"} for k,p in self.data["colour24_profiles"].items()}}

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

    def resolve_temperature(self,device_id,manual=None,entity_id=None):
        """Resolve once on the HA host; never substitute a guessed room temperature."""
        if manual is not None:
            if entity_id is not None:
                raise ValueError("Specify temperature or temperature_entity, not both")
            return self.validate_temperature(manual),None
        source=entity_id if entity_id is not None else self.data["temperature_sources"].get(device_id)
        if source is None:
            return None,None
        state=self.temperature_entity_state(source)
        try: value=float(state.state)
        except (ValueError,TypeError):
            raise ValueError(f"Temperature sensor {source} is unavailable or not numeric") from None
        unit=state.attributes["unit_of_measurement"]
        if unit=="°F": value=(value-32)*5/9
        elif unit=="K": value-=273.15
        return self.validate_temperature(value),source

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
        async with self.storage_lock:
            if len(self.data["presets"])>=50 and name not in self.data["presets"]: raise ValueError("Preset limit reached")
            self.data["presets"][name]=asdict(s); await self.store.async_save(self.data)

    async def save_palette(self,device_id,name,rgb,temperature=None):
        self.entry(device_id); rgb=validate_palette(rgb)
        if not isinstance(name,str) or not name.strip() or len(name)>80: raise ValueError("Invalid palette name")
        temperature,source=self.resolve_temperature(device_id,temperature)
        if temperature is None: raise ValueError("Enter or select a calibration temperature")
        async with self.storage_lock:
            if len(self.data["palettes"])>=50 and name not in self.data["palettes"]: raise ValueError("Palette limit reached")
            if name in self.data["palettes"]: raise ValueError("Palette name already exists; choose a new versioned name")
            self.data["palettes"][name]={"device_id":device_id,"rgb":rgb,"temperature":temperature,"temperature_entity":source}; await self.store.async_save(self.data)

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

    async def preview(self,device_id,data,s):
        if device_id is None or device_id == "":
            if s.mode != "full" or s.palette:
                raise ValueError("Offline Spectra 6 simulation supports six native colours and the panel default palette only; select a real display for other modes")
            cfg=offline_spectra_config(); p=None; profile="offline_spectra6_800x480"
        else:
            e=self.entry(device_id); cfg=e.runtime_data.device_config; p=self.palette(s,device_id); profile="native_cached"
            if s.mode=="colour24" and is_panel35(cfg):
                cfg,origin=self.colour24_config(device_id,cfg)
                if origin=="imported-readback": profile=origin
        async with self.processing:
            result,_=await self.hass.async_add_executor_job(prepare,data,cfg,s,p)
        return {**result,"profile":profile}

    async def record(self,rec):
        async with self.storage_lock:
            self.data["history"]=[rec]+self.data["history"][:HISTORY_LIMIT-1]
            await self.store.async_save(self.data)

    def get_history(self,id):
        for h in self.data["history"]:
            if h["id"]==id: return h
        raise ValueError("Experiment no longer in history")

    async def feedback(self,id,notes,photo=None):
        if not isinstance(notes,str) or len(notes)>2000: raise ValueError("Notes too long")
        if photo is not None:
            data=decode64(photo); await self.hass.async_add_executor_job(load_image,data)
        async with self.storage_lock:
            h=self.get_history(id); h["notes"]=notes
            if photo is not None: h["result_photo"]=photo
            await self.store.async_save(self.data)

    async def delete(self,kind,id):
        async with self.storage_lock:
            if kind=="history": self.data[kind]=[h for h in self.data[kind] if h["id"]!=id]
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

    def start_send(self,request_id,device_id,data,s,temperature=None):
        self.validate_request_id(request_id)
        if request_id in self.requests:
            return self.send_status(request_id)
        if self.closed: raise RuntimeError("Studio is unloading")
        self.entry(device_id)
        if any(r["device_id"]==device_id and r["status"]=="running" for r in self.requests.values()):
            raise RuntimeError("Display busy; wait for its current upload")
        if len(self.requests)>=32:
            old=next((k for k,r in self.requests.items() if r["status"]!="running"),None)
            if old is None: raise RuntimeError("Too many active uploads")
            del self.requests[old]
        receipt={"request_id":request_id,"device_id":device_id,"status":"running"}
        self.requests[request_id]=receipt
        # A browser RPC is only an acknowledgement. Its lifetime does not own BLE.
        task=asyncio.create_task(self._finish_request(receipt,data,s,temperature))
        self.request_tasks.add(task)
        task.add_done_callback(self.request_tasks.discard)
        return self.send_status(request_id)

    async def _finish_request(self,receipt,data,s,temperature):
        try:
            result=await self.send(receipt["device_id"],data,s,temperature)
            receipt.update(status="sent",history_id=result.get("id"))
            if result.get("warning"): receipt["warning"]=result["warning"]
        except asyncio.CancelledError:
            receipt.update(status="interrupted",error="Upload interrupted; physical state unknown")
            raise
        except Exception as err:
            receipt.update(status="failed",error=str(err)[:400] if isinstance(err,(ValueError,RuntimeError)) else type(err).__name__)

    def sent_preview(self,request_id):
        receipt=self.send_status(request_id)
        if receipt["status"]!="sent" or not receipt.get("history_id"):
            raise ValueError("No saved preview for this upload")
        return {"preview":self.get_history(receipt["history_id"]).get("preview")}

    async def send(self,device_id,data,s,temperature=None,temperature_entity=None):
        if self.closed: raise RuntimeError("Studio is unloading")
        e=self.entry(device_id); runtime=e.runtime_data
        if not hasattr(runtime,"upload_task"): raise RuntimeError("Unsupported native OpenDisplay runtime; refusing concurrent BLE access")
        prev=runtime.upload_task
        if device_id in self.jobs or (prev is not None and not prev.done()): raise RuntimeError("Display busy; wait for its current upload")
        temperature,source=self.resolve_temperature(device_id,temperature,temperature_entity)
        p=self.palette(s,device_id)
        # No await between checking and reserving. Native uploads can cancel our child task.
        task=asyncio.create_task(self._send(e,device_id,data,s,p,temperature,source))
        self.tasks.add(task)
        runtime.upload_task=task; self.jobs[device_id]={"state":"preparing","done":0,"total":0}
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling(): raise
            raise RuntimeError("Upload interrupted by a native upload or integration unload") from None
        finally:
            if runtime.upload_task is task: runtime.upload_task=None
            self.jobs.pop(device_id,None)
            self.tasks.discard(task)

    async def _send(self,e,device_id,data,s,p,temperature,temperature_entity=None):
        import opendisplay as od
        from .pipeline import checked_kwargs, LegacyDriveFrames
        rec={"id":uuid.uuid4().hex,"device_id":device_id,"at":datetime.now(timezone.utc).isoformat(),"settings":asdict(s),"temperature":temperature,"temperature_entity":temperature_entity,"library":version("py-opendisplay"),"studio_version":VERSION,"status":"failed","source":base64.b64encode(data).decode(),"palette_rgb":p}
        try:
            address=e.unique_id
            if not address: raise RuntimeError("Native device has no BLE address")
            ble=async_ble_device_from_address(self.hass,address,connectable=True)
            if ble is None: raise RuntimeError("Display not reachable via Home Assistant Bluetooth")
            raw=e.data.get("encryption_key")
            if raw is not None and (not isinstance(raw,str) or len(raw)!=32): raise RuntimeError("Invalid native encryption key; reauthenticate OpenDisplay")
            key=bytes.fromhex(raw) if raw is not None else None
            async with od.connect(address=address,ble_device=ble,encryption_key=key,rotate_legacy_key=False) as dev:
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
                async with self.processing:
                    result,prepared=await self.hass.async_add_executor_job(prepare,data,cfg,s,p)
                rec.update(result)
                self.jobs[device_id]["state"]="sending"
                def progress(done,total):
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
                    fn=getattr(dev.legacy,"upload_prepared_image",None)
                    if fn is None: raise RuntimeError("Installed library lacks prepared-image upload; not sending a second-dithered preview")
                    await fn(prepared,**checked_kwargs(fn,{"progress_callback":progress}))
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
                elif s.mode=="colour24" and type(err).__name__=="DriveModeSubstitutedError":
                    actual=getattr(err,"actual",None); temp=getattr(err,"temp_c",None)
                    rec["reported_panel_temperature"]=temp if type(temp) in (int,float) and math.isfinite(temp) else None
                    rec["actual_drive_mode"]=actual if type(actual) is int else None
                    rec["error"]+=f": firmware selected mode {rec['actual_drive_mode']} instead of colour24"
                    if rec["reported_panel_temperature"] is not None: rec["error"]+=f" at panel temperature {rec['reported_panel_temperature']} °C"
                    rec["error"]+="; no image frames sent"
                elif s.mode=="colour24" and type(err).__name__=="DriveModeTemperatureError":
                    lo,hi=getattr(err,"temp_min_c",None),getattr(err,"temp_max_c",None)
                    rec["error"]+=": panel temperature outside Colour24 window"
                    if type(lo) is int and type(hi) is int: rec["error"]+=f" ({lo}–{hi} °C)"
                    rec["error"]+="; no image frames sent"
                try:
                    await self.record(rec)
                except Exception as storage_err:
                    _LOGGER.error("Could not save failed experiment: %s",type(storage_err).__name__)
                raise RuntimeError(rec["error"]) from None
        try:
            await self.record(rec)
        except Exception as err:
            _LOGGER.error("Image sent but experiment storage failed: %s",type(err).__name__)
            rec["warning"]=(rec.get("warning","")+"; saving experiment history failed").lstrip("; ")
        return {k:v for k,v in rec.items() if k!="source"}

    async def close(self):
        self.closed=True
        tasks=list(self.tasks | self.request_tasks)
        for task in tasks: task.cancel()
        if tasks: await asyncio.gather(*tasks,return_exceptions=True)
