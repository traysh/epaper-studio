"""Recipe/page contracts independent of the HA host or physical BLE device."""
import asyncio
import copy
import hashlib
import io
from types import SimpleNamespace as NS
import pytest
from PIL import Image
from studio_under_test import pages, recipes
from studio_under_test.pipeline import Settings, native_indices
from studio_under_test.assets import Assets
from test_colour24 import config, mode_packet

TEXT='''# Doce de coco
## Ingredientes
- 350–400 g Coco fresco
- 500 ml Água
- 200 g Açúcar
## Modo de preparo
1. Bata o coco com a água.
2. Coe e cozinhe com o açúcar.
'''


def test_recipe_combined_native_colors():
    r=recipes.parse_recipe(TEXT)
    assert r.language=='pt' and r.ingredients[1]=='500 ml Água'
    assert r.steps==('Bata o coco com a água.','Coe e cozinhe com o açúcar.')
    result=recipes.render(r)
    assert len(result)==1 and result[0][0]=='both'
    im=Image.open(io.BytesIO(result[0][1])); assert im.size==(800,480)
    assert set(native_indices(im,800,480).flatten())=={0,1,3}
    assert im.crop((26,140,300,430)).getbbox() is not None


@pytest.mark.parametrize('large',[False,True])
def test_pagination_keeps_every_word_in_order(large):
    r=recipes.Recipe('Soup',tuple(f'ingredient-{i}' for i in range(25)),tuple(' '.join(f'step{i}word{j}' for j in range(25)) for i in range(15)))
    ps=recipes.paginate(r,large)
    assert len(ps)>1
    for section,expected in [('ingredients',r.ingredients),('steps',tuple(f'{i+1}. {v}' for i,v in enumerate(r.steps)))]:
        got=' '.join(line for s,cols in ps if s==section for col in cols for line in col if line)
        assert got==' '.join(expected)
    assert all(Image.open(io.BytesIO(data)).size==(800,480) for _,data in recipes.render(r,large))


def test_markdown_table_and_metadata():
    r=recipes.parse_recipe('# Cake\nYield 4\n## Ingredients\n| Ingredient | Quantity | Notes |\n| --- | --- | --- |\n| Flour | 100 g | sifted |\n## Instructions\n1. Mix well.')
    assert r.ingredients==('100 g Flour · Notes: sifted',) and r.meta=='Yield 4'


def test_structured_scaling_exact_and_no_guessing():
    d={'title':'Cake','ingredients':[{'quantity':'1/2','unit':'cup','name':'sugar'}],'steps':['Mix'],'servings':2,'target_servings':3}
    assert recipes.from_json(d).ingredients==('3/4 cup sugar',)
    with pytest.raises(ValueError,match='structured'): recipes.from_json({**d,'ingredients':['half cup sugar']})


@pytest.mark.parametrize('raw',[{}, {'title':'x','ingredients':[],'steps':['go']}, {'title':'x','ingredients':['x'],'steps':['y'],'servings':0,'target_servings':1}])
def test_reject_bad_recipe(raw):
    with pytest.raises(ValueError): recipes.from_json(raw)


def test_partial_planner_fails_closed():
    a=b'\0'*12;b=b'\1'+a[1:]
    opts=dict(same_identity=True,verified_transport=True,temp=20,window=(15,24))
    assert pages.plan_refresh(a,b)['mode']=='full'
    assert pages.plan_refresh(a,b,**opts)['mode']=='partial'
    assert pages.plan_refresh(a,a,**opts)['mode']=='none'
    assert pages.plan_refresh(a,b,**{**opts,'temp':27})['mode']=='full'
    assert pages.plan_refresh(a,b,**opts,partial_count=4)['mode']=='full'
    assert pages.plan_refresh(a,b'\1'*12,**opts)['mode']=='full'
    h=pages.hardware_info(config(mode_packet()),27)
    assert h['modes'][0]['within_window'] and not h['partial_enabled'] and h['refresh_policy']['mode']=='full'


def test_button_press_not_release_or_startup():
    def state(s,t): return NS(state=s,attributes={'event_type':t})
    assert pages.event_pressed(state('1','press_end'),state('2','press_start'))
    assert not pages.event_pressed(state('1','press_start'),state('2','press_end'))
    assert not pages.event_pressed(state('unknown','press_end'),state('2','press_start'))
    assert not pages.event_pressed(state('1','press_start'),state('1','press_start'))
    assert not pages.event_pressed(None,state('1','press_start'))


class Store:
    def __init__(self):self.data=None;self.fail=False
    async def async_save(self,data):
        if self.fail: raise OSError('disk error')
        self.data=copy.deepcopy(data)
    async def async_load(self):return copy.deepcopy(self.data)

class Studio:
    def __init__(self,path):
        self.hass=NS(config=NS(path=lambda *p:str(path.joinpath(*p))))
        self.assets=Assets(path/'history'); self.storage_lock=asyncio.Lock()
        self.bulk_busy=False;self.jobs={};self.request_tasks=set(); self.calls=[];self.fail=False
        self.cfg=config(mode_packet());self.temp=27;self.history={}
    async def io(self,fn,*a):return fn(*a)
    process=io
    def entry(self,dev): return NS(runtime_data=NS(device_config=self.cfg))
    def temperature_snapshot(self,dev):return {'device_temperature':self.temp}
    def colour24_config(self,dev,cfg):return cfg,'native'
    def get_history(self,hid):return self.history[hid]
    async def send(self,dev,data,settings,**kw):
        self.calls.append((dev,data,settings,kw))
        if self.fail:raise RuntimeError('transmission failed')
        return {'status':'sent'}


def test_page_gallery_restore_and_failed_upload(tmp_path):
    async def run():
        studio=Studio(tmp_path);store=Store(); p=pages.Pages(studio,store);await p.load()
        g=await p.create_gallery('Album');raw=b'photo';ref=studio.assets.put(raw)
        for i in range(2):
            studio.history[str(i)]={'status':'sent','frame_sha256':hashlib.sha256(raw).hexdigest(),'settings':{'engine':'native-png','dither':'none'},'source':ref,'page_source':ref,'device_id':'d','at':str(i)}
            await p.add_history(g,str(i))
        assert p.assets.size(pages.collect_records(p.data))==len(raw)
        await p.command('d','open',g);await p.command('d','play');await p.command('d','next')
        assert p.data['sessions']['d']['index']==1
        assert studio.calls[-1][3]['expected_frame']==hashlib.sha256(raw).hexdigest()
        r=await p.create_recipe(TEXT);await p.command('d','open',r)
        assert p.data['sessions']['d']['return']['collection']==g
        assert studio.calls[-1][2].engine=='native-png'
        await p.command('d','exit');assert p.data['sessions']['d']['index']==1 and not p.data['sessions']['d']['playing']
        await p.command('d','play');studio.fail=True
        with pytest.raises(RuntimeError,match='transmission'):await p.command('d','next')
        assert p.data['sessions']['d']['index']==1 and not p.data['sessions']['d']['confirmed'] and not p.data['sessions']['d']['playing'] and not studio.bulk_busy
        p2=pages.Pages(studio,store);await p2.load();assert not p2.data['sessions']['d']['playing'] and not p2.data['sessions']['d']['confirmed']
        with pytest.raises(ValueError,match='active'): await p2.delete(g)
        await p2.command('d','stop');await p2.delete(g);assert g not in p2.data['collections']
    asyncio.run(run())


def test_persistence_failure_preserves_existing_assets(tmp_path):
    async def run():
        studio=Studio(tmp_path);store=Store();p=pages.Pages(studio,store);await p.load()
        rid=await p.create_recipe(TEXT);before=await p.preview(rid,0);store.fail=True
        with pytest.raises(OSError):await p.delete(rid)
        assert await p.preview(rid,0)==before
        store.fail=False;await p.delete(rid);assert not list(p.assets.path.iterdir())
    asyncio.run(run())


def test_thermal_wait_rejects_missing_sensor_before_upload(tmp_path):
    async def run():
        studio=Studio(tmp_path);store=Store();p=pages.Pages(studio,store);await p.load();g=await p.create_gallery('Colour24')
        ref=studio.assets.put(b'data');studio.history['h']={'status':'sent','frame_sha256':'a'*64,'settings':{'mode':'colour24'},'source':ref,'device_id':'d'}
        await p.add_history(g,'h');studio.temp=None
        with pytest.raises(ValueError,match='temperature window'):await p.command('d','open',g,wait_seconds=1)
        assert not studio.calls and not studio.bulk_busy
    asyncio.run(run())


def test_start_slideshow_is_atomic_and_never_plays_after_failed_upload(tmp_path):
    async def run():
        studio=Studio(tmp_path);store=Store();p=pages.Pages(studio,store);await p.load()
        g=await p.create_gallery('Album');ref=studio.assets.put(b'photo')
        studio.history['h']={'status':'sent','frame_sha256':'a'*64,'settings':{'engine':'native-png','dither':'none'},'source':ref,'device_id':'d'}
        await p.add_history(g,'h')
        studio.fail=True
        with pytest.raises(RuntimeError,match='transmission'):await p.command('d','start',g,interval=60,shuffle=True)
        assert 'd' not in p.data['sessions'] and 'd' not in p.due and not studio.bulk_busy
        studio.fail=False;await p.command('d','start',g,interval=60,shuffle=True)
        assert len(studio.calls)==2
        assert p.data['sessions']['d']['playing'] and p.data['sessions']['d']['confirmed']
        assert p.data['sessions']['d']['interval']==60 and p.data['sessions']['d']['shuffle']
        assert p.due['d']>0
        r=await p.create_recipe(TEXT)
        with pytest.raises(ValueError,match='galleries only'):await p.command('d','start',r)
        assert len(studio.calls)==2 and p.data['sessions']['d']['collection']==g
    asyncio.run(run())


def test_thumbnail_batch_is_bounded_and_reads_only_cached_previews(tmp_path):
    import base64
    async def run():
        studio=Studio(tmp_path);store=Store();p=pages.Pages(studio,store);await p.load();g=await p.create_gallery('Album')
        b=io.BytesIO();Image.new('RGB',(800,480),'red').save(b,format='PNG');ref=studio.assets.put(b.getvalue())
        for i in range(14):
            studio.history[str(i)]={'status':'sent','frame_sha256':'a'*64,'settings':{},'source':ref,'preview':ref,'device_id':'d','at':str(i)}
            await p.add_history(g,str(i))
        batch=await p.thumbnails(g,0,12);assert len(batch)==12
        assert [x['id'] for x in batch]==[x['id'] for x in p.collection(g)['pages'][:12]]
        for item in batch:
            im=Image.open(io.BytesIO(base64.b64decode(item['image'])));assert im.size==(180,108) and im.format=='JPEG'
            assert len(item['image'])<=65536
        assert len(await p.thumbnails(g,12,12))==2
        for offset,limit in [(0,13),(-1,1),(15,1),(0,True),(0,0)]:
            with pytest.raises(ValueError):await p.thumbnails(g,offset,limit)
        # Corrupt preview does not lead to source reprocessing, writes or uploads.
        first=p.collection(g)['pages'][0];first['preview']={'sha256':'f'*64,'size':1}
        assert (await p.thumbnails(g,0,1))[0]['image'] is None
        assert not studio.calls
    asyncio.run(run())


def test_recipe_compact_subheadings_and_column_starts():
    text='''# Leite condensado vegano
## Ingredientes
- 800 g Leite de soja sem açúcar
- 220 g Açúcar refinado
- 18 g Óleo de coco neutro
### Seleção dos ingredientes
Leite de soja sem açúcar, preferencialmente com aproximadamente 3,3% de proteínas e 1,8% de gordura.
Óleo de coco refinado e desodorizado, sem sabor e aroma.
Açúcar branco refinado, para a preparação.
## Modo de preparo
### 1. Misturar
Misture os ingredientes.
### 2. Cozinhar
Cozinhe até atingir o ponto.
'''
    r=recipes.parse_recipe(text)
    assert '### Seleção dos ingredientes' in r.ingredients
    assert '### 1. Misturar' in r.steps
    for large in (False,True):
        layout=recipes.paginate(r,large)
        seen=[]
        for section,cols in layout:
            for col in cols:
                assert col and col[0].gap==0
                assert all(line and not line.startswith('#') for line in col)
                assert sum((37 if large else 27)+line.gap for line in col)<=285
                seen.extend(str(line) for line in col if line.heading)
        assert 'Seleção dos ingredientes' in ' '.join(seen)
        assert '1. Misturar' in ' '.join(seen)
        assert '2. Cozinhar' in ' '.join(seen)
        for section,png in recipes.render(r,large):
            im=Image.open(io.BytesIO(png)); assert set(im.crop((0,427,800,440)).getdata())=={recipes.WHITE}


def test_column_packer_keeps_heading_with_body_and_no_top_gap():
    L=recipes.LayoutLine
    rows=[L('x') for _ in range(9)]+[L('Heading',True,7),L('body',False,6)]
    cols=recipes.split_columns(rows,27,285)
    assert len(cols)==2 and cols[1][0].heading and cols[1][0].gap==0
    assert cols[1][1]=='body'


def test_fast_mode_guard_real_capture_and_invalid_modes():
    import json
    from pathlib import Path
    from test_colour24 import packet
    data=json.loads((Path(__file__).parent/'fixtures/spectra6-panel35-fw340.json').read_text())
    cfg=config(*(packet(int(p['type'],16),bytes.fromhex(p['hex'])) for p in data['display_packets']))
    assert pages.fast_mode_eligible(cfg,31)
    assert not pages.fast_mode_eligible(config(mode_packet()),27)
    assert not pages.fast_mode_eligible(config(mode_packet(name=b'fast',passes=3)),27)
    assert not pages.fast_mode_eligible(config(mode_packet(name=b'fast',passes=1)),31)
    assert not pages.fast_mode_eligible(config(mode_packet(name=b'fast',passes=1)),None)
    assert pages.fast_mode_eligible(config(mode_packet(name=b'fast',passes=1)),27)


def test_fast_opt_in_only_text_with_periodic_full(tmp_path):
    async def run():
        studio=Studio(tmp_path);store=Store();p=pages.Pages(studio,store);await p.load()
        async def send(dev,data,settings,**kw):
            studio.calls.append(kw)
            return {'status':'sent','refresh_requested':'fast' if kw['fast_refresh'] else 'full','timing':{'total_s':1.2}}
        studio.send=send
        r=await p.create_recipe('# Test\n## Ingredients\n- flour\n## Instructions\n'+'\n'.join(f'{i+1}. Mix and stir until all ingredients are incorporated, then let the mixture rest.' for i in range(50)))
        assert len(p.collection(r)['pages'])>=6
        await p.command('d','open',r,fast=True)
        for _ in range(5): await p.command('d','next')
        assert [c['fast_refresh'] for c in studio.calls]==[False,True,True,True,True,False]
        assert p.data['sessions']['d']['last_timing']['total_s']==1.2
        await p.command('d','resend');assert not studio.calls[-1]['fast_refresh']
        await p.command('d','open',r);await p.command('d','next');assert not studio.calls[-1]['fast_refresh']
    asyncio.run(run())


def test_compact_layout_preserves_content_and_reduces_pages():
    r=recipes.Recipe('Sopa de legumes',tuple(f'{i} g de ingrediente fresco' for i in range(1,21)),tuple(f'Misture cuidadosamente os ingredientes da etapa {i} e deixe repousar.' for i in range(1,41)),language='pt')
    standard=recipes.paginate(r)
    compact=recipes.paginate(r,compact=True)
    assert len(compact)<len(standard)
    for section in ('ingredients','steps'):
        def words(p):return ' '.join(str(line) for s,cols in p if s==section for col in cols for line in col)
        assert words(standard)==words(compact)
    for _,png in recipes.render(r,compact=True):
        im=Image.open(io.BytesIO(png));assert im.size==(800,480)
        assert set(native_indices(im,800,480).flatten())<={0,1,3}
        assert set(im.crop((0,427,800,440)).getdata())=={recipes.WHITE}
    with pytest.raises(ValueError): recipes.render(r,large=True,compact=True)
    with pytest.raises(ValueError): recipes.render(r,compact='yes')


def test_compact_recipe_stored(tmp_path):
    async def run():
        p=pages.Pages(Studio(tmp_path),Store());await p.load()
        cid=await p.create_recipe(TEXT,compact=True)
        assert p.collection(cid)['compact'] is True
        assert p.collection(cid)['large'] is False
        before=len(p.data['collections'])
        with pytest.raises(ValueError):await p.create_recipe(TEXT,large=True,compact=True)
        assert len(p.data['collections'])==before
    asyncio.run(run())
