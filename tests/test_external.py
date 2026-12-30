import base64,copy,hashlib,io
import pytest
from PIL import Image
from studio_under_test.external import parse_external,prepare_external_original
from studio_under_test.pipeline import Settings,swatches,native_indices
from studio_under_test.assets import Assets

NATIVE=Settings(engine='native-png',dither='none')
HASH='a'*64

def sample():
    p=swatches(30,20)
    palette=[dict(name=n,color=c,deviceColor=c) for n,c in zip(['black','white','yellow','red','blue','green'],['#000000','#ffffff','#ffff00','#ff0000','#0000ff','#00ff00'])]
    meta={'version':'1.4.2','settings':dict(palette='ideal',preset='balanced',algorithm='preset',matching='preset',fit='cover',rotation=0,engine='auto',serpentine=True),'palette':palette,'effective_options':{},'width':30,'height':20}
    return p,dict(source=base64.b64encode(p).decode(),metadata=meta)

def test_provenance_roundtrip_and_private_assets(tmp_path):
    data,x=sample();ext=parse_external(x,NATIVE,HASH);thumb,sha,estimate=prepare_external_original(ext,data)
    assert sha==hashlib.sha256(data).hexdigest()
    assert Image.open(io.BytesIO(base64.b64decode(thumb))).format=='JPEG'
    assert Image.open(io.BytesIO(base64.b64decode(estimate))).tobytes()==Image.open(io.BytesIO(data)).convert('RGB').tobytes()
    store=Assets(tmp_path);rec=store.compact(dict(source=data,external_source=ext[0],external_render=ext[1],original=thumb))
    assert rec['source']==rec['external_source'];assert store.hydrate(rec,('source','external_source'))['external_source']==x['source']
    assert len(list(tmp_path.iterdir()))==2
    assert store.hydrate(rec,('original',)).get('external_source') is None

@pytest.mark.parametrize('bad',[None,'z'*64,'a'*63])
def test_external_requires_preview_hash(bad):
    _,x=sample()
    with pytest.raises(ValueError,match='Render'):parse_external(x,NATIVE,bad)

@pytest.mark.parametrize('s',[Settings(),Settings(engine='native-png',dither='none',palette='custom'),Settings(engine='native-png',dither='none',measured=False)])
def test_external_requires_neutral_png_encoding(s):
    _,x=sample()
    with pytest.raises(ValueError,match='neutral'):parse_external(x,s,HASH)

@pytest.mark.parametrize('change',[
    lambda m:m.update(version='1.0'),lambda m:m.update(width=5000),lambda m:m.update(height=True),lambda m:m.update(palette=[]),
    lambda m:m['palette'][0].update(deviceColor='#010000'),lambda m:m['palette'][0].update(color='red'),
    lambda m:m['palette'][0].update(color='#ffffff'),lambda m:m['settings'].update(rotation=45),
    lambda m:m['settings'].update(serpentine=1),lambda m:m['settings'].update(preset='unknown'),
    lambda m:m['effective_options'].update(x='x'*17000),lambda m:m['effective_options'].update(x=float('nan')),
])
def test_external_rejects_malformed_metadata(change):
    _,x=sample();change(x['metadata'])
    with pytest.raises(ValueError):parse_external(x,NATIVE,HASH)


def test_external_original_is_validated_and_dimension_mismatch_fails():
    data,x=sample();ext=parse_external(x,NATIVE,HASH)
    with pytest.raises(ValueError,match='dimensions'):prepare_external_original(ext,swatches(60,40))
    x['source']=base64.b64encode(b'not an image').decode();ext=parse_external(x,NATIVE,HASH)
    with pytest.raises(OSError):prepare_external_original(ext,data)


def test_epd_preview_native_indices_cross_language(tmp_path):
    # Generate output using the original ESM, then validate the exact uploaded
    # image using the Python encoder's six-ink contract. No dependency mocking.
    import os,subprocess,shutil
    from pathlib import Path
    if not shutil.which('node'):pytest.skip('Node required')
    env={**os.environ,'EPD_VECTOR_DIR':str(tmp_path)}
    root=Path(__file__).resolve().parents[1]
    subprocess.run(['node','--test','--test-name-pattern=full 800x480 output',str(root/'tests/test_epd_engine.mjs')],cwd=root,env=env,check=True,capture_output=True,timeout=30)
    import json,numpy as np
    m=json.loads((tmp_path/'metadata.json').read_text());nom=Image.open(tmp_path/'device.png');pre=Image.open(tmp_path/'preview.png')
    idx=native_indices(nom,800,480)
    assert idx.shape==(480,800) and set(np.unique(idx))==set(range(6))
    names=['black','white','yellow','red','blue','green'];rgb={p['name']:tuple(bytes.fromhex(p['color'][1:])) for p in m['palette']}
    table=np.array([rgb[n] for n in names],dtype=np.uint8)
    assert np.array_equal(table[idx],np.asarray(pre.convert('RGB')))
