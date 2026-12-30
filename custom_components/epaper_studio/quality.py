"""Experimental, opt-in quality helpers; no dependency or waveform changes."""
from dataclasses import replace
import math

NOMINAL=((0,0,0),(255,255,255),(255,255,0),(255,0,0),(0,0,255),(0,255,0))


def adaptive_settings(im,s):
    """Conservative deterministic suggestion, not a validated quality winner.

    Never override explicitly non-neutral tonal controls. Keep the requested
    dither, fit, rotation, palette and mode. No extra physical refreshes.
    """
    import numpy as np
    from PIL import Image,ImageOps
    thumb=im.copy() if max(im.size)<=128 else im.resize((max(1,round(im.width*128/max(im.size))),max(1,round(im.height*128/max(im.size)))),Image.Resampling.LANCZOS)
    rgba=thumb.convert('RGBA'); white=Image.new('RGBA',rgba.size,'white')
    rgb=np.asarray(Image.alpha_composite(white,rgba).convert('RGB'),dtype=np.float32)/255
    luma=rgb@np.array([.2126,.7152,.0722],dtype=np.float32)
    low,high=np.quantile(luma,[.05,.95]); chroma=np.max(rgb,axis=2)-np.min(rgb,axis=2)
    # Tiny/flat images and pure ink graphics are left alone.
    unique=np.unique((rgb*255).astype(np.uint8).reshape(-1,3),axis=0)
    if len(unique)<64 or high-low<.15: return s
    return replace(s, shadows=s.shadows or (.18 if low<.15 else 0),
        highlights=s.highlights or (.12 if high>.94 else 0),
        gamut=s.gamut or (.3 if np.quantile(chroma,.85)>.55 else 0),
        exposure=s.exposure if s.exposure!=1 or np.median(luma)>.32 else 1.10)


def nearest_palette(palettes,device,mode,temperature,kind,entity,max_delta=3):
    """Only compare same device, mode and sensor origin. Never extrapolate."""
    if temperature is None or not math.isfinite(temperature):
        raise ValueError('Automatic calibration needs a current temperature')
    candidates=[]
    for name,p in palettes.items():
        if p['device_id']!=device or p.get('mode','full')!=mode: continue
        if p.get('temperature_kind','ambient')!=kind or p.get('temperature_entity')!=entity: continue
        t=p.get('temperature')
        if type(t) not in (float,int) or not math.isfinite(t): continue
        delta=abs(t-temperature)
        if delta<=max_delta: candidates.append((delta,name,p))
    if not candidates: raise ValueError('No matching calibration within 3 °C of the current sensor; select an explicit palette or calibrate')
    return min(candidates,key=lambda x:(x[0],x[1]))[1:]


def d50_to_d65(lab):
    """Bradford chromatic adaptation of media-relative CIELAB (no clipping).

    Preserve white-relative L>100 and signed coordinates; old library's
    absolute-white normalization must not be applied a second time.
    """
    import numpy as np
    d50=np.array([.96422,1.,.82521]); d65=np.array([.95047,1.,1.08883])
    m=np.array([[.8951,.2664,-.1614],[-.7502,1.7135,.0367],[.0389,-.0685,1.0296]])
    l,a,b=lab; fy=(l+16)/116; f=np.array([fy+a/500,fy,fy-b/200]); delta=6/29
    xyz=d50*np.where(f>delta,f**3,3*delta**2*(f-4/29))
    adapted=np.linalg.solve(m,(m@xyz)*(m@d65)/(m@d50))/d65
    f=np.where(adapted>delta**3,np.cbrt(adapted),adapted/(3*delta**2)+4/29)
    return (float(116*f[1]-16),float(500*(f[0]-f[1])),float(200*(f[1]-f[2])))


def preview_metrics(reference, rendered):
    """Approximate aligned-preview quality, never physical colorimetry.

    Compare CIELAB after a two-pixel Gaussian low-pass to avoid treating every
    dither dot as a color error. Report unblurred luma error independently.
    No score is used to silently choose a production preset.
    """
    import numpy as np
    from PIL import ImageFilter
    if reference.size!=rendered.size:
        raise ValueError('Quality comparison requires aligned images of equal size')
    def linear(rgb):
        x=np.asarray(rgb.convert('RGB'),dtype=np.float32)/255
        return np.where(x<=.04045,x/12.92,((x+.055)/1.055)**2.4)
    def lab(im):
        rgb=linear(im.convert('RGB').filter(ImageFilter.GaussianBlur(2)))
        xyz=rgb@np.array([[.4124564,.2126729,.0193339],[.3575761,.7151522,.1191920],[.1804375,.0721750,.9503041]],dtype=np.float32)
        xyz/=np.array([.95047,1.,1.08883],dtype=np.float32)
        delta=6/29; f=np.where(xyz>delta**3,np.cbrt(xyz),xyz/(3*delta**2)+4/29)
        return np.stack((116*f[:,:,1]-16,500*(f[:,:,0]-f[:,:,1]),200*(f[:,:,1]-f[:,:,2])),axis=-1)
    err=np.linalg.norm(lab(reference)-lab(rendered),axis=2)
    weights=np.array([.2126,.7152,.0722],dtype=np.float32)
    luma=float(np.mean(np.abs(linear(reference)@weights-linear(rendered)@weights)))
    return {'mean_delta_e76_blur2':round(float(err.mean()),3),'p95_delta_e76_blur2':round(float(np.quantile(err,.95)),3),'linear_luma_mae':round(luma,5)}


def correct_calibration(rgb, correction):
    """Explicit neutral reference correction in linear light.

    One RGB neutral sample provides a global gain. One per patch supports
    measured flat-field correction. References must be measured independently
    (neutral card at the same positions, same exposure and lighting), not a
    guess that the display's paper white is neutral. Clipping is reported.
    """
    import numpy as np
    from .pipeline import validate_palette,validate_palette24
    raw=(validate_palette24 if len(rgb)==24 else validate_palette)(rgb)
    if not isinstance(correction,dict) or set(correction)!={'neutral','target'}: raise ValueError('Provide neutral reference samples and target RGB')
    neutral,target=correction['neutral'],correction['target']
    def valid(c): return isinstance(c,list) and len(c)==3 and all(type(v) is int and 16<=v<=250 for v in c)
    if not isinstance(neutral,list) or len(neutral) not in (1,len(raw)) or not all(valid(c) for c in neutral) or not valid(target) or len(set(target))!=1:
        raise ValueError('Provide one neutral RGB reference or one per patch, and an equal-channel target; avoid black or clipped reference samples')
    def lin(v):
        x=np.asarray(v,dtype=np.float64)/255
        return np.where(x<=.04045,x/12.92,((x+.055)/1.055)**2.4)
    gain=lin(target)/lin(neutral)
    if np.any(gain<.25) or np.any(gain>4): raise ValueError('Reference correction exceeds safe 0.25–4× gain; retake reference with matched exposure')
    adjusted=lin(raw)*gain
    clipped=int(np.sum(adjusted>1))
    adjusted=np.clip(adjusted,0,1)
    encoded=np.rint(np.where(adjusted<=.0031308,12.92*adjusted,1.055*adjusted**(1/2.4)-.055)*255).astype(int).tolist()
    return {'rgb':encoded,'clipped_channels':clipped,'method':'linear-neutral-gain-v1','raw':raw,'neutral':neutral,'target':target}
