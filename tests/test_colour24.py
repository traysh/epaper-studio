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
