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


def load_image(data):
    if not data or len(data)>MAX_IMAGE:
        raise ValueError("Image exceeds 5 MiB or is empty")
    with Image.open(io.BytesIO(data)) as im:
        if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height > MAX_PIXELS:
            raise ValueError("Use JPEG, PNG or WebP up to 25 megapixels")
        im.load()
        return ImageOps.exif_transpose(im).copy()


def png64(im):
    stream=io.BytesIO()
    im.save(stream, format="PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def original_preview(im):
    im=im.copy(); im.thumbnail((1200,1200))
    return png64(im.convert("RGB"))


def validate_palette(raw):
    if not isinstance(raw,list) or len(raw)!=6 or any(not isinstance(c,list) or len(c)!=3 or any(type(v) is not int or not 0<=v<=255 for v in c) for c in raw):
        raise ValueError("Enter six RGB triples, in black, white, yellow, red, blue, green order")
    if len({tuple(c) for c in raw})!=6:
        raise ValueError("Each measured colour must be distinct")
    if sum(raw[0])>=sum(raw[1]):
        raise ValueError("Black must be darker than white")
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
    kw=dict(dither_mode=DitherMode(s.dither), fit=FitMode[s.fit.upper()], rotate=Rotation(s.rotation))
    if s.exposure!=1: kw["exposure"]=s.exposure
    if s.saturation!=1: kw["saturation"]=s.saturation
    if not s.serpentine: kw["serpentine"]=False
    for k in ("shadows","highlights","tone","gamut","dbs"):
        if getattr(s,k): kw[k]=getattr(s,k)
    if raw_palette is not None: kw["palette"]=palette_object(raw_palette)
    return kw


def prepare(data, config, s, raw_palette=None):
    import opendisplay as od
    im=load_image(data)
    kw=options(s,raw_palette)
    if s.mode=="colour24":
        fn=getattr(od,"prepare_drive_mode",None)
        if fn is None: raise RuntimeError("Installed py-opendisplay has no multipass preparation API")
        prepared=fn(im,config,s.mode,**checked_kwargs(fn,kw))
        processed=prepared.processed
    else:
        fn=od.prepare_image
        if not s.measured: kw["use_measured_palettes"]=False
        prepared=fn(im,config=config,**checked_kwargs(fn,kw))
        _,_,processed=prepared
    preview=od.preview_image(processed,config=config,rotate=kw["rotate"])
    return {"preview":png64(preview), "original":original_preview(im), "sha256":hashlib.sha256(data).hexdigest()},prepared


def swatches(width,height):
    from PIL import ImageDraw
    im=Image.new("RGB",(width,height)); draw=ImageDraw.Draw(im)
    for i,c in enumerate(("#000000","#ffffff","#ffff00","#ff0000","#0000ff","#00ff00")):
        x,y=i%3,i//3
        draw.rectangle((x*width//3,y*height//2,(x+1)*width//3-1,(y+1)*height//2-1),fill=c)
    b=io.BytesIO(); im.save(b,format="PNG"); return b.getvalue()
