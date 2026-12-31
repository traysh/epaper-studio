import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS
from dataclasses import replace
import pytest
from studio_under_test import refresh, pages
from test_pages import Studio, Store
from test_colour24 import packet


def capture():
    x=json.loads((Path(__file__).parent/'fixtures/spectra6-panel35-fw340.json').read_text())
    return NS(displays=[NS(panel_ic_type=35,pixel_width=800,pixel_height=480,instance_number=0,color_scheme=4)],
              length_prefixed_packets=[packet(int(p['type'],16),bytes.fromhex(p['hex'])) for p in x['display_packets']])


@pytest.mark.parametrize('temp,expected',[(None,{'full','fast'}),(14,{'full','fast'}),(15,{'full','fast','full_quick','faster_cool'}),(24,{'full','fast','full_quick','faster_cool'}),(24.5,{'full','fast','full_quick'}),(25,{'full','fast','full_quick','faster_warm'}),(30,{'full','fast','full_quick','faster_warm'}),(31,{'full','fast'}),(float('nan'),{'full','fast'})])
def test_real_capture_thermal_modes(temp,expected):
    found=refresh.candidates(capture(),temp)
    assert {k for k,v in found.items() if v.eligible}==expected
    assert 'partialcool' not in found and 'colour24' not in found


@pytest.mark.parametrize('change',['panel','scheme','rotation','duplicate','hold','rectangle','scrub','unknown_tail','calibration','truncated'])
def test_guards(change):
    cfg=capture(); d=cfg.displays[0]; p=next(x for x in cfg.length_prefixed_packets if b'faster_warm' in x.body)
    if change=='panel':d.panel_ic_type=99
    elif change=='scheme':d.color_scheme=8
    elif change=='rotation':d.rotation=1
    elif change=='duplicate':cfg.length_prefixed_packets.append(p)
    elif change=='hold':p.body+=b'\x10'
    elif change=='rectangle':p.body=p.body[:-3]+bytes((3,1,255))
    elif change=='scrub':p.body=p.body[:-1]+b'\0'
    elif change=='unknown_tail':p.body=p.body[:-4]+b'\x02\x01\x01\xff'
    elif change=='calibration':cfg.length_prefixed_packets.append(packet(0xb0,b'\0\x06\0\0'))
    elif change=='truncated':p.body=p.body[:40]
    assert 'faster_warm' not in refresh.candidates(cfg,27)


def test_auto_requires_approval_config_match_and_actual_mode():
    cfg=capture(); c=refresh.candidates(cfg,27); sig=c['full'].signature
    rows=[{'mode':'faster_warm','actual':'faster_warm','total_s':5,'signature':sig,'timing':{'transport':'guarded-zlib-v2'},'approved':False},
          {'mode':'full_quick','actual':'full_quick','total_s':12,'signature':sig,'timing':{'transport':'guarded-zlib-v2'},'approved':True},
          {'mode':'fast','actual':'full','total_s':1,'signature':sig,'timing':{'transport':'guarded-zlib-v2'},'approved':True}]
    assert refresh.choose('auto',cfg,27,rows).mode.name=='full_quick'
    rows[0]['approved']=True
    assert refresh.choose('auto',cfg,27,rows).mode.name=='faster_warm'
    assert refresh.choose('auto',cfg,23,rows).mode.name=='full_quick'
    cfg.length_prefixed_packets.append(packet(0xaf,b'new LUT'))
    assert refresh.choose('auto',cfg,27,rows) is None
    assert refresh.choose('partial',cfg,23,rows) is None
    assert refresh.choose('experimental',cfg,23).mode.name=='faster_cool'
    assert refresh.choose('experimental',cfg,31) is None


def test_frame_identity():
    frame=bytes(192000); h=hashlib.sha256(frame).hexdigest()
    assert refresh.validate_prepared((frame,b'zip',None),{'frame_sha256':h})==frame
    for p,r in [((b'bad',b'',None),{'frame_sha256':h}),((frame,b'',None),{'frame_sha256':'wrong'}),(frame,{'frame_sha256':h})]:
        with pytest.raises(ValueError):refresh.validate_prepared(p,r)


def recipe_text():
    return '# Test\n## Ingredients\n- flour\n## Instructions\n'+'\n'.join(f'{i+1}. Mix and stir until all ingredients are incorporated, then let the mixture rest.' for i in range(50))


def test_benchmark_and_strategy_lifecycle(tmp_path):
    async def run():
        studio=Studio(tmp_path); studio.cfg=capture();store=Store();p=pages.Pages(studio,store);await p.load()
        sig=refresh.candidates(studio.cfg,27)['fast'].signature
        async def send(dev,data,settings,**kw):
            studio.calls.append(kw)
            mode=kw.get('benchmark_mode') or ('faster_warm' if kw.get('refresh_strategy')=='experimental' else 'full')
            return {'status':'sent','refresh_requested':mode,'refresh_actual':mode,'refresh_signature':sig,'reported_panel_temperature':27,'frame_sha256':hashlib.sha256(data).hexdigest(),'timing':{'total_s':12.5,'transport':'guarded-zlib-v2'}}
        studio.send=send
        r=await p.create_recipe(recipe_text()); row=await p.benchmark('d',r,'faster_warm')
        assert len(studio.calls)==2 and not studio.calls[0].get('benchmark_mode') and studio.calls[1]['benchmark_mode']=='faster_warm'
        assert row['actual']=='faster_warm' and not row['approved'] and row['total_s']==12.5
        assert p.data['sessions']['d']['index']==1
        await p.approve_benchmark('d',row['id'],True)
        assert p.data['refresh_benchmarks']['d'][0]['approved']
        await p.command('d','strategy',strategy='experimental')
        await p.command('d','next'); assert studio.calls[-1]['refresh_strategy']=='experimental'
        await p.command('d','strategy',strategy='auto'); await p.command('d','next')
        assert studio.calls[-1]['approved_refresh'][0]['approved']
        await p.approve_benchmark('d',row['id'],False)
        assert not p.data['refresh_benchmarks']['d'][0]['approved']
        p2=pages.Pages(studio,store);await p2.load();assert len(p2.data['refresh_benchmarks']['d'])==1
        assert not p2.data['sessions']['d']['confirmed']
    asyncio.run(run())


def test_failed_benchmark_never_retries_or_approves(tmp_path):
    async def run():
        studio=Studio(tmp_path);studio.cfg=capture();p=pages.Pages(studio,Store());await p.load();r=await p.create_recipe(recipe_text())
        async def send(dev,data,settings,**kw):
            studio.calls.append(kw)
            if kw.get('benchmark_mode'):raise RuntimeError('Firmware refused mode')
            return {'status':'sent'}
        studio.send=send
        row=await p.benchmark('d',r,'faster_warm')
        assert row['status']=='failed' and len(studio.calls)==2 and not studio.bulk_busy
        assert not p.data['sessions']['d']['confirmed'] and p.data['sessions']['d']['index']==0
        with pytest.raises(ValueError):await p.approve_benchmark('d',row['id'],True)
        studio.temp=31
        with pytest.raises(ValueError,match='temperature'):await p.benchmark('d',r,'faster_warm')
        assert len(studio.calls)==2
    asyncio.run(run())
