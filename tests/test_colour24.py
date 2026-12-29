import struct
import zlib
from types import SimpleNamespace as NS
import sys
import types
import pytest
from studio_under_test.colour24 import resolve, mode_header, pack_frames


def packet(kind,body):
    return NS(packet_type=kind,body=body)


def mode_packet(index=6, name=b'colour24', passes=3):
    compressor=zlib.compressobj(wbits=-15)
    payload=compressor.compress(b'\x01\x02\x03'*100)+compressor.flush()
    return packet(0xae,struct.pack('<BB12sBBbbB8s8sH',0,index,name,4,passes,25,30,0,b'\0'*8,b'\0'*8,0x8000|len(payload))+payload)


def cal_packet(index=6, flags=3):
    # Synthetic codes and Lab values; not actual hardware calibration.
    return packet(0xb0,struct.pack('<BBBB',0,index,flags,24)+b''.join(struct.pack('<Hhhh',i,2000+i*300,0,0) for i in range(24)))


def config(*packets):
    return NS(displays=[NS(color_scheme=4,pixel_width=800,pixel_height=480,instance_number=0)],length_prefixed_packets=list(packets),display_modes=[])


def test_recover_compressed_mode_without_library_advertisement():
    m,c=resolve(config(mode_packet(),cal_packet()))
    assert (m.mode_index,m.passes,m.source,m.temp_min_c)==(6,3,'named-config',25)
    assert len(c.entries)==24


def test_attempt_unadvertised_mode_from_unique_calibration():
    m,c=resolve(config(cal_packet(9)))
    assert (m.mode_index,m.passes,m.source)==(9,3,'calibration-inferred')
    assert m.mode_index==c.index


@pytest.mark.parametrize('cfg',[
    config(),config(mode_packet()),config(cal_packet(5),cal_packet(6)),
    config(mode_packet(name=b'fast'),cal_packet()),config(mode_packet(passes=1),cal_packet()),
    config(cal_packet(flags=7)),config(cal_packet(0)),
])
def test_missing_or_conflicting_mapping_not_guessed(cfg):
    with pytest.raises(ValueError):resolve(cfg)


def test_truncated_or_corrupt_compressed_body():
    p=mode_packet()
    with pytest.raises(ValueError):mode_header(p.body[:-1])
    with pytest.raises(ValueError):mode_header(p.body[:37]+b'\xff'*(len(p.body)-37))


def test_pack_three_native_nibble_planes(monkeypatch):
    import numpy as np
    m,c=resolve(config(cal_packet()))
    # Set unused bits in all packed codes; physical planes must be identical.
    from dataclasses import replace
    c=replace(c,entries=tuple((code|0x8200,l,a,b) for code,l,a,b in c.entries))
    # Test the call contract with a simple independent packing double.
    enc=types.ModuleType('opendisplay.encoding.images');calls=[]
    def encode(im,*,bwgbry_mapping,half_planes):
        assert bwgbry_mapping is False and half_planes is False
        a=np.asarray(im); calls.append(a.copy())
        return ((a[:,::2]<<4)|a[:,1::2]).tobytes()
    enc.encode_4bpp=encode;monkeypatch.setitem(sys.modules,'opendisplay.encoding.images',enc)
    a=np.tile(np.array([5,14],dtype=np.uint8),(480,400))
    frames=pack_frames(a,c,m.color_scheme);size=800*480//2
    assert len(frames)==size*3
    assert frames[0]==0x56 and frames[size]==0x01 and frames[size*2]==0x00
    assert len(calls)==3
    with pytest.raises(ValueError):pack_frames(a+24,c,m.color_scheme)


def test_media_relative_lightness_and_full_uint16_codes():
    # Regression: signed centi-Lab may exceed 100 relative to paper white;
    # unused pass bits are not an error and must not affect the first 3 passes.
    raw=[(0x8000 | (5<<6) | (3<<3) | i, 10250+i, -1200, 900) for i in range(8)]
    raw += [(0x0200 | i, 1000+i*200, 300, -400) for i in range(16)]
    body=struct.pack('<BBBB',0,6,0x0b,24)+b''.join(struct.pack('<Hhhh',*entry) for entry in raw)+struct.pack('<hhh',7000,100,200)
    m,c=resolve(config(mode_packet(),packet(0xb0,body)))
    assert m.passes==3 and c.entries==tuple(raw)
    assert c.entries[0][1]==10250
    assert tuple((c.entries[0][0]>>(3*p))&7 for p in range(3))==(0,3,5)


def test_calibration_aliases_preserved_in_entry_order():
    raw=[(0x8001 if i%2 else 1, 2000+i*100, 0, 0) for i in range(24)]
    body=struct.pack('<BBBB',0,6,3,24)+b''.join(struct.pack('<Hhhh',*entry) for entry in raw)
    _,c=resolve(config(mode_packet(),packet(0xb0,body)))
    assert c.entries==tuple(raw)


def test_truncated_white_point_still_rejected():
    p=cal_packet(flags=0x0b)
    with pytest.raises(ValueError,match='Truncated Colour24 calibration white point'):
        resolve(config(mode_packet(),p))


def test_diagnostic_snapshot_has_only_display_packets():
    from studio_under_test.colour24 import diagnostic_snapshot
    cfg=config(mode_packet(),cal_packet(),packet(0x20,b'not-exported'),packet(0x99,b'secret'))
    cfg.encryption_key='secret';cfg.address='secret'
    data=diagnostic_snapshot(cfg)
    assert data['displays'][0]['color_scheme']==4
    assert [p['type'] for p in data['display_packets']]==['0xae','0xb0']
    assert data['display_packets'][0]['mode']['name']=='colour24'
    assert data['display_packets'][1]['calibration']['count']==24
    assert bytes.fromhex(data['display_packets'][0]['hex'])==cfg.length_prefixed_packets[0].body
    assert 'secret' not in repr(data)


def test_diagnostic_snapshot_bounds_and_parser_error():
    from studio_under_test.colour24 import diagnostic_snapshot
    cfg=config(packet(0xae,b'x'),packet(0xb1,b'x'*4097),*[packet(0xb1,b'x') for _ in range(25)])
    data=diagnostic_snapshot(cfg)
    assert 'parse_error' in data['display_packets'][0]
    assert data['display_packets'][1]['truncated']
    assert len(data['display_packets'][1]['hex'])==8192
    assert data['omitted_packets']==3


def captured_readback():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).parent/'fixtures'/'spectra6-panel35-fw340.json').read_text())


def incomplete_panel35():
    return NS(displays=[NS(instance_number=0,panel_ic_type=35,pixel_width=800,pixel_height=480,color_scheme=0,rotation=0,rotation_enum=0,ppi=128)],length_prefixed_packets=[],display_modes=[],display_panels=[])


def test_captured_panel35_readback_exact_mapping():
    from studio_under_test.colour24 import validate_readback, imported_config
    raw=captured_readback();live=incomplete_panel35()
    profile=validate_readback(raw,live)
    assert len(profile['display_packets'])==2
    assert profile['mode_index']==9
    assert (profile['temperature_min'],profile['temperature_max'],profile['temperature_policy'])==(25,30,1)
    cfg=imported_config(profile,live,raw['firmware']);mode,cal=resolve(cfg)
    assert (mode.mode_index,mode.passes,mode.color_scheme)==(9,3,4)
    assert (cal.flags,len(cal.entries),cal.entries[0],cal.entries[-1])==(3,24,(33,10243,-147,425),(304,5115,602,-2179))
    assert live.displays[0].color_scheme==0 and live.length_prefixed_packets==[]
    assert tuple((cal.entries[0][0]>>(3*p))&7 for p in range(3))==(1,4,0)


def test_readback_refuses_wrong_panel_or_firmware_and_conflicting_live_packet():
    from studio_under_test.colour24 import validate_readback, imported_config
    raw=captured_readback();live=incomplete_panel35();profile=validate_readback(raw,live)
    with pytest.raises(ValueError,match='Firmware changed'): imported_config(profile,live,dict(major=3,minor=5,patch=0))
    live.displays[0].panel_ic_type=36
    with pytest.raises(ValueError,match='does not match'): imported_config(profile,live,raw['firmware'])
    live.displays[0].panel_ic_type=35
    live.length_prefixed_packets=[cal_packet(9)]
    with pytest.raises(ValueError,match='conflicts'):imported_config(profile,live,raw['firmware'])


def test_readback_rejects_bad_lengths_and_unknown_mode():
    from studio_under_test.colour24 import validate_readback
    raw=captured_readback();live=incomplete_panel35();raw['display_packets'][-2]['length']-=1
    with pytest.raises(ValueError,match='length mismatch'):validate_readback(raw,live)
    raw=captured_readback();raw['display_packets'].pop(6)
    with pytest.raises(ValueError,match='named Colour24'):validate_readback(raw,live)
    raw=captured_readback();raw['unparsed_tail_size']=1
    with pytest.raises(ValueError,match='no unparsed tail'):validate_readback(raw,live)


def test_captured_calibration_all_24_indices_three_frames(monkeypatch):
    from studio_under_test.colour24 import validate_readback, imported_config
    import numpy as np
    raw=captured_readback();live=incomplete_panel35();mode,cal=resolve(imported_config(validate_readback(raw,live),live))
    enc=types.ModuleType('opendisplay.encoding.images')
    def encode(im,*,bwgbry_mapping,half_planes):
        assert bwgbry_mapping is False and half_planes is False
        a=np.asarray(im);return ((a[:,::2]<<4)|a[:,1::2]).tobytes()
    enc.encode_4bpp=encode;monkeypatch.setitem(sys.modules,'opendisplay.encoding.images',enc)
    indices=(np.arange(800*480,dtype=np.int32)%24).reshape(480,800)
    frames=pack_frames(indices,cal,mode.color_scheme)
    # Independent reference reads original packed little-endian uint16 values directly.
    b=bytes.fromhex(raw['display_packets'][-2]['hex']);codes=[int.from_bytes(b[4+i*8:6+i*8],'little') for i in range(24)]
    expected=bytearray()
    for p in range(3):
        for i in range(0,800*480,2):
            expected.append((((codes[i%24]>>(3*p))&7)<<4)|((codes[(i+1)%24]>>(3*p))&7))
    assert len(frames)==576000 and frames==bytes(expected)
