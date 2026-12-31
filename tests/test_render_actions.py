"""Server rendering, page slots, and advisory sensor contracts."""
import asyncio
import base64
import copy
import hashlib
import io
from types import SimpleNamespace as NS
from PIL import Image
import pytest
from studio_under_test import documents,pages,pipeline,status
from studio_under_test.render_actions import perform_render,resolve_settings
from test_pages import Studio,Store,TEXT


def test_document_paginated_preserves_text_and_native_inks():
    text='# Lista de compras\n## Frutas\n'+'\n'.join(f'{i+1}. Maçãs e limões — item-{i}' for i in range(35))
    title,lines=documents.parse_document(text)
    assert title=='Lista de compras'
    for large in (False,True):
        layout=documents.paginate_document(lines,large)
        content=' '.join(s for page in layout for col in page for s,_ in col if s)
        assert content=='Frutas '+' '.join(lines[1:])
        images=documents.render_document(title,lines,large)
        assert len(images)==len(layout)>1
        for section,data in images:
            im=Image.open(io.BytesIO(data)); assert im.size==(800,480)
            assert set(pipeline.native_indices(im,800,480).flatten())<={0,1,3}
            assert section=='text'

@pytest.mark.parametrize('text,title',[('',None),('x'*16001,None),('# Only title',None),('ok',' '),('ok','a'*121)])
def test_document_rejects_bad_inputs(text,title):
    with pytest.raises(ValueError): documents.parse_document(text,title)


async def make_studio(tmp):
    s=Studio(tmp); s.closed=False;s.processing=asyncio.Lock();s.operation_tasks=set()
    s.data={'presets':{},'history':[]};s.pages=pages.Pages(s,Store()); await s.pages.load()
    return s


def test_render_recipe_and_text_no_ble_until_show(tmp_path):
    async def run():
        s=await make_studio(tmp_path)
        r=await perform_render(s,{'device_id':'d','markdown':TEXT},'recipe')
        assert not r['shown'] and r['page_count']==1 and r['kind']=='recipe' and not s.calls
        assert r['collection_id'] in s.pages.data['collections']
        result=await perform_render(s,{'device_id':'d','text':'# Compras\n## Frutas\nLimões\nMaçãs','show':True},'document')
        assert result['shown'] and result['kind']=='document'
        assert len(s.calls)==1 and s.calls[0][2].engine=='native-png' and s.calls[0][3]['page_managed']
        assert s.pages.data['sessions']['d']['collection']==result['collection_id']
        assert not s.bulk_busy and not s.operation_tasks
        listed=s.pages.list_collections()['collections']; assert len(listed)==2 and len(s.pages.list_collections('document')['collections'])==1
        assert all('source' not in x and 'preview' not in x for x in listed)
        await s.pages.command('d','center');assert s.pages.data['sessions']['d']['index']==0
    asyncio.run(run())


def test_slot_reuses_id_and_invalidates_only_matching_sessions(tmp_path):
    async def run():
        s=await make_studio(tmp_path); data={'device_id':'d','text':'First page','slot':'shopping','show':True}
        r=await perform_render(s,data,'document'); cid=r['collection_id']; old=s.pages.collection(cid)['pages'][0]['source']
        assert s.pages.data['sessions']['d']['confirmed']
        second=await perform_render(s,{**data,'text':'Updated page','show':False},'document')
        assert second['collection_id']==cid and not second['shown'] and len(s.calls)==1
        assert len(s.pages.data['collections'])==1
        assert not s.pages.data['sessions']['d']['confirmed'] and not s.pages.data['sessions']['d']['playing']
        assert old!=s.pages.collection(cid)['pages'][0]['source']
        third=await perform_render(s,{**data,'device_id':'other','show':False},'document');assert third['collection_id']!=cid
        fourth=await perform_render(s,{'device_id':'d','markdown':TEXT,'slot':'shopping'},'recipe');assert fourth['collection_id']!=cid
        # No private document text in summary/list responses.
        assert 'Updated page' not in repr(s.pages.summary(None))
    asyncio.run(run())


def test_render_slots_failed_persistence_never_replaces_existing_content(tmp_path):
    async def run():
        s=await make_studio(tmp_path);d={'device_id':'d','text':'Before','slot':'current'}
        r=await perform_render(s,d,'document');cid=r['collection_id'];before=await s.pages.preview(cid,0)
        s.pages.store.fail=True
        with pytest.raises(OSError): await perform_render(s,{**d,'text':'After'},'document')
        assert await s.pages.preview(cid,0)==before and not s.bulk_busy and not s.operation_tasks
        assert not s.calls
    asyncio.run(run())


def test_render_saved_on_transmission_failure_and_busy_cleanup(tmp_path):
    async def run():
        s=await make_studio(tmp_path);s.fail=True
        with pytest.raises(RuntimeError,match='Render saved as .* display failed'): await perform_render(s,{'device_id':'d','text':'Hi','show':True},'document')
        assert len(s.pages.data['collections'])==1 and not s.pages.data['sessions'] and not s.bulk_busy and not s.operation_tasks
        s.bulk_busy=True
        with pytest.raises(RuntimeError,match='active'): await perform_render(s,{'device_id':'d','text':'Hi'},'document')
        assert s.bulk_busy
    asyncio.run(run())


def test_image_actions_freeze_palette_and_verify_replay(tmp_path,monkeypatch):
    async def run():
        s=await make_studio(tmp_path)
        data=b'photo'; preview=base64.b64encode(b'preview').decode(); h=hashlib.sha256(b'frames').hexdigest(); p={'device_id':'d','mode':'full','rgb':[[0,0,0],[255,255,255],[255,255,0],[255,0,0],[0,0,255],[0,255,0]]};calls=[]
        s.palette_record=lambda *a:('my',p)
        def prepare(raw,cfg,settings,palette):
            calls.append((raw,settings,palette));return {'preview':preview,'frame_sha256':h},object()
        monkeypatch.setattr(pipeline,'prepare',prepare)
        monkeypatch.setattr(pages,'native_cache',lambda *a:None)
        async def read(d):return data
        d={'device_id':'d','camera_entity':'camera.wallpaper','preset':'baseline','settings':{'palette':'my'},'slot':'photo'}
        r=await perform_render(s,d,'image',read);cid=r['collection_id'];page=s.pages.collection(cid)['pages'][0]
        assert r['frame_sha256']==h and calls[0][2]==p['rgb'] and not s.calls
        assert page['palette_snapshot']==p and s.pages.assets.read(page['source'])==data
        await s.pages.command('d','open',cid)
        assert s.calls[-1][3]['expected_frame']==h and s.calls[-1][3]['frozen_palette']==p
        # Manual additions detach the slot: automation cannot overwrite a user's album.
        await s.pages.add_photo(cid,'d',data,'Manual')
        assert 'render_slot' not in s.pages.collection(cid)
        second=await perform_render(s,d,'image',read); assert second['collection_id']!=cid and len(s.pages.collection(cid)['pages'])==2
    asyncio.run(run())


@pytest.mark.parametrize('data',[{}, {'image':{'media_content_id':'x'},'camera_entity':'camera.x'}, {'camera_entity':'sensor.x'}, {'camera_entity':'camera.x','preset':'missing'}])
def test_invalid_image_actions_never_read_or_send(tmp_path,data):
    async def run():
        s=await make_studio(tmp_path)
        async def read(_):raise AssertionError('must not fetch')
        with pytest.raises(ValueError):await perform_render(s,{'device_id':'d',**data},'image',read)
        assert not s.bulk_busy and not s.operation_tasks and not s.calls
    asyncio.run(run())


def test_image_size_and_cancel_release_guard(tmp_path):
    async def run():
        s=await make_studio(tmp_path);d={'device_id':'d','camera_entity':'camera.x'}
        async def oversize(_):return b'x'*(5*1024*1024+1)
        with pytest.raises(ValueError,match='5 MiB'):await perform_render(s,d,'image',oversize)
        started=asyncio.Event()
        async def wait(_):started.set();await asyncio.Future()
        task=asyncio.create_task(perform_render(s,d,'image',wait));await started.wait();task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert not s.bulk_busy and not s.operation_tasks and not s.calls
    asyncio.run(run())


def test_status_no_payload_and_thermal_unknown(tmp_path):
    async def run():
        s=await make_studio(tmp_path);dev={'id':'d','busy':False}
        snap=status.device_snapshot(s,dev);assert snap['session']=='idle' and snap['page'] is None and snap['colour24_eligible'] is True
        s.temp=31; assert status.device_snapshot(s,dev)['colour24_eligible'] is False
        s.temp=None; assert status.device_snapshot(s,dev)['colour24_eligible'] is None
        r=await perform_render(s,{'device_id':'d','markdown':TEXT,'show':True},'recipe')
        s.data['history']=[{'device_id':'other','status':'sent'},{'device_id':'d','at':'2026-12-30T00:00:00+00:00','status':'sent','settings':{'mode':'full'},'id':'h','source':'PRIVATE IMAGE'}]
        s.jobs['d']={'state':'upload','total':200,'done':100}
        snap=status.device_snapshot(s,dev)
        assert snap['session']=='recipe' and snap['page']==1 and snap['page_count']==1 and snap['page_confirmed'] and snap['collection_id']==r['collection_id']
        assert snap['busy'] and snap['progress']==50 and snap['last_result']=='sent' and snap['last_attempt'].tzinfo is not None
        assert 'PRIVATE IMAGE' not in repr(snap)
        s.jobs.clear();s.pages.invalidate_external('d');assert not status.device_snapshot(s,dev)['page_confirmed']
        assert not status.device_snapshot(s,dev)['busy']
    asyncio.run(run())


def test_last_render_metadata_survives_reload_without_images_in_state(tmp_path):
    async def run():
        s=await make_studio(tmp_path);d={'device_id':'d','text':'Confidential body','title':'Notes'}
        receipt=await perform_render(s,d,'document'); snap=status.device_snapshot(s,{'id':'d'})
        assert snap['last_render_id']==receipt['collection_id'] and snap['last_render'].tzinfo and snap['last_render_pages']==1
        assert snap['session']=='idle' and not s.calls and 'Confidential body' not in repr(snap)
        restored=pages.Pages(s,s.pages.store);await restored.load();s.pages=restored
        assert status.device_snapshot(s,{'id':'d'})==snap
    asyncio.run(run())


def test_document_compact_headings_and_no_leading_blank():
    lines=['## Frutas','Maçãs','','','### Mercearia','Açúcar']+['']*4+['Mais texto']*30
    for large in (False,True):
        layout=documents.paginate_document(lines,large)
        cols=[col for page in layout for col in page]
        assert all(col and col[0][0].gap==0 for col in cols)
        assert all(line and not line.startswith('#') for col in cols for line,_ in col)
        assert [line for col in cols for line,head in col if head]==['Frutas','Mercearia']
        assert all(sum((37 if large else 27)+line.gap for line,_ in col)<=307 for col in cols)


def test_render_recipe_compact_option(tmp_path):
    async def run():
        s=await make_studio(tmp_path)
        result=await perform_render(s,{'device_id':'d','markdown':TEXT,'compact':True},'recipe')
        assert s.pages.collection(result['collection_id'])['compact'] is True
        assert not s.calls
        with pytest.raises(ValueError):
            await perform_render(s,{'device_id':'d','markdown':TEXT,'compact':True,'large':True},'recipe')
    asyncio.run(run())
