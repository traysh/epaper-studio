"""Validate client-supplied EPDOptimize provenance, without trusting pixel claims.

The native PNG encoder independently checks every physical colour and the live
frame hash. Metadata is descriptive, not an authorization or executable input.
"""
from __future__ import annotations
import hashlib
import json
import re
from .pipeline import Settings, decode64, load_image, original_preview, native_indices, png64

VERSION='1.4.2'
NOMINAL={'black':'#000000','white':'#ffffff','yellow':'#ffff00','red':'#ff0000','blue':'#0000ff','green':'#00ff00'}
HEX=re.compile(r'#[0-9a-fA-F]{6}\Z')


def parse_external(value, settings, expected_frame):
    if value is None: return None
    recipe=settings.engine=='colour24-recipe'
    if not recipe and settings != Settings(engine='native-png',dither='none'):
        raise ValueError('EPDOptimize requires neutral native PNG encoding settings')
    if not isinstance(expected_frame,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_frame):
        raise ValueError('Render and validate the EPDOptimize preview before uploading')
    if not isinstance(value,dict) or set(value)!={'source','metadata'}:
        raise ValueError('Invalid EPDOptimize submission')
    meta=value['metadata']
    if not isinstance(meta,dict) or set(meta)!=({'version','settings','palette','effective_options','width','height'}|({'recipe_token'} if recipe else set())) or meta['version']!=VERSION:
        raise ValueError('Unsupported EPDOptimize provenance')
    try:
        raw=json.dumps(meta,allow_nan=False,separators=(',',':'))
    except (ValueError,TypeError,RecursionError) as err:
        raise ValueError('Invalid EPDOptimize metadata') from err
    if len(raw.encode('utf8'))>16384: raise ValueError('EPDOptimize metadata exceeds 16 KiB')
    if any(type(meta[k]) is not int or not 1<=meta[k]<=2400 for k in ('width','height')) or meta['width']*meta['height']>2_000_000:
        raise ValueError('Invalid EPDOptimize display dimensions')
    palette=meta['palette']
    if recipe and (meta['recipe_token']!=settings.recipe_token or (meta['width'],meta['height'])!=(800,480)): raise ValueError('Invalid Colour24 recipe provenance')
    if not isinstance(palette,list) or len(palette)!=(24 if recipe else 6): raise ValueError('Invalid EPDOptimize palette')
    for i,p in enumerate(palette):
        if not isinstance(p,dict) or set(p)!={'name','color','deviceColor'} or not isinstance(p['name'],str) or not isinstance(p['color'],str) or not isinstance(p['deviceColor'],str) or not HEX.fullmatch(p['color']) or (p['name']!=f'recipe{i:02d}' or p['deviceColor']!=f'#0100{i:02x}' if recipe else NOMINAL.get(p['name'])!=p['deviceColor'].lower()):
            raise ValueError('Invalid EPDOptimize ink mapping')
    if len({p['name'] for p in palette})!=len(palette) or len({p['color'].lower() for p in palette})!=len(palette):
        raise ValueError('Duplicate EPDOptimize palette colours')
    s=meta['settings']
    if not isinstance(s,dict) or set(s)-({'edge','compress'} if recipe else set())!=({'palette','preset','algorithm','matching','fit','rotation','engine','serpentine'}|({'refine'} if recipe else set())):
        raise ValueError('Invalid EPDOptimize settings snapshot')
    if (not isinstance(s['palette'],str) or not 1<=len(s['palette'])<=100
        or (recipe and (not s['palette'].startswith('colour24:') or type(s['refine']) is not bool or any(type(s[k]) is not bool for k in ('edge','compress') if k in s)))
        or (not recipe and s['palette'] not in ('aitjcize','spectra6','boeber','legacy','ideal') and not s['palette'].startswith('custom:'))
        or s['preset'] not in ('auto','balanced','dynamic','vivid','soft','grayscale','restore','posterScan')
        or s['algorithm'] not in ('preset','floydSteinberg','burkes','stucki','jarvisJudiceNinke','sierra3','sierra2','atkinson','blueNoise','ordered','simple2D','riemersma','quantizationOnly')
        or s['matching'] not in ('preset','rgb','lab','chroma') or s['fit'] not in ('contain','cover','stretch')
        or type(s['rotation']) is not int or s['rotation'] not in (0,90,180,270)
        or s['engine'] not in ('auto','js','wasm') or type(s['serpentine']) is not bool):
        raise ValueError('Invalid EPDOptimize settings snapshot')
    if not isinstance(meta['effective_options'],dict): raise ValueError('Invalid EPDOptimize effective options')
    return decode64(value['source']),json.loads(raw)


def prepare_external_original(external, prepared):
    """Validate source and nominal PNG dimensions before opening BLE. The original
    photo is private, separate from the exact PNG that is used for replay."""
    from PIL import Image
    import io
    data,meta=external
    if 'recipe_token' in meta:
        from .recipe24 import indices,appearance
        preview=png64(appearance(indices(prepared),meta['palette']))
        return original_preview(load_image(data,1000)),hashlib.sha256(data).hexdigest(),preview
    with Image.open(io.BytesIO(prepared)) as im:
        if im.format!='PNG' or im.size!=(meta['width'],meta['height']):
            raise ValueError('EPDOptimize metadata dimensions differ from the device PNG')
        # Check the physical codes before opening BLE. Reconstruct the frozen
        # upstream colour estimate from the exact device PNG, not a second dither.
        indices=native_indices(im,meta['width'],meta['height'])
    rgb={p['name']:bytes.fromhex(p['color'][1:]) for p in meta['palette']}
    image=Image.fromarray(indices,mode='P')
    image.putpalette([v for n in NOMINAL for v in rgb[n]]+[0]*750)
    preview=png64(image.convert('RGB'))
    return original_preview(load_image(data,1000)),hashlib.sha256(data).hexdigest(),preview
