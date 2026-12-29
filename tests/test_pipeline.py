from dataclasses import asdict
import io
import base64
import sys
import types
from enum import Enum, IntEnum
from PIL import Image
import pytest
from studio_under_test.pipeline import Settings, decode64, load_image, validate_palette, prepare, swatches, checked_kwargs, PRESETS


def test_baseline():
    s=Settings.parse(PRESETS['baseline'])
    assert (s.mode,s.dither,s.fit,s.tone,s.dbs)==('full','floyd-steinberg','contain',0,False)

@pytest.mark.parametrize('bad',[{'mode':'fast'}, {'exposure':float('nan')}, {'rotation':True}, {'tone':-1}, {'dbs':'true'}, {'unknown':0}, {'mode':'colour24','dbs':True}, {'mode':'colour24','palette':'X'}, {'mode':'colour24','gamut':.5}, {'mode':'colour24','measured':False}, {'palette':'x','measured':False}])
def test_invalid(bad):
    with pytest.raises(ValueError): Settings.parse(bad)

def test_presets():
    for raw in PRESETS.values(): Settings.parse(raw)

def test_image_and_swatches():
    raw=swatches(800,480)
    im=load_image(decode64(base64.b64encode(raw).decode()))
    assert im.size==(800,480)
    assert [im.getpixel((x,y)) for y in (120,360) for x in (100,400,700)]==[(0,0,0),(255,255,255),(255,255,0),(255,0,0),(0,0,255),(0,255,0)]
    with pytest.raises(ValueError): decode64('!!!')
    with pytest.raises(ValueError): decode64('')
    with pytest.raises(ValueError): decode64('A'*(8*1024*1024))
    with pytest.raises(Exception): load_image(b'not an image')

def test_palette_order_and_validation():
    rgb=[[15,14,13],[230,231,232],[230,215,5],[200,40,30],[20,35,160],[25,140,35]]
    assert validate_palette(rgb)==rgb
    with pytest.raises(ValueError): validate_palette([rgb[1],rgb[0],*rgb[2:]])
    with pytest.raises(ValueError): validate_palette([[0,0,0]]*6)
    with pytest.raises(ValueError): validate_palette(rgb[:5])

def fake_library(monkeypatch):
    od=types.ModuleType('opendisplay')
    od.DitherMode=Enum('DitherMode',{'FLOYD_STEINBERG':'floyd_steinberg','STUCKI':'stucki'})
    od.FitMode=IntEnum('FitMode',{'CONTAIN':0,'COVER':1})
    od.Rotation=IntEnum('Rotation',{'ROTATE_0':0,'ROTATE_90':90})
    calls=[]
    def prepare_image(im,config,**kw):
        calls.append(('full',kw)); return (b'raw',b'zip',im.convert('RGB'))
    def prepare_drive_mode(im,config,mode,**kw):
        calls.append((mode,kw)); return types.SimpleNamespace(frames=b'three passes',processed=im.convert('RGB'))
    def preview_image(im,config,rotate): return im
    od.prepare_image=prepare_image; od.prepare_drive_mode=prepare_drive_mode; od.preview_image=preview_image
    monkeypatch.setitem(sys.modules,'opendisplay',od)
    return od,calls


def test_full_prepared_not_redithered(monkeypatch):
    od,calls=fake_library(monkeypatch)
    result,prepared=prepare(swatches(30,20),object(),Settings.parse({'dbs':True,'tone':.3}),None)
    assert prepared[:2]==(b'raw',b'zip')
    assert calls[0][1]['dither_mode'].value=='floyd_steinberg'
    assert calls[0][1]['dbs'] is True and calls[0][1]['tone']==.3
    assert len(result['sha256'])==64
    assert Image.open(io.BytesIO(base64.b64decode(result['preview']))).size==(30,20)

def test_multipass_returns_frames(monkeypatch):
    od,calls=fake_library(monkeypatch)
    _,prepared=prepare(swatches(30,20),object(),Settings.parse({'mode':'colour24','exposure':1.1}),None)
    assert prepared.frames==b'three passes' and calls[0][0]=='colour24'
    assert calls[0][1]['exposure']==1.1
    del od.prepare_drive_mode
    with pytest.raises(RuntimeError,match='multipass'): prepare(swatches(30,20),object(),Settings(mode='colour24'))

def test_unsupported_control_fails():
    def old_api(image): pass
    with pytest.raises(RuntimeError,match='dbs'): checked_kwargs(old_api,{'dbs':True})


def test_831_multipass_adapter(monkeypatch):
    from studio_under_test.pipeline import LegacyDriveFrames
    od,calls=fake_library(monkeypatch)
    od.__version__='8.3.1'
    del od.prepare_drive_mode
    module=types.ModuleType('opendisplay.device.imaging')
    def prepare_multipass(im,config,mode,*,dither_mode,fit,rotate):
        calls.append((mode.name,dither_mode.value))
        return b'encoded passes',im.convert('RGB')
    module.prepare_multipass=prepare_multipass
    monkeypatch.setitem(sys.modules,'opendisplay.device.imaging',module)
    mode=types.SimpleNamespace(name='colour24',instance_number=0,passes=3)
    cfg=types.SimpleNamespace(displays=[types.SimpleNamespace(instance_number=0)],display_modes=[mode])
    result,prepared=prepare(swatches(30,20),cfg,Settings(mode='colour24'))
    assert isinstance(prepared,LegacyDriveFrames)
    assert prepared.mode is mode and prepared.frames==b'encoded passes'
    assert calls==[('colour24','floyd_steinberg')] and result['preview']
    mode.passes=1
    with pytest.raises(RuntimeError,match='legacy non-Spectra encoder'): prepare(swatches(30,20),cfg,Settings(mode='colour24'))
