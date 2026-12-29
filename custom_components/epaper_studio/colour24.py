"""Local Spectra 6 compatibility bridge for py-opendisplay 8.3.1.

Wire contracts: 0xAE and 0xB0 in upstream v8.16.0 panel_drive.py;
4bpp pass frames in encoding/multipass.py. Only reads config, never writes LUTs.
"""
from dataclasses import dataclass
import struct
import zlib

MODE_HEAD = struct.Struct('<BB12sBBbbB8s8sH')
CAL_HEAD = struct.Struct('<BBBB')
CAL_ENTRY = struct.Struct('<Hhhh')

@dataclass(frozen=True)
class Mode:
    instance_number: int
    mode_index: int
    name: str
    color_scheme: int
    passes: int
    temp_min_c: int
    temp_max_c: int
    temp_policy: int
    source: str

@dataclass(frozen=True)
class Calibration:
    instance: int
    index: int
    flags: int
    entries: tuple


def bodies(config, kind):
    return [bytes(p.body) for p in (getattr(config, 'length_prefixed_packets', None) or ()) if p.packet_type == kind]


def diagnostic_snapshot(config):
    """Display-only metadata for reproducing parser/routing failures offline.

    Never export the full configuration, BLE address, auth or security packets.
    Raw bodies are bounded and restricted to display mode/calibration/panel TLVs.
    """
    displays=[]
    for d in (getattr(config, 'displays', None) or ())[:8]:
        item={}
        for field in ('instance_number','panel_ic_type','pixel_width','pixel_height','color_scheme','rotation'):
            value=getattr(d,field,None)
            if value is not None:
                value=getattr(value,'value',value)
                item[field]=value if type(value) in (int,str) else type(value).__name__
        displays.append(item)
    packets=[]
    relevant=[p for p in (getattr(config,'length_prefixed_packets',None) or ()) if p.packet_type in (0xae,0xb0,0xb1)]
    for p in relevant[:24]:
        body=bytes(p.body)
        item={'type':f'0x{p.packet_type:02x}','length':len(body),'hex':body[:4096].hex(),'truncated':len(body)>4096}
        if p.packet_type==0xae:
            try:
                m=mode_header(body)
                item['mode']={'name':m.name,'index':m.mode_index,'scheme':m.color_scheme,'passes':m.passes}
            except ValueError as err: item['parse_error']=str(err)
        elif p.packet_type==0xb0 and len(body)>=4:
            instance,index,flags,count=CAL_HEAD.unpack_from(body)
            item['calibration']={'instance':instance,'index':index,'flags':flags,'count':count}
        packets.append(item)
    return {'displays':displays,'display_packets':packets,'omitted_packets':max(0,len(relevant)-24)}


def mode_header(body):
    if len(body) < MODE_HEAD.size:
        raise ValueError('Truncated display mode header')
    instance, index, raw_name, scheme, passes, lo, hi, policy, _, _, length = MODE_HEAD.unpack_from(body)
    name = raw_name.split(b'\0', 1)[0].decode('ascii', errors='replace').lower()
    stored = length & 0x7fff
    if len(body) < MODE_HEAD.size + stored:
        raise ValueError('Truncated display mode sequence')
    if length & 0x8000:
        # Validate bounded DEFLATE, not used to construct or write waveforms.
        try:
            dec = zlib.decompressobj(-15)
            seq = dec.decompress(body[MODE_HEAD.size:MODE_HEAD.size+stored], 1025)
        except zlib.error as err:
            raise ValueError('Invalid compressed display mode sequence') from err
        if len(seq) > 1024 or not dec.eof or dec.unused_data or dec.unconsumed_tail:
            raise ValueError('Invalid compressed display mode sequence length')
    return Mode(instance,index,name,scheme,passes,lo,hi,policy,'raw-config')


def calibration_body(body):
    if len(body) < CAL_HEAD.size:
        raise ValueError('Truncated calibration header')
    instance,index,flags,count=CAL_HEAD.unpack_from(body)
    end=CAL_HEAD.size+count*CAL_ENTRY.size
    if len(body)<end:
        raise ValueError(f'Truncated calibration entries: mode {index}, flags 0x{flags:02x}, {len(body)} bytes (need {end})')
    if count!=24 or flags & ~0x0b or not flags & 2:
        return None  # not a known 24-entry, three-bit calibration
    if flags & 8 and len(body)<end+6:
        raise ValueError(f'Truncated Colour24 calibration white point: mode {index}, flags 0x{flags:02x}, {len(body)} bytes (need {end+6})')
    entries=tuple(CAL_ENTRY.unpack_from(body, CAL_HEAD.size+i*CAL_ENTRY.size) for i in range(count))
    # Match the upstream wire contract: uint16 packs up to five 3-bit
    # pass codes. Only the three actually requested are extracted below.
    # Lab is media-relative (signed centi-Lab); a colour can exceed paper
    # white (L* 100). Do not clamp, renormalise here or reject aliases.
    # The palette library validates its own numeric domain.
    return Calibration(instance,index,flags,entries)


def resolve(config):
    """Use raw named mode, or infer candidate from unique matching calibration.

    Inference is opt-in via explicit colour24 selection. START must confirm
    the candidate index and three passes before any frame data is transmitted.
    No guessed index or generic palette if calibration is truly missing.
    """
    d=config.displays[0]
    if int(d.color_scheme) not in (4,8) or (d.pixel_width,d.pixel_height)!=(800,480):
        raise ValueError('Legacy Colour24 bridge only supports 800x480 Spectra 6')
    instance=d.instance_number
    modes=[]
    for body in bodies(config,0xae):
        if len(body)<2 or body[0]!=instance: continue
        # Any named mode for this instance is relevant to checking conflicts.
        modes.append(mode_header(body))
    # Also recognise decoded modes when a config wrapper does not retain raw bodies.
    if not modes:
        modes=list(getattr(config,'display_modes',None) or ())
        modes=[m for m in modes if m.instance_number==instance]
    cals=[]
    for body in bodies(config,0xb0):
        if len(body)<2 or body[0]!=instance: continue
        c=calibration_body(body)
        if c is not None: cals.append(c)
    named=[m for m in modes if m.name.lower()=='colour24']
    if named:
        if len(named)!=1: raise ValueError('Ambiguous Colour24 mode')
        m=named[0]
        if m.passes!=3 or m.color_scheme not in (int(d.color_scheme),255):
            raise ValueError('Colour24 mode does not describe three Spectra 6 passes')
        matches=[c for c in cals if c.index==m.mode_index]
        if len(matches)!=1: raise ValueError('Colour24 requires its matching 24-colour calibration (0xb0)')
        return Mode(instance,m.mode_index,'colour24',int(d.color_scheme),3,m.temp_min_c,m.temp_max_c,m.temp_policy,'named-config'),matches[0]
    # Do not reinterpret a known different mode as colour24. If calibration
    # alone identifies one candidate, let the firmware decide at START.
    candidates=[c for c in cals if c.index!=0 and not any(m.mode_index==c.index for m in modes)]
    if len(candidates)!=1:
        raise ValueError('Cannot identify Colour24: no unique 24-colour calibration/mode index (0xb0). No image sent.')
    c=candidates[0]
    return Mode(instance,c.index,'colour24',int(d.color_scheme),3,25,30,0,'calibration-inferred'),c


def pack_frames(indices,cal,scheme):
    import numpy as np
    from PIL import Image
    from opendisplay.encoding.images import encode_4bpp
    if indices.ndim!=2 or indices.shape!=(480,800) or indices.min()<0 or indices.max()>=24:
        raise ValueError('Invalid Colour24 palette-index frame')
    frames=[]
    for p in range(3):
        codes=np.asarray([(entry[0] >> (3*p)) & 7 for entry in cal.entries],dtype=np.uint8)
        # The calibration contains physical nibble codes; never apply BWGBRY remapping.
        frame=encode_4bpp(Image.fromarray(codes[indices],mode='P'),bwgbry_mapping=False,half_planes=scheme==8)
        if len(frame)!=800*480//2: raise ValueError('Invalid Colour24 pass length')
        frames.append(frame)
    return b''.join(frames)


def prepare_spectra(im,config,kw):
    import numpy as np
    from epaper_dithering import Palette, PaletteEntry, DitherOptions, dither_image
    from opendisplay.device.imaging import _capabilities_from_config, _fit_for_display
    mode,cal=resolve(config)
    entries=[PaletteEntry(appearance=(l/100,a/100,b/100)) for _,l,a,b in cal.entries]
    # Newer dithering versions support the current relative-D50 contract.
    # Otherwise use the legacy library's own Lab handling; experimental preview.
    try:
        if hasattr(Palette,'from_relative_lab'):
            model='relative-D50'
            palette=Palette.from_relative_lab(entries,white_point='D50',measured=bool(cal.flags&1))
        else:
            model='legacy-absolute-Lab-approximation'
            palette=Palette.from_absolute_lab(entries,white_index=max(range(24),key=lambda i:cal.entries[i][1]),measured=bool(cal.flags&1))
    except (ValueError, TypeError) as err:
        lo,hi=min(e[1] for e in cal.entries)/100,max(e[1] for e in cal.entries)/100
        raise ValueError(f'Colour24 palette construction failed ({model}, mode {mode.mode_index}, flags 0x{cal.flags:02x}, L* {lo:.2f}..{hi:.2f}): {err}') from err
    fitted=_fit_for_display(im,_capabilities_from_config(config),kw['rotate'],kw['fit'])
    opts={k:kw[k] for k in ('serpentine','exposure','saturation') if k in kw}
    processed=dither_image(fitted,palette,DitherOptions(mode=kw['dither_mode'],**opts))
    if processed.mode!='P': raise ValueError('Dithering did not produce indexed Colour24 pixels')
    return mode,pack_frames(np.asarray(processed),cal,mode.color_scheme),processed,model
