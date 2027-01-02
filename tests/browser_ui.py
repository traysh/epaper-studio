"""Real DOM and layout smoke tests for the actual HA panel, with mocked RPC.

No network navigation is needed, so this test also works in restricted Chromium.
The original EPD engine integration test remains separate in browser_epd.py.
"""
import base64
import io
import os
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]

def main():
    out=io.BytesIO();Image.new('RGB',(800,480),'#527d91').save(out,format='PNG');png=base64.b64encode(out.getvalue()).decode()
    out=io.BytesIO();Image.new('RGB',(180,108),'#527d91').save(out,format='JPEG');jpeg=base64.b64encode(out.getvalue()).decode()
    with sync_playwright() as p:
        browser=p.chromium.launch(**({'executable_path':os.environ['BROWSER_EXECUTABLE']} if os.environ.get('BROWSER_EXECUTABLE') else {}))
        page=browser.new_page(viewport={'width':1360,'height':1000});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.set_content('<html><body style="margin:0"></body></html>');page.add_script_tag(content=(ROOT/'custom_components/epaper_studio/frontend/panel.js').read_text())
        page.evaluate('''({png,jpeg})=>{window.calls=[];window.gs={collections:[],session:null,candidates:['event.button_1','event.button_2','event.button_3'],buttons:{},benchmarks:[],hardware:{partial_reason:'partial unavailable',modes:[{name:'faster_warm',min:25,max:30,within_window:true}]}};const el=document.createElement('epaper-studio-panel');document.body.appendChild(el);window.studio=el;
            const collection=(id)=>gs.collections.find(c=>c.id===id);
            el.hass={callWS:async req=>{calls.push(req);const a=req.args;switch(req.op){case 'state':return {devices:[{id:'d',name:'Test Spectra 6',width:800,height:480,modes:['full','colour24']}],presets:{baseline:{}},palettes:{},history:[],temperatures:{d:{device_temperature:27,device_temperature_entity:'sensor.test'}},version:'0.3.2',library:'8.3.1',jobs:{}};case 'pages_state':return gs;case 'pages_create_gallery':gs.collections.push({id:'g',name:a.name,kind:'gallery',count:0,pages:[]});return 'g';case 'pages_add_photo':{const c=collection(a.collection);c.pages.push({id:'p'+c.pages.length,label:a.label,mode:'full'});c.count=c.pages.length;return c.pages.at(-1).id;}case 'pages_thumbnails':return collection(a.collection).pages.slice(a.offset,a.offset+a.limit).map(p=>({id:p.id,image:jpeg}));case 'pages_create_recipe':gs.collections.push({id:'r',name:'Doce de coco',kind:'recipe',count:2,pages:[{id:'r1',label:'1 · both',mode:'full'},{id:'r2',label:'2 · steps',mode:'full'}]});return 'r';case 'pages_preview':return png;case 'pages_command':if(a.action==='open'||a.action==='start')gs.session={collection:a.collection,index:a.index,playing:a.action==='start',confirmed:true,strategy:a.strategy};else if(a.action==='strategy')gs.session.strategy=a.strategy;else if(a.action==='pause')gs.session.playing=false;return gs.session;case 'refresh_benchmark':{const r={id:'b',mode:a.mode,actual:a.mode,signature:'sig',status:'sent',approved:false,total_s:11,panel_temperature:27,timing:{transport:'guarded-zlib-v2',after_transfer_callback_s:7}};gs.benchmarks.push(r);return r;}case 'pages_probe':return {status:'read',mounted:true,free_slots:3};case 'pages_flash_preload':return {status:'stored',pages:2};case 'pages_flash_display':return {status:'queued',confirmed:false};case 'refresh_approve':gs.benchmarks[0].approved=a.approved;return gs.benchmarks[0];case 'preview':return {preview:png,original:png,frame_sha256:'a'.repeat(64)};default:throw new Error('Unexpected RPC '+req.op)}}};}''',{'png':png,'jpeg':jpeg})
        page.wait_for_function('studio.stateLoaded')
        tab=lambda k:page.locator(f'[data-tab="{k}"]').click()
        idle=lambda:page.wait_for_function('!studio.busy')
        assert not page.locator('#preview').is_enabled()
        page.locator('#file').set_input_files({'name':'test.png','mimeType':'image/png','buffer':base64.b64decode(png)});idle();assert page.locator('#preview').is_enabled()
        page.locator('#preset').select_option('baseline');assert page.locator('#preset').input_value()=='baseline'
        page.locator('details[data-disclosure="native-advanced"] summary').click();page.locator('[data-setting="dbs"]').check();assert page.locator('details[data-disclosure="native-advanced"]').get_attribute('open') is not None
        assert page.locator('#preset').input_value()==''
        page.locator('#preview').click();idle();assert page.evaluate('!!studio.previewFrame')
        # Empty collections, creating album and sequential multi-file import.
        tab('gallery');idle();assert page.locator('#gallerycreate').is_visible();page.locator('#galleryname').fill('Summer album');page.locator('#gallerycreate').click();idle()
        assert not page.locator('#collectionstart').is_enabled()
        page.locator('#galleryfile').set_input_files([{'name':f'photo-{i}.png','mimeType':'image/png','buffer':base64.b64decode(png)} for i in range(2)])
        page.locator('#galleryimport').click();idle();assert page.locator('.page-thumb').count()==2
        assert page.evaluate("calls.filter(c=>c.op==='pages_add_photo').length") == 2
        page.locator('#collectionstart').click();idle();assert page.evaluate('gs.session.playing')
        assert page.evaluate("calls.filter(c=>c.op==='pages_command').length") == 1
        page.locator('[data-pageaction="pause"]').click();idle();assert not page.evaluate('gs.session.playing')
        page.locator('[data-pagepreview="0"]').click();idle();assert page.locator('img[alt="Page preview"]').is_visible()
        tab('recipes');idle();assert page.locator('#recipesave').is_visible();page.locator('#recipetext').fill('# Doce de coco\n## Ingredients\n- Coco\n## Instructions\n1. Mix.');page.locator('#recipecompact').check();assert not page.locator('#recipelarge').is_checked();page.locator('#recipesave').click();idle();assert page.evaluate("calls.some(c=>c.op==='pages_create_recipe'&&c.args.compact===true)");page.locator('#collectionshow').click();idle();assert page.evaluate('gs.session.collection')=='r';assert page.locator('[data-pageaction="center"]').is_visible()
        page.locator('#recipestrategy').select_option('quick');page.locator('#refreshapply').click();idle();assert page.evaluate('gs.session.strategy')=='quick'
        page.locator('details[data-disclosure="refresh-benchmark"] summary').click();page.locator('#refreshbenchmode').select_option('faster_warm');page.on('dialog',lambda dialog:dialog.accept());page.locator('#refreshbenchrun').click();idle();assert page.locator('[data-refreshapprove="b"]').is_visible();page.locator('[data-refreshapprove="b"]').click();idle();assert page.evaluate('gs.benchmarks[0].approved')
        page.locator('details[data-disclosure="hardware"] summary').click();page.locator('#flashprobe').click();idle();assert page.locator('pre').last.is_visible();page.locator('#flashpreload').click();idle();assert page.evaluate("calls.some(c=>c.op==='pages_flash_preload')");page.locator('#flashpage').select_option('1');page.locator('#flashshow').click();idle();assert page.evaluate("calls.some(c=>c.op==='pages_flash_display'&&c.args.index===1)")
        page.evaluate("""()=>{const old=studio._hass.callWS;let initialized=false,ordered=false;studio._hass.callWS=async req=>{const a=req.args;if(req.op==='pages_probe'){calls.push(req);return {status:'read_qualified',carrier_write_candidate:true,qualified_capabilities:['slideshow'],stores:[{id:1,location:'module',state:'incompatible',region_bytes:2097152,slots:0,advertised_flags:['initialize']},{id:2,location:'carrier',state:initialized?'available':'blank',region_bytes:4194304,slots:initialized?21:0,advertised_flags:initialized?['adopted','slot_list','write_direct','display']:['initialize']}],...(initialized?{carrier_slots:[{slot:0,state:'free'}],carrier_free_slots:1,slideshow:{mode:ordered?'ordered':'legacy',source_ids:ordered?[2]:[]},stored_page:ordered?{collection:'r',page:2,label:'2 · steps'}:null}:{})};}if(req.op==='pages_flash_initialize'){calls.push(req);if(a.confirmation!=='INITIALIZE STORE 2')throw Error('Missing consent');initialized=true;return {status:'initialized'};}if(req.op==='pages_flash_slideshow'){calls.push(req);ordered=true;return {status:'slideshow_configured'};}if(req.op==='pages_flash_attach'){calls.push(req);gs.session={collection:a.collection,index:1,confirmed:true,playing:false,carrier_navigation:true};return gs.session;}if(req.op==='pages_flash_legacy'){calls.push(req);ordered=false;gs.session={collection:'r',index:1,confirmed:true,playing:false};return {status:'slideshow_legacy'};}return old(req);};}""")
        page.locator('#flashprobe').click();idle();assert page.locator('#flashinit').is_visible()
        # The existing dialog handler accepts ordinary confirms. Override for the typed initializer.
        page.evaluate("window.prompt=()=> 'INITIALIZE STORE 2'")
        page.locator('#flashinit').click();idle();assert page.locator('#flashinit').count()==0
        assert page.evaluate("calls.filter(c=>c.op==='pages_flash_initialize').length") == 1
        page.locator('#flashslideshow').click();idle();assert page.evaluate("calls.some(c=>c.op==='pages_flash_slideshow')")
        page.locator('#flashprobe').click();idle();page.locator('#flashattach').click();idle();assert page.locator('[data-pageaction="sync"]').is_visible();assert page.evaluate("calls.some(c=>c.op==='pages_flash_attach')")
        page.locator('[data-pageaction="sync"]').click();idle();assert page.evaluate("calls.some(c=>c.op==='pages_command'&&c.args.action==='sync')")
        page.locator('#flashlegacy').click();idle();assert page.evaluate("calls.some(c=>c.op==='pages_flash_legacy')")
        tab('gallery');idle();assert page.locator('[data-collection="g"]').get_attribute('aria-pressed')=='true';assert page.locator('[data-pageaction="center"]').is_visible()
        # Each section renders on desktop and a small mobile display, in both HA-like themes.
        for dark in (False,True):
            if dark: page.evaluate("document.body.style.cssText='margin:0;--primary-background-color:#15171a;--card-background-color:#222529;--secondary-background-color:#303439;--primary-text-color:#f0f3f5;--secondary-text-color:#b4bdc4;--divider-color:#454a50;--primary-color:#5db9d3;--text-primary-color:#10252c'")
            for width in (1360,390):
                page.set_viewport_size({'width':width,'height':900})
                for name in ('photo','epd','gallery','recipes','cal','history','presets'):
                    tab(name);idle()
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1'),(dark,width,name)
                    assert page.locator(f'[data-tab="{name}"]').get_attribute('aria-current')=='page'
        assert not errors,errors
        browser.close()
    print('Browser UI passed: real DOM, empty collections, multi-file import, direct slideshow, recipe, disclosure persistence, all sections / two themes / two viewports.')

if __name__=='__main__':main()
