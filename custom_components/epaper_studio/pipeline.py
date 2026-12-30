"""Pure settings, image decoding and upstream adapter. No Home Assistant imports."""
from __future__ import annotations
import base64
import binascii
from dataclasses import asdict, dataclass, fields
import hashlib
import inspect
import io
import math
from PIL import Image, ImageOps
from .const import MAX_IMAGE, MAX_PIXELS

ALGORITHMS = ("floyd-steinberg", "burkes", "stucki", "jarvis-judice-ninke", "sierra", "sierra-lite", "atkinson", "ordered", "dizzy", "none")

@dataclass(frozen=True)
class Settings:
    mode: str = "full"
    dither: str = "floyd-steinberg"
    fit: str = "contain"
    rotation: int = 0
    exposure: float = 1.0
    saturation: float = 1.0
    shadows: float = 0.0
    highlights: float = 0.0
    tone: float = 0.0
    gamut: float = 0.0
    measured: bool = True
    serpentine: bool = True
    dbs: bool = False
    palette: str = ""
    palette24: str = ""
    engine: str = "native"
    lab_model: str = "upstream"
    recipe_token: str = ""

    @classmethod
    def parse(cls, raw=None):
        raw = {} if raw is None else raw
        if not isinstance(raw, dict) or set(raw) - {f.name for f in fields(cls)}:
            raise ValueError("Unknown image setting")
        s = cls(**raw)
        if s.mode not in ("full", "colour24") or s.dither not in ALGORITHMS or s.fit not in ("contain", "cover", "stretch", "crop"):
            raise ValueError("Invalid mode, dithering or fit")
        if type(s.rotation) is not int or s.rotation not in (0,90,180,270):
            raise ValueError("Invalid rotation")
        for k, low, high in (("exposure", .25, 2), ("saturation", 0, 2), *((k,0,1) for k in ("shadows","highlights","tone","gamut"))):
            v = getattr(s,k)
            if type(v) not in (int,float) or not math.isfinite(v) or not low <= v <= high:
                raise ValueError(f"Invalid {k}")
        if any(type(getattr(s,k)) is not bool for k in ("measured","serpentine","dbs")) or not isinstance(s.palette,str) or len(s.palette)>80:
            raise ValueError("Invalid palette or toggle")
        if s.engine not in ("native","adaptive","native-png","colour24-chart","colour24-recipe") or s.lab_model not in ("upstream","relative-d65"):
            raise ValueError("Invalid image engine or Lab model")
        if not isinstance(s.palette24,str) or len(s.palette24)>80 or (s.palette24 and s.mode!="colour24"):
            raise ValueError("24-colour palette requires Colour24 mode")
        if s.engine=="adaptive" and s.mode!="full": raise ValueError("Adaptive processor is experimental six-colour only")
        if s.engine=="native-png" and (s.mode!="full" or s.dither!="none" or not s.serpentine or s.rotation or s.exposure!=1 or s.saturation!=1 or s.shadows or s.highlights or s.tone or s.gamut or s.dbs):
            raise ValueError("Native PNG must be exact-sized, unrotated, without image adjustments")
        if s.engine=="colour24-recipe":
            import re
            if not isinstance(s.recipe_token,str) or not re.fullmatch(r"[0-9a-f]{64}",s.recipe_token) or s!=cls(mode="colour24",dither="none",engine="colour24-recipe",palette24=s.palette24,recipe_token=s.recipe_token):
                raise ValueError("Colour24 recipe requires neutral settings and a validated calibration token")
        elif s.recipe_token!="": raise ValueError("Unexpected Colour24 recipe token")
        if s.engine=="colour24-chart" and (s.mode!="colour24" or s.palette24 or s.rotation or s.exposure!=1 or s.saturation!=1):
            raise ValueError("Colour24 chart requires neutral unrotated firmware calibration")
        if s.mode == "colour24" and (s.shadows or s.highlights or s.tone or s.gamut or s.dbs or s.palette or not s.measured):
            raise ValueError("Colour24 uses firmware calibration; shadows/highlights/tone/gamut/DBS/custom palettes are not available in the documented multipass API")
        if s.palette and not s.measured:
            raise ValueError("Custom palettes require measured mode")
        return s

PRESETS = {
    "baseline": asdict(Settings()),
    "photo": asdict(Settings(dither="stucki", tone=.25, gamut=.35, dbs=True)),
    "colour24": asdict(Settings(mode="colour24")),
    "dashboard": asdict(Settings(dither="none")),
    "adaptive_experimental": asdict(Settings(engine="adaptive")),
    "colour24_relative": asdict(Settings(mode="colour24",lab_model="relative-d65")),
    "native_png": asdict(Settings(engine="native-png",dither="none")),
}


def decode64(value):
    if not isinstance(value,str) or len(value) > ((MAX_IMAGE+2)//3)*4:
        raise ValueError("Image exceeds 5 MiB")
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError,binascii.Error) as err:
        raise ValueError("Invalid base64 image") from err
    if not data or len(data)>MAX_IMAGE:
        raise ValueError("Image exceeds 5 MiB or is empty")
    return data


def load_image(data, max_edge=2400):
    if not data or len(data)>MAX_IMAGE:
        raise ValueError("Image exceeds 5 MiB or is empty")
    with Image.open(io.BytesIO(data)) as im:
        if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height > MAX_PIXELS:
            raise ValueError("Use JPEG, PNG or WebP up to 25 megapixels")
        # JPEG decoder can reduce resolution without a full-resolution allocation.
        # Preserve small reference inputs exactly. PNG/WebP require decoding first.
        # Bound the intermediate long edge before EXIF transpose/copies.
        if max_edge and im.format=="JPEG" and max(im.size)>max_edge:
            scale=(max_edge*2/3)/max(im.size)
            im.draft(im.mode,(max(1,int(im.width*scale)),max(1,int(im.height*scale))))
        im.load()
        if max_edge and max(im.size)>max_edge:
            # Palette-indexed inputs must be expanded before interpolation.
            if im.mode=="P":
                im=im.convert("RGBA" if "transparency" in im.info else "RGB")
            im.thumbnail((max_edge,max_edge),Image.Resampling.LANCZOS,reducing_gap=2.0)
        # Return detached pixels; use in-place EXIF transpose where supported.
        ImageOps.exif_transpose(im,in_place=True)
        return im.copy()


def png64(im):
    stream=io.BytesIO()
    im.save(stream, format="PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def original_preview(im):
    # Resize first rather than copying the whole image. JPEG thumbnails never
    # affect prepared frames; the original compressed source is stored separately.
    scale=min(1,1000/max(im.size))
    thumb=im.resize((max(1,round(im.width*scale)),max(1,round(im.height*scale))),Image.Resampling.LANCZOS) if scale<1 else im
    rgba=thumb.convert("RGBA")
    rgb=Image.alpha_composite(Image.new("RGBA",rgba.size,"white"),rgba).convert("RGB")
    stream=io.BytesIO(); rgb.save(stream,format="JPEG",quality=85,optimize=True)
    return base64.b64encode(stream.getvalue()).decode("ascii")


def validate_palette(raw):
    if not isinstance(raw,list) or len(raw)!=6 or any(not isinstance(c,list) or len(c)!=3 or any(type(v) is not int or not 0<=v<=255 for v in c) for c in raw):
        raise ValueError("Enter six RGB triples, in black, white, yellow, red, blue, green order")
    if len({tuple(c) for c in raw})!=6:
        raise ValueError("Each measured colour must be distinct")
    if sum(raw[0])>=sum(raw[1]):
        raise ValueError("Black must be darker than white")
    return raw


def validate_palette24(raw):
    if not isinstance(raw,list) or len(raw)!=24 or any(not isinstance(c,list) or len(c)!=3 or any(type(v) is not int or not 0<=v<=255 for v in c) for c in raw):
        raise ValueError("Enter 24 RGB triples in the exact chart index order")
    if len({tuple(c) for c in raw})<6: raise ValueError("Calibration has too few distinguishable colours")
    return raw


def palette_object(raw):
    from epaper_dithering import Palette
    names=("black","white","yellow","red","blue","green")
    nominal=("#000000","#ffffff","#ffff00","#ff0000","#0000ff","#00ff00")
    return Palette.from_srgb([(tuple(c),n,h) for c,n,h in zip(validate_palette(raw),names,nominal)], measured=True)


def checked_kwargs(func, kwargs):
    """Never quietly drop a requested control when the installed library differs."""
    sig=inspect.signature(func)
    if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        missing=set(kwargs)-set(sig.parameters)
        if missing:
            raise RuntimeError("Installed OpenDisplay library does not support: "+", ".join(sorted(missing)))
    return kwargs


def options(s, raw_palette=None):
    from opendisplay import DitherMode, FitMode, Rotation
    kw=dict(dither_mode=DitherMode(s.dither.replace("-", "_")), fit=FitMode[s.fit.upper()], rotate=Rotation(s.rotation))
    if s.exposure!=1: kw["exposure"]=s.exposure
    if s.saturation!=1: kw["saturation"]=s.saturation
    if not s.serpentine: kw["serpentine"]=False
    for k in ("shadows","highlights","tone","gamut","dbs"):
        if getattr(s,k): kw[k]=getattr(s,k)
    if raw_palette is not None: kw["palette"]=palette_object(raw_palette)
    return kw


@dataclass(frozen=True)
class LegacyDriveFrames:
    """8.3.1 has no public prepared-drive wrapper; keep exact encoded frames."""
    mode: object
    frames: bytes


def legacy_custom_prepare(im, config, kw):
    """8.3.1 single-pass Spectra 6 adapter; no second dithering or global monkeypatch."""
    from epaper_dithering import DitherOptions, dither_image
    from opendisplay.device.imaging import _capabilities_from_config, _fit_for_display, _resolve_dbs
    from opendisplay.encoding import encode_image, compress_image_data, FIRMWARE_ZLIB_WINDOW_BITS
    caps = _capabilities_from_config(config)
    if int(caps.color_scheme) not in (4, 8):
        raise ValueError("Custom palettes currently support Spectra 6 only")
    fitted = _fit_for_display(im, caps, kw["rotate"], kw["fit"])
    opts = {k: v for k, v in kw.items() if k not in ("rotate", "fit", "palette", "use_measured_palettes", "dither_mode", "dbs")}
    opts["mode"] = kw["dither_mode"]
    opts["dbs"] = _resolve_dbs(kw.get("dbs"), config.displays[0])
    processed = dither_image(fitted, kw["palette"], DitherOptions(**opts))
    frames = encode_image(processed, caps.color_scheme)
    return frames, compress_image_data(frames, level=6, window_bits=FIRMWARE_ZLIB_WINDOW_BITS), processed


def offline_spectra_config():
    """Preview-only profile, not a live device or an upload configuration.

    The native preparation API accepts a config-shaped object. Panel 35 is
    the 7.3-inch Spectra 6 preset; use six native inks, no guessed drive data.
    """
    from types import SimpleNamespace
    from opendisplay import ColorScheme, Rotation
    display = SimpleNamespace(pixel_width=800, pixel_height=480,
        rotation_enum=Rotation.ROTATE_0, color_scheme=ColorScheme.BWGBRY.value,
        instance_number=0, panel_ic_type=35, ppi=128)
    return SimpleNamespace(displays=[display], display_panels=[],
        display_modes=[], display_calibrations=[])


def prepare(data, config, s, raw_palette=None, score=False):
    if s.engine=="colour24-recipe":
        from .recipe24 import prepare_recipe
        return prepare_recipe(data,config,s,raw_palette)
    import opendisplay as od
    # Native CROP means a 1:1 centre crop, not a rescaled cover. Preserve it.
    display=config.displays[0] if getattr(config,"displays",None) else None
    max_edge=max(2400,3*max(getattr(display,"pixel_width",0),getattr(display,"pixel_height",0)))
    im=load_image(data, None if s.fit=="crop" or s.engine=="native-png" else max_edge)
    if s.engine=="native-png": return prepare_native_png(data,im,config,s,raw_palette)
    def metrics(processed,rotate,fit):
        if not score: return {}
        from opendisplay.device.imaging import _capabilities_from_config,_fit_for_display
        from .quality import preview_metrics
        reference=_fit_for_display(im,_capabilities_from_config(config),rotate,fit)
        return {"metrics":preview_metrics(reference,processed)}
    original_settings=s
    if s.engine=="adaptive":
        from .quality import adaptive_settings
        s=adaptive_settings(im,s)
    kw=options(s,raw_palette if s.mode=="full" else None)
    if s.mode=="colour24":
        fn=getattr(od,"prepare_drive_mode",None)
        if fn is not None and not s.palette24 and s.lab_model=="upstream" and s.engine!="colour24-chart":
            prepared=fn(im,config,s.mode,**checked_kwargs(fn,kw))
            processed=prepared.processed
        elif getattr(od, "__version__", None) == "8.3.1":
            from opendisplay.device.imaging import prepare_multipass
            if getattr(config.displays[0], "color_scheme", None) in (4, 8):
                from .colour24 import prepare_spectra, signature
                mode, frames, processed, palette_model = prepare_spectra(im, config, kw, raw_palette=raw_palette, lab_model=s.lab_model, chart=s.engine=="colour24-chart")
                prepared = LegacyDriveFrames(mode, frames)
                preview=od.preview_image(processed,config=config,rotate=kw["rotate"])
                return {"preview":png64(preview), "original":original_preview(preview if s.engine=="colour24-chart" else im),"original_mime":"image/jpeg", "sha256":hashlib.sha256(data).hexdigest(), "colour24_mode_source":mode.source, "colour24_mode_index":mode.mode_index, "colour24_palette_model":palette_model,"colour24_calibration_signature":signature(config),"frame_sha256":hashlib.sha256(frames).hexdigest(),"decode_size":list(im.size),**metrics(processed,kw["rotate"],kw["fit"])},prepared
            if s.palette24 or s.lab_model!="upstream" or s.engine=="colour24-chart": raise ValueError("Custom Colour24 processing requires the Spectra 6 bridge")
            instance = config.displays[0].instance_number
            mode = next((m for m in config.display_modes if m.name.lower()==s.mode and m.instance_number==instance), None)
            if mode is None or mode.passes != 3:
                d = config.displays[0]
                raise RuntimeError(f"Colour24 reached the legacy non-Spectra encoder: scheme={getattr(d,'color_scheme',None)!r}, panel={getattr(d,'panel_ic_type',None)}, size={getattr(d,'pixel_width',None)}x{getattr(d,'pixel_height',None)}. See Experiments > Inspect for live configuration diagnostics; no frames sent.")
            frames, processed = prepare_multipass(im, config, mode, **checked_kwargs(prepare_multipass,kw))
            prepared = LegacyDriveFrames(mode, frames)
        else:
            raise RuntimeError("Installed py-opendisplay has no supported multipass preparation API")
    else:
        fn=od.prepare_image
        if not s.measured: kw["use_measured_palettes"]=False
        if raw_palette is not None and "palette" not in inspect.signature(fn).parameters and getattr(od,"__version__",None)=="8.3.1":
            prepared=legacy_custom_prepare(im,config,kw)
        else:
            prepared=fn(im,config=config,**checked_kwargs(fn,kw))
        _,_,processed=prepared
    preview=od.preview_image(processed,config=config,rotate=kw["rotate"])
    result={"preview":png64(preview), "original":original_preview(im),"original_mime":"image/jpeg", "sha256":hashlib.sha256(data).hexdigest(),"decode_size":list(im.size),**metrics(processed,kw["rotate"],kw["fit"])}
    frame=prepared[0] if isinstance(prepared,tuple) else getattr(prepared,"frames",None)
    if isinstance(frame,bytes): result["frame_sha256"]=hashlib.sha256(frame).hexdigest()
    if original_settings.engine=="adaptive": result["effective_settings"]=asdict(s)
    return result,prepared


def swatches(width,height):
    from PIL import ImageDraw
    im=Image.new("RGB",(width,height)); draw=ImageDraw.Draw(im)
    for i,c in enumerate(("#000000","#ffffff","#ffff00","#ff0000","#0000ff","#00ff00")):
        x,y=i%3,i//3
        draw.rectangle((x*width//3,y*height//2,(x+1)*width//3-1,(y+1)*height//2-1),fill=c)
    b=io.BytesIO(); im.save(b,format="PNG"); return b.getvalue()


def native_indices(im, width, height):
    """Accept only the six exact nominal RGB values in native ink order."""
    import numpy as np
    from .quality import NOMINAL
    if im.size!=(width,height) or im.mode not in ("RGB","RGBA","P"):
        raise ValueError("Native PNG must have exact native display dimensions")
    rgba=np.asarray(im.convert("RGBA"))
    if np.any(rgba[:,:,3]!=255): raise ValueError("Native PNG cannot contain transparency")
    indices=np.full((height,width),255,dtype=np.uint8)
    for i,c in enumerate(NOMINAL): indices[np.all(rgba[:,:,:3]==c,axis=2)]=i
    if np.any(indices==255): raise ValueError("Native PNG contains non-native colours; export device-colour PNG, not calibrated preview")
    return indices


def prepare_native_png(data,im,config,s,raw_palette):
    import opendisplay as od
    from opendisplay.device.imaging import _capabilities_from_config
    from opendisplay.encoding import encode_image, compress_image_data, FIRMWARE_ZLIB_WINDOW_BITS
    from opendisplay.display_palettes import get_palette_for_display
    from .quality import NOMINAL
    # Do not let a user-supplied EXIF/ICC tag change physical colour codes.
    with Image.open(io.BytesIO(data)) as original:
        if original.format!="PNG" or original.size!=im.size or original.getexif().get(274,1)!=1:
            raise ValueError("Use an unrotated native-colour PNG")
    caps=_capabilities_from_config(config)
    if int(caps.color_scheme) not in (4,8): raise ValueError("Native PNG currently supports Spectra 6 only")
    if caps.rotation: raise ValueError("Native PNG requires unrotated panel configuration")
    idx=native_indices(im,caps.width,caps.height)
    processed=Image.fromarray(idx,mode="P")
    if raw_palette is not None:
        palette=palette_object(raw_palette)
    else:
        palette=get_palette_for_display(config.displays[0].panel_ic_type,caps.color_scheme,s.measured)
    colors=palette.preview_rgb()
    processed.putpalette([v for c in colors for v in c]+[0]*(768-len(colors)*3))
    frames=encode_image(processed,caps.color_scheme)
    compressed=compress_image_data(frames,level=6,window_bits=FIRMWARE_ZLIB_WINDOW_BITS)
    return {"preview":png64(processed.convert("RGB")),"original":original_preview(im),"original_mime":"image/jpeg","sha256":hashlib.sha256(data).hexdigest(),"frame_sha256":hashlib.sha256(frames).hexdigest(),"engine":"external-native-png"},(frames,compressed,processed)
