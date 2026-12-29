import base64,io,os,json
from pathlib import Path
import numpy as np
import pytest
from PIL import Image,ImageOps
from studio_under_test.assets import Assets
from studio_under_test.quality import d50_to_d65,adaptive_settings,nearest_palette,NOMINAL
from studio_under_test.pipeline import Settings,load_image,native_indices,original_preview,validate_palette24
from studio_under_test.colour24 import chart_indices,signature


def test_asset_exact_roundtrip_and_permissions(tmp_path):
    a=Assets(tmp_path/'private');ref=a.put(b'abc');assert a.read(ref)==b'abc'
    assert a.put('YWJj')==ref and len(list(a.path.iterdir()))==1
    assert os.stat(a.path/ref['sha256']).st_mode & 0o777==0o600
    with pytest.raises(ValueError):a.read({'sha256':'../secret','size':3})
    (a.path/ref['sha256']).write_bytes(b'bad')
    with pytest.raises(OSError,match='damaged'):a.read(ref)


def test_gc_does_not_remove_shared_or_unrecognized_files(tmp_path):
    a=Assets(tmp_path);r=a.put(b'one');s=a.put(b'two');(tmp_path/'keep.txt').write_text('unrelated')
    a.collect([{'id':'x','source':r},{'id':'y','preview':r}])
    assert (tmp_path/r['sha256']).exists() and not (tmp_path/s['sha256']).exists() and (tmp_path/'keep.txt').exists()


def test_hydrate_only_requested_assets(tmp_path):
    a=Assets(tmp_path);record=a.compact({'source':b'large source','preview':b'preview','colour24_cached_config':{'x':1}})
    (tmp_path/record['source']['sha256']).unlink()
    assert a.hydrate(record,('preview','colour24_cached_config'))=={'preview':base64.b64encode(b'preview').decode(),'colour24_cached_config':{'x':1}}


@pytest.mark.parametrize('format,mode',[('JPEG','RGB'),('PNG','RGB'),('PNG','RGBA'),('WEBP','RGB')])
def test_large_image_predecode_bound(format,mode):
    im=Image.new(mode,(3000,2100),(42,122,200,120) if mode=='RGBA' else (42,122,200));b=io.BytesIO();im.save(b,format=format)
    small=load_image(b.getvalue());assert max(small.size)<=2400
    full=load_image(b.getvalue(),None);assert full.size==(3000,2100)
    thumb=Image.open(io.BytesIO(base64.b64decode(original_preview(small))));assert thumb.format=='JPEG' and max(thumb.size)<=1000


def test_exif_orientation_preserved_after_decoder_reduction():
    im=Image.new('RGB',(3000,1500),'red');exif=im.getexif();exif[274]=6
    b=io.BytesIO();im.save(b,format='JPEG',exif=exif)
    s=load_image(b.getvalue());assert s.height>s.width and s.getexif().get(274) is None
    assert load_image(b.getvalue(),None).size==(1500,3000)


def test_small_reference_pixels_are_unchanged():
    im=Image.fromarray(np.arange(600,dtype=np.uint8).reshape(10,20,3));b=io.BytesIO();im.save(b,format='PNG');assert np.array_equal(np.asarray(load_image(b.getvalue())),np.asarray(im))


def test_native_png_exact_ink_order_and_no_approximation():
    im=Image.fromarray(np.asarray(NOMINAL,dtype=np.uint8).reshape(2,3,3));assert native_indices(im,3,2).tolist()==[[0,1,2],[3,4,5]]
    with pytest.raises(ValueError,match='dimensions'):native_indices(im,2,3)
    im.putpixel((0,0),(1,0,0))
    with pytest.raises(ValueError,match='non-native'):native_indices(im,3,2)
    alpha=Image.new('RGBA',(3,2),(0,0,0,128))
    with pytest.raises(ValueError,match='transparency'):native_indices(alpha,3,2)


@pytest.mark.parametrize('lab',[(100,0,0),(102.43,0,0),(0,0,0),(50,0,0)])
def test_adaptation_preserves_relative_neutral_and_above_white(lab):
    assert d50_to_d65(lab)==pytest.approx(lab,abs=1e-8)


def test_bradford_known_lab_value():
    # D50 Lab for sRGB red, Bradford-adapted back to D65 red.
    assert d50_to_d65((54.2917,80.8125,69.8851))==pytest.approx((53.24,80.09,67.20),abs=.08)


def test_adaptive_is_opt_in_deterministic_and_preserves_explicit_knobs():
    im=Image.fromarray(np.tile(np.arange(128,dtype=np.uint8)[None,:,None],(128,1,3)))
    s=Settings(engine='adaptive',shadows=.4,dither='burkes',fit='cover')
    r=adaptive_settings(im,s)
    assert r==adaptive_settings(im,s) and r.shadows==.4 and r.dither=='burkes' and r.fit=='cover'
    assert r.exposure>=1 and Settings().exposure==1
    assert adaptive_settings(Image.new('RGB',(10,10),'red'),s)==s


def test_auto_palette_no_extrapolation_or_cross_device():
    base={'device_id':'d','mode':'full','temperature_kind':'device','temperature_entity':'sensor.d','temperature':27}
    ps={'near':base,'wrong_sensor':dict(base,temperature=26,temperature_entity='sensor.room'),'wrong_device':dict(base,device_id='other',temperature=26),'wrong_mode':dict(base,mode='colour24',temperature=26)}
    assert nearest_palette(ps,'d','full',26,'device','sensor.d')[0]=='near'
    for t in (None,20,31,float('nan')):
        with pytest.raises(ValueError):nearest_palette(ps,'d','full',t,'device','sensor.d')


def test_24_chart_index_order_and_signature():
    a=chart_indices();assert a.shape==(480,800)
    assert [int(a[y,x]) for y in (60,180,300,420) for x in (65,200,330,465,600,730)]==list(range(24))
    from test_colour24 import captured_readback,incomplete_panel35
    from studio_under_test.colour24 import validate_readback,imported_config
    live=incomplete_panel35();raw=captured_readback();cfg=imported_config(validate_readback(raw,live),live,raw['firmware'])
    assert len(signature(cfg))==64 and signature(cfg)==signature(cfg)
    validate_palette24([[i*9,i*5,i*3] for i in range(24)])
    with pytest.raises(ValueError):validate_palette24([[0,0,0]]*24)


@pytest.mark.parametrize('raw',[{'mode':'full','palette24':'wrong'},{'engine':'native-png','rotation':90},{'engine':'native-png','exposure':1.2},{'mode':'colour24','engine':'adaptive'},{'engine':'colour24-chart'},{'mode':'colour24','engine':'colour24-chart','palette24':'x'},{'lab_model':'unknown'}])
def test_new_controls_fail_closed(raw):
    with pytest.raises(ValueError):Settings.parse(raw)


def test_legacy_backup_is_private_atomic_and_never_overwritten(tmp_path):
    p=tmp_path/'epaper_studio';p.write_bytes(b'old metadata')
    a=Assets(tmp_path/'assets');a.backup_legacy(p)
    backup=tmp_path/'epaper_studio.pre-v0.1.9'
    assert backup.read_bytes()==b'old metadata'
    assert backup.stat().st_mode & 0o777==0o600
    p.write_bytes(b'new metadata');a.backup_legacy(p)
    assert backup.read_bytes()==b'old metadata'
    assert not list(tmp_path.glob('.epaper-backup-*'))


def test_orphan_staging_budget(monkeypatch,tmp_path):
    from studio_under_test import assets
    monkeypatch.setattr(assets,'MAX_DISK',2)
    monkeypatch.setattr(assets,'MAX_BLOB',3)
    a=Assets(tmp_path)
    for i in range(len(assets.FIELDS)+0):a.put(bytes([i,0,1]))
    with pytest.raises(OSError,match='staging budget'):a.put(b'xyz')
    a.collect([]);assert a.put(b'xyz')


def test_preview_metrics_identical_and_worse_colors():
    from studio_under_test.quality import preview_metrics
    reference=Image.new('RGB',(16,16),(40,120,190))
    assert preview_metrics(reference,reference)=={'mean_delta_e76_blur2':0.,'p95_delta_e76_blur2':0.,'linear_luma_mae':0.}
    near=preview_metrics(reference,Image.new('RGB',reference.size,(42,121,188)))
    far=preview_metrics(reference,Image.new('RGB',reference.size,(200,30,30)))
    assert 0<near['mean_delta_e76_blur2']<far['mean_delta_e76_blur2']
    with pytest.raises(ValueError,match='aligned'):preview_metrics(reference,Image.new('RGB',(1,1)))


def test_preview_metrics_accepts_indexed_upstream_preview():
    from studio_under_test.quality import preview_metrics
    reference=Image.new('RGB',(16,16),(40,120,190))
    indexed=reference.quantize(colors=6)
    assert preview_metrics(reference,indexed)['mean_delta_e76_blur2']==0
