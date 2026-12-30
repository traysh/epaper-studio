import base64,copy,hashlib,io,json,os,shutil,subprocess,sys,types
from pathlib import Path
import numpy as np
import pytest
from PIL import Image
from studio_under_test.colour24 import validate_readback,imported_config,resolve,signature
from studio_under_test.recipe24 import profile,indices,appearance,compare_previews
from studio_under_test.pipeline import Settings,prepare
from studio_under_test.external import parse_external,prepare_external_original
from studio_under_test.quality import correct_calibration
from test_colour24 import captured_readback,incomplete_panel35

ROOT=Path(__file__).resolve().parents[1]

def cfg():
    raw=captured_readback();live=incomplete_panel35()
    return imported_config(validate_readback(raw,live),live,raw['firmware'])

def recipe_settings(p,**kw):
    return Settings.parse(dict(mode='colour24',dither='none',engine='colour24-recipe',recipe_token=p['token'],**kw))

def png(array):
    b=io.BytesIO();Image.fromarray(array).save(b,format='PNG');return b.getvalue()

def marker():
    a=np.zeros((480,800,3),dtype=np.uint8);a[:,:,0]=1;a[:,:,2]=np.arange(800*480).reshape(480,800)%24;return a

def encoder_double(monkeypatch):
    enc=types.ModuleType('opendisplay.encoding.images')
    def encode(im,*,bwgbry_mapping,half_planes):
        assert not bwgbry_mapping and not half_planes
        a=np.asarray(im);return ((a[:,::2]<<4)|a[:,1::2]).tobytes()
    enc.encode_4bpp=encode;monkeypatch.setitem(sys.modules,'opendisplay.encoding.images',enc)


def test_profile_from_real_capture_and_frozen_fixture():
    p=profile(cfg())
    assert p==json.loads((ROOT/'tests/fixtures/recipe24-profile.json').read_text())
    assert len(set(c['color'] for c in p['palette']))==24
    assert p['temperature_min']==25 and p['temperature_max']==30


def test_profile_custom_is_bound_to_signature_and_appearance():
    c=cfg();p=profile(c);rgb=[list(bytes.fromhex(x['color'][1:])) for x in p['palette']];rgb[0][0]-=1
    custom={'signature':signature(c),'rgb':rgb};q=profile(c,custom)
    assert q['token']!=p['token'] and q['signature']==p['signature']
    with pytest.raises(ValueError,match='no longer matches'):profile(c,{**custom,'signature':'bad'})
    rgb[0]=rgb[1]
    with pytest.raises(ValueError,match='duplicate'):profile(c,custom)


@pytest.mark.parametrize('bad',[{'recipe_token':'bad'},{'dither':'floyd-steinberg'},{'rotation':90},{'exposure':1.2},{'mode':'full'},{'palette':'bad'},{'dbs':True},{'fit':'stretch'}])
def test_neutral_recipe_settings_only(bad):
    base=dict(mode='colour24',dither='none',engine='colour24-recipe',recipe_token='a'*64)
    with pytest.raises(ValueError):Settings.parse(base|bad)


@pytest.mark.parametrize('mutate',[lambda a:a.__setitem__((0,0,0),0),lambda a:a.__setitem__((0,0,1),1),lambda a:a.__setitem__((0,0,2),24),lambda a:a.__setitem__((0,0,3),0)])
def test_recipe_rejects_non_tokens(mutate):
    a=np.concatenate([marker(),np.full((480,800,1),255,dtype=np.uint8)],axis=2);mutate(a)
    with pytest.raises(ValueError,match='Invalid Colour24 recipe'):indices(png(a))


def test_wrong_size_format_and_stale_calibration(monkeypatch):
    c=cfg();p=profile(c);data=png(marker());encoder_double(monkeypatch)
    with pytest.raises(ValueError,match='exact unrotated'):indices(png(marker()[:24]))
    with pytest.raises(ValueError,match='calibration changed'):prepare(data,c,recipe_settings({**p,'token':'a'*64}))
    c.displays[0].rotation_enum=90
    with pytest.raises(ValueError,match='unrotated'):profile(c)


def test_all_three_frames_match_independent_capture_mapping(monkeypatch):
    encoder_double(monkeypatch);c=cfg();p=profile(c);data=png(marker());r,f=prepare(data,c,recipe_settings(p));idx=indices(data)
    # independent extraction of original wire calibration values
    raw=captured_readback();packet=bytes.fromhex(raw['display_packets'][-2]['hex']);codes=np.array([int.from_bytes(packet[4+i*8:6+i*8],'little') for i in range(24)],dtype=np.uint16)
    expected=[]
    for i in range(3):
        v=((codes[idx]>>(3*i))&7).astype(np.uint8)
        expected.append(((v[:,::2]<<4)|v[:,1::2]).tobytes())
    assert f.frames==b''.join(expected) and len(f.frames)==576000 and f.mode.mode_index==9
    assert r['frame_sha256']==hashlib.sha256(f.frames).hexdigest()
    assert Image.open(io.BytesIO(base64.b64decode(r['preview']))).tobytes()==appearance(idx,p['palette']).tobytes()


def test_original_epdoptimize_24_cross_language(tmp_path,monkeypatch):
    if not shutil.which('node'):pytest.skip('Node required')
    subprocess.run(['node','--test','--test-name-pattern=Colour24 full resolution vector',str(ROOT/'tests/test_epd_engine.mjs')],cwd=ROOT,env={**os.environ,'EPD_RECIPE_VECTOR_DIR':str(tmp_path)},check=True,capture_output=True,timeout=45)
    meta=json.loads((tmp_path/'metadata.json').read_text());data=(tmp_path/'device.png').read_bytes();ref=(tmp_path/'reference.png').read_bytes();preview=(tmp_path/'preview.png').read_bytes()
    c=cfg();p=profile(c);s=recipe_settings(p)
    encoder_double(monkeypatch);r,f=prepare(data,c,s)
    assert len(f.frames)==576000 and meta['palette']==p['palette']
    assert Image.open(io.BytesIO(preview)).convert('RGB').tobytes()==Image.open(io.BytesIO(base64.b64decode(r['preview']))).tobytes()
    ext=parse_external({'source':base64.b64encode(ref).decode(),'metadata':meta},s,r['frame_sha256'])
    _,sha,estimate=prepare_external_original(ext,data)
    assert sha==hashlib.sha256(ref).hexdigest() and estimate==r['preview']
    scores=compare_previews(ref,[preview,preview]);assert scores[0]==scores[1] and scores[0]['mean_delta_e76_blur2']>=0
    for change in (lambda m:m.update(recipe_token='b'*64),lambda m:m['palette'][0].update(deviceColor='#000000'),lambda m:m['palette'].reverse()):
        bad=copy.deepcopy(meta);change(bad)
        with pytest.raises(ValueError):parse_external({'source':base64.b64encode(ref).decode(),'metadata':bad},s,r['frame_sha256'])


def test_reference_correction_global_and_flat_field():
    rgb=[list(bytes.fromhex(x['color'][1:])) for x in profile(cfg())['palette']]
    result=correct_calibration(rgb,{'neutral':[[128,128,128]],'target':[128,128,128]});assert result['rgb']==rgb and result['clipped_channels']==0
    a=correct_calibration(rgb,{'neutral':[[100,128,160]],'target':[128,128,128]});assert a['rgb'][1][0]>rgb[1][0] and a['rgb'][1][2]<rgb[1][2]
    b=correct_calibration(rgb,{'neutral':[[128,128,128]]*23+[[100,128,160]],'target':[128,128,128]});assert b['rgb'][:23]==rgb[:23] and b['rgb'][23]!=rgb[23]

@pytest.mark.parametrize('correction',[{'neutral':[],'target':[128]*3},{'neutral':[[0]*3],'target':[128]*3},{'neutral':[[128]*3],'target':[128,127,128]},{'neutral':[[16]*3],'target':[250]*3}])
def test_reference_correction_rejects_bad_reference(correction):
    rgb=[list(bytes.fromhex(x['color'][1:])) for x in profile(cfg())['palette']]
    with pytest.raises(ValueError):correct_calibration(rgb,correction)


def test_spatial_mixture_chart_coverage_and_no_new_states():
    from studio_under_test.recipe24 import mixture_chart,mixture_measurements
    pairs=[[0,1],[0,9],[0,17],[0,20],[1,3],[1,17],[3,4],[5,20]]
    data=base64.b64decode(mixture_chart(pairs));idx=indices(data)
    for i,(a,b) in enumerate(pairs):
        for k in range(1,4):
            patch=i*3+k-1;row,col=divmod(patch,6)
            # Select an interior even-aligned 100x100 crop; exact periodic coverage.
            y=row*120+10;x=(col*800//6+12)//2*2
            crop=idx[y:y+100,x:x+100]
            assert set(np.unique(crop))=={a,b} and np.mean(crop==b)==k/4
    p=profile(cfg())
    pred=mixture_measurements(p['palette'],pairs,[[128]*3]*24)
    measured=[v['predicted_rgb'] for v in pred]
    result=mixture_measurements(p['palette'],pairs,measured)
    assert len(result)==24 and all(v['delta_e76']==0 for v in result)
    with pytest.raises(ValueError):mixture_chart([[0,24]]*8)
    with pytest.raises(ValueError):mixture_chart([[1,1]]*8)
