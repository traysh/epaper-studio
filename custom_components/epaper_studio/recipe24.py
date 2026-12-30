"""EPDOptimize recipe tokens are not physical ink codes. Only validated firmware
calibration can translate them to the three existing Spectra 6 passes."""
import hashlib
import io
import json
from PIL import Image
from .colour24 import resolve, signature, pack_frames, is_panel35
from .quality import d50_to_d65


def lab_rgb(lab):
    import numpy as np
    l,a,b=d50_to_d65(lab)
    fy=(l+16)/116; f=np.array([fy+a/500,fy,fy-b/200]); delta=6/29
    xyz=np.array([.95047,1.,1.08883])*np.where(f>delta,f**3,3*delta**2*(f-4/29))
    rgb=np.array([[3.2404542,-1.5371385,-.4985314],[-.969266,1.8760108,.041556],[.0556434,-.2040259,1.0572252]])@xyz
    rgb=np.clip(rgb,0,1)
    return [int(round(float(x)*255)) for x in np.where(rgb<=.0031308,12.92*rgb,1.055*rgb**(1/2.4)-.055)]


def token_color(i):
    return f'#0100{i:02x}'


def profile(config, custom=None):
    from .pipeline import validate_palette24
    if not is_panel35(config): raise ValueError("EPDOptimize Colour24 supports only panel 35, 800x480")
    mode,cal=resolve(config)
    d=config.displays[0]
    rotation=getattr(d,'rotation_enum',getattr(d,'rotation',0))
    if int(getattr(rotation,'value',rotation))!=0: raise ValueError('EPDOptimize Colour24 requires unrotated panel configuration')
    sig=signature(config)
    if custom is not None:
        if custom.get('signature')!=sig: raise ValueError('Calibration no longer matches the firmware palette and pass codes')
        rgb=validate_palette24(custom['rgb']); model='custom-measured-rgb'
    else:
        rgb=[lab_rgb((l/100,a/100,b/100)) for _,l,a,b in cal.entries]; model='relative-D50-to-sRGB-clipped'
    if len({tuple(c) for c in rgb})!=24:
        raise ValueError('Colour24 appearance has duplicate RGB values; use a distinct measured calibration')
    palette=[dict(name=f'recipe{i:02d}',color='#'+bytes(c).hex(),deviceColor=token_color(i)) for i,c in enumerate(rgb)]
    token=hashlib.sha256(json.dumps([sig,palette],sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return dict(palette=palette,token=token,signature=sig,model=model,temperature_min=mode.temp_min_c,temperature_max=mode.temp_max_c)


def indices(data):
    import numpy as np
    if not data or len(data)>5*1024*1024: raise ValueError("Invalid Colour24 recipe PNG size")
    with Image.open(io.BytesIO(data)) as im:
        if im.format!='PNG' or im.size!=(800,480) or im.mode not in ('RGB','RGBA','P') or im.getexif().get(274,1)!=1:
            raise ValueError('Colour24 recipe requires exact unrotated 800x480 PNG')
        rgba=np.asarray(im.convert('RGBA'))
    if np.any(rgba[:,:,0]!=1) or np.any(rgba[:,:,1]!=0) or np.any(rgba[:,:,2]>=24) or np.any(rgba[:,:,3]!=255):
        raise ValueError('Invalid Colour24 recipe token pixels; never send an appearance preview')
    return rgba[:,:,2].copy()


def appearance(idx,palette):
    import numpy as np
    table=np.array([list(bytes.fromhex(p['color'][1:])) for p in palette],dtype=np.uint8)
    return Image.fromarray(table[idx],mode='RGB')


def prepare_recipe(data,config,s,custom):
    from .pipeline import LegacyDriveFrames, png64, original_preview
    p=profile(config,custom)
    if s.recipe_token!=p['token']: raise ValueError('Colour24 calibration changed; render again with current calibration and temperature')
    idx=indices(data); mode,cal=resolve(config)
    rendered=appearance(idx,p['palette']); frames=pack_frames(idx,cal,mode.color_scheme)
    return dict(preview=png64(rendered),original=original_preview(rendered),original_mime='image/jpeg',sha256=hashlib.sha256(data).hexdigest(),frame_sha256=hashlib.sha256(frames).hexdigest(),colour24_mode_source=mode.source,colour24_mode_index=mode.mode_index,colour24_calibration_signature=p['signature'],colour24_palette_model=p['model'],recipe_palette=p['palette'],engine='epdoptimize-colour24'),LegacyDriveFrames(mode,frames)


def compare_previews(reference,previews):
    from .quality import preview_metrics
    def read(data):
        if len(data)>2*1024*1024: raise ValueError('Comparison image exceeds 2 MiB')
        with Image.open(io.BytesIO(data)) as im:
            if im.size!=(800,480) or im.format!='PNG': raise ValueError('Comparison requires aligned 800x480 PNG images')
            return im.convert('RGB')
    ref=read(reference)
    return [preview_metrics(ref,read(p)) for p in previews]


def mixture_chart(pairs):
    """Eight ordered pairs, three coverages each (25/50/75% of B).

    This is a measurement chart, not 24 extra firmware states. Use exact
    2x2 periodic motifs; no resampling or quantization after generation.
    """
    import numpy as np
    from .pipeline import png64
    if not isinstance(pairs,list) or len(pairs)!=8 or any(not isinstance(p,list) or len(p)!=2 or any(type(i) is not int or not 0<=i<24 for i in p) or p[0]==p[1] for p in pairs):
        raise ValueError('Enter eight ordered pairs of distinct recipe indices 0–23')
    y,x=np.indices((480,800));patch=y*4//480*6+x*6//800
    ix=np.zeros((480,800),dtype=np.uint8)
    motif=np.array([[0,2],[3,1]])[(y%2),(x%2)]
    for i,(a,b) in enumerate(pairs):
        for k in range(1,4):
            mask=patch==i*3+k-1;ix[mask]=np.where(motif[mask]<k,b,a)
    marker=np.zeros((480,800,3),dtype=np.uint8);marker[:,:,0]=1;marker[:,:,2]=ix
    return png64(Image.fromarray(marker,mode='RGB'))


def mixture_measurements(palette,pairs,measured):
    """Compare a photographed chart to an independent linear-light mean.

    The measurements are diagnostic only. They are never used as additional
    recipe colours, so the existing physical pass mapping stays unchanged.
    """
    import numpy as np
    from .quality import preview_metrics
    mixture_chart(pairs) # validate pair contract
    if not isinstance(measured,list) or len(measured)!=24 or any(not isinstance(c,list) or len(c)!=3 or any(type(v) is not int or not 0<=v<=255 for v in c) for c in measured):
        raise ValueError('Enter 24 measured RGB triples in chart order')
    rgb=np.array([list(bytes.fromhex(c['color'][1:])) for c in palette],dtype=np.float64)/255
    linear=np.where(rgb<=.04045,rgb/12.92,((rgb+.055)/1.055)**2.4)
    result=[]
    for i,(a,b) in enumerate(pairs):
        for k in range(1,4):
            v=linear[a]*(1-k/4)+linear[b]*k/4
            p=np.rint(np.where(v<=.0031308,12.92*v,1.055*v**(1/2.4)-.055)*255).astype(int).tolist()
            m=measured[i*3+k-1]
            score=preview_metrics(Image.new('RGB',(8,8),tuple(p)),Image.new('RGB',(8,8),tuple(m)))
            result.append(dict(pair=[a,b],coverage_b=k/4,predicted_rgb=p,measured_rgb=m,delta_e76=score['mean_delta_e76_blur2']))
    return result
