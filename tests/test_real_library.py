"""Offline rendering with real HA-pinned wheel. Required in CI, optional locally."""
import base64
import io
import os
from types import SimpleNamespace
import pytest
from PIL import Image
from studio_under_test.pipeline import ALGORITHMS, Settings, prepare, swatches


def test_real_831_baseline_and_algorithms():
    if os.environ.get('REQUIRE_OPENDISPLAY') == '1':
        import opendisplay as od
    else:
        od=pytest.importorskip('opendisplay')
    assert od.__version__=='8.3.1'
    d=SimpleNamespace(pixel_width=80,pixel_height=48,rotation_enum=od.Rotation.ROTATE_0,color_scheme=4,instance_number=0,panel_ic_type=35,ppi=127)
    cfg=SimpleNamespace(displays=[d],display_panels=[])
    im=Image.new('RGB',(80,48),(121,167,185))
    b=io.BytesIO();im.save(b,format='PNG');data=b.getvalue()
    for name in ALGORITHMS:
        result,prepared=prepare(data,cfg,Settings(dither=name))
        assert len(prepared[0])==80*48//2
        assert Image.open(io.BytesIO(base64.b64decode(result['preview']))).size==(80,48)
    # Native baseline exact bytes, independent of Studio's options translation.
    expected=od.prepare_image(im,config=cfg,dither_mode=od.DitherMode('floyd_steinberg'),fit=od.FitMode.CONTAIN,rotate=od.Rotation.ROTATE_0)
    _,actual=prepare(data,cfg,Settings())
    assert actual[0]==expected[0]
    rgb=[[15,14,13],[230,231,232],[230,215,5],[200,40,30],[20,35,160],[25,140,35]]
    _,custom=prepare(swatches(80,48),cfg,Settings(dither='none',palette='test'),rgb)
    assert len(custom[0])==80*48//2
    assert list(custom[2].getdata())[0]==0


def test_real_831_offline_spectra_profile():
    if os.environ.get('REQUIRE_OPENDISPLAY') == '1':
        import opendisplay as od
    else:
        od=pytest.importorskip('opendisplay')
    from studio_under_test.pipeline import offline_spectra_config
    cfg=offline_spectra_config()
    result,prepared=prepare(swatches(80,48),cfg,Settings())
    assert Image.open(io.BytesIO(base64.b64decode(result['preview']))).size==(800,480)
    assert len(prepared[0])==800*480//2


def test_real_831_colour24_bridge():
    if os.environ.get('REQUIRE_OPENDISPLAY') == '1':
        import opendisplay as od
    else:
        od=pytest.importorskip('opendisplay')
    import struct
    from test_colour24 import config,cal_packet,mode_packet,packet
    raw=bytearray(cal_packet().body)
    struct.pack_into('<Hhhh',raw,4,0x8000,10250,0,0)
    cfg=config(mode_packet(),packet(0xb0,bytes(raw)))
    cfg.displays[0].rotation_enum=od.Rotation.ROTATE_0
    cfg.displays[0].panel_ic_type=35
    cfg.displays[0].ppi=127
    cfg.display_panels=[]
    result,prepared=prepare(swatches(80,48),cfg,Settings(mode='colour24',dither='none'))
    assert result['colour24_mode_index']==6
    assert len(prepared.frames)==800*480//2*3
    assert Image.open(io.BytesIO(base64.b64decode(result['preview']))).size==(800,480)


def test_real_831_captured_panel35_profile():
    if os.environ.get('REQUIRE_OPENDISPLAY') == '1':
        import opendisplay as od
    else:
        od=pytest.importorskip('opendisplay')
    from test_colour24 import captured_readback,incomplete_panel35
    from studio_under_test.colour24 import validate_readback,imported_config
    raw=captured_readback();live=incomplete_panel35();live.displays[0].rotation_enum=od.Rotation.ROTATE_0
    cfg=imported_config(validate_readback(raw,live),live,raw['firmware'])
    result,prepared=prepare(swatches(80,48),cfg,Settings(mode='colour24',dither='floyd-steinberg'))
    assert result['colour24_mode_index']==9 and len(prepared.frames)==576000
    assert Image.open(io.BytesIO(base64.b64decode(result['preview']))).size==(800,480)


def test_real_831_native_png_wire_matches_ideal_palette_indices():
    od=pytest.importorskip('opendisplay') if os.environ.get('REQUIRE_OPENDISPLAY')!='1' else __import__('opendisplay')
    from studio_under_test.pipeline import offline_spectra_config
    cfg=offline_spectra_config();data=swatches(800,480)
    expected=od.prepare_image(Image.open(io.BytesIO(data)),config=cfg,dither_mode=od.DitherMode('none'),use_measured_palettes=False)
    result,actual=prepare(data,cfg,Settings(engine='native-png',dither='none'))
    assert actual[0]==expected[0]
    assert len(result['frame_sha256'])==64


def test_real_831_colour24_chart_relative_and_custom_palette():
    od=pytest.importorskip('opendisplay') if os.environ.get('REQUIRE_OPENDISPLAY')!='1' else __import__('opendisplay')
    from test_colour24 import captured_readback,incomplete_panel35
    from studio_under_test.colour24 import validate_readback,imported_config,resolve,pack_frames,chart_indices,signature
    raw=captured_readback();live=incomplete_panel35();live.displays[0].rotation_enum=od.Rotation.ROTATE_0
    cfg=imported_config(validate_readback(raw,live),live,raw['firmware']);mode,cal=resolve(cfg)
    data=swatches(80,48)
    _,chart=prepare(data,cfg,Settings(mode='colour24',dither='none',engine='colour24-chart'))
    assert chart.frames==pack_frames(chart_indices(),cal,mode.color_scheme)
    rel,frames=prepare(data,cfg,Settings(mode='colour24',lab_model='relative-d65'))
    assert len(frames.frames)==576000 and rel['colour24_palette_model']=='relative-D50-to-D65'
    rgb=[[i*9,i*5,i*3] for i in range(24)]
    r,f=prepare(data,cfg,Settings(mode='colour24',palette24='custom'),{'signature':signature(cfg),'rgb':rgb})
    assert r['colour24_palette_model']=='custom-measured-rgb' and len(f.frames)==576000


def test_real_831_comparison_metrics_with_indexed_preview():
    if os.environ.get('REQUIRE_OPENDISPLAY')=='1': __import__('opendisplay')
    else: pytest.importorskip('opendisplay')
    from studio_under_test.pipeline import offline_spectra_config
    result,frame=prepare(swatches(80,48),offline_spectra_config(),Settings(),score=True)
    assert result['metrics']['mean_delta_e76_blur2']>=0
    assert len(frame[0])==192000


def test_real_831_epdoptimize_png_matches_native_encoder(tmp_path):
    """The actual compiled EPDOptimize output must encode to identical wire bytes
    as the upstream native no-dither/ideal palette path. No BLE or mocks."""
    od=pytest.importorskip('opendisplay') if os.environ.get('REQUIRE_OPENDISPLAY')!='1' else __import__('opendisplay')
    import subprocess,shutil
    from pathlib import Path
    from studio_under_test.pipeline import offline_spectra_config
    if not shutil.which('node'):
        if os.environ.get('REQUIRE_OPENDISPLAY')=='1':pytest.fail('Node is required for the EPDOptimize wire-contract test')
        pytest.skip('Node required')
    root=Path(__file__).resolve().parents[1]
    subprocess.run(['node','--test','--test-name-pattern=full 800x480 output',str(root/'tests/test_epd_engine.mjs')],cwd=root,env={**os.environ,'EPD_VECTOR_DIR':str(tmp_path)},check=True,capture_output=True,timeout=30)
    data=(tmp_path/'device.png').read_bytes();cfg=offline_spectra_config()
    expected=od.prepare_image(Image.open(io.BytesIO(data)),config=cfg,dither_mode=od.DitherMode('none'),use_measured_palettes=False)
    result,actual=prepare(data,cfg,Settings(engine='native-png',dither='none'))
    assert len(actual[0])==192000 and actual[0]==expected[0]
    import hashlib
    assert result['frame_sha256']==hashlib.sha256(actual[0]).hexdigest()


def test_real_831_colour24_epd_recipe_wire_contract():
    od=pytest.importorskip('opendisplay') if os.environ.get('REQUIRE_OPENDISPLAY')!='1' else __import__('opendisplay')
    from test_recipe24 import cfg,marker,png,recipe_settings
    from studio_under_test.recipe24 import profile,indices
    from studio_under_test.colour24 import resolve,pack_frames
    c=cfg();c.displays[0].rotation_enum=od.Rotation.ROTATE_0
    p=profile(c);data=png(marker());r,actual=prepare(data,c,recipe_settings(p));mode,cal=resolve(c)
    assert actual.frames==pack_frames(indices(data),cal,mode.color_scheme) and len(actual.frames)==576000
    assert r['colour24_mode_index']==9


@pytest.mark.parametrize('actual,passes,accepted',[(6,1,True),(0,1,False),(6,3,False)])
def test_real_831_named_refresh_header_before_frames(actual,passes,accepted):
    """Use actual upstream builder and parser, simulated BLE only."""
    od=pytest.importorskip('opendisplay') if os.environ.get('REQUIRE_OPENDISPLAY')!='1' else __import__('opendisplay')
    assert od.__version__=='8.3.1'
    import asyncio,zlib
    from studio_under_test.transport_guard import guarded_drive_write
    from opendisplay.exceptions import DriveModeSubstitutedError,InvalidResponseError
    from studio_under_test.refresh import candidates
    from test_refresh import capture
    m=candidates(capture(),27)['faster_warm'].mode
    events=[];frame=b'\x11'*192000;stream=zlib.compress(frame,wbits=9)
    class Channel:
        async def write(self,data):
            if not events:
                assert data==bytes((0,0x85,6,od.RefreshMode.FULL.value,1,0,0))+len(frame).to_bytes(4,'little')
                events.append('start')
            else:
                assert data[:2]==b'\x00\x72';events.append('end')
        async def read(self,timeout):
            if events==['start']:
                events.append('ack');return bytes((0,0x85,actual,passes,27))
            assert events[-1]=='end';events.append('end_ack');return b'\x00\x72'
    class Uploader:
        supports_compression=True
        async def send_data_chunks(self,data,progress):
            assert data==stream and events==['start','ack'];events.append('frames');return False
        async def await_refresh_complete(self):events.append('refresh')
    async def run():
        if accepted:
            assert await guarded_drive_write(Uploader(),Channel(),m,frame,stream=stream,refresh=od.RefreshMode.FULL)==27
            assert events==['start','ack','frames','end','end_ack','refresh']
        else:
            with pytest.raises((DriveModeSubstitutedError,InvalidResponseError)):
                await guarded_drive_write(Uploader(),Channel(),m,frame,stream=stream,refresh=od.RefreshMode.FULL)
            assert events==['start','ack']
    asyncio.run(run())
