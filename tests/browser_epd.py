"""Real browser test on GitHub Actions (no HA instance or BLE required).

Use the same URL layout registered by async_setup. The actual frontend, actual
EPDOptimize browser module and its assets run; only HA WebSocket is doubled.
"""
import base64
import io
import mimetypes
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import threading
from PIL import Image,ImageDraw
from playwright.sync_api import sync_playwright
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parents[1]/'custom_components/epaper_studio/frontend'
mimetypes.add_type('text/javascript','.mjs')
class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT),**kw)
    def log_message(self,*a):pass
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/':
            body=b'<html><body></body></html>'
            self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
        if not path.startswith('/epaper_studio/'):
            self.send_error(404);return
        self.path=path.removeprefix('/epaper_studio')
        super().do_GET()

def main():
    im=Image.new('RGB',(960,640),'#238f99');d=ImageDraw.Draw(im)
    d.rectangle((0,0,320,640),fill='#e7ae89');d.ellipse((250,50,850,590),fill='#79649a');d.rectangle((450,150,540,470),fill='#e8df73')
    data=io.BytesIO();im.save(data,format='JPEG');photo=data.getvalue()
    s=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=s.serve_forever,daemon=True).start()
    url=f'http://127.0.0.1:{s.server_port}'
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch();page=browser.new_page();errors=[];requests=[]
            page.on('pageerror',lambda e:errors.append(str(e)));page.on('request',lambda r:requests.append(r.url))
            page.goto(url);page.evaluate('''async()=>{
              await import('/epaper_studio/panel.js');const el=document.createElement('epaper-studio-panel');document.body.appendChild(el);window.studio=el;window.calls=[];
              el.hass={callWS:async req=>{calls.push(req);switch(req.op){case 'state':return {devices:[{id:'d',name:'Test Spectra 6',width:800,height:480,modes:['full']}],presets:{baseline:{}},palettes:{},history:[],version:'0.2.0',library:'8.3.1',jobs:{}};case 'preview':return {preview:req.args.image,original:req.args.image,frame_sha256:'a'.repeat(64)};case 'send_start':return {status:'sent',history_id:'h'};case 'sent_preview':return {preview:''};default:throw new Error('Unexpected RPC '+req.op)}}};
            }''')
            page.get_by_text('EPDOptimize',exact=True).click();page.locator('#epdfile').set_input_files({'name':'test.jpg','mimeType':'image/jpeg','buffer':photo})
            page.locator('#epdrender').click();page.wait_for_function("studio.epdCurrent() && !studio.busy",timeout=30000)
            page.locator('#epdcompare').click();page.wait_for_function("studio.epdReference && !studio.busy",timeout=30000)
            page.locator('#epdsend').click();page.wait_for_function("!studio.busy && calls.some(c=>c.op==='send_start')",timeout=30000)
            args=page.evaluate("calls.find(c=>c.op==='send_start').args")
            assert args['settings']['engine']=='native-png' and args['settings']['dither']=='none'
            assert base64.b64decode(args['external']['source'])==photo
            assert args['expected_frame']=='a'*64
            result=Image.open(io.BytesIO(base64.b64decode(args['image']))).convert('RGB')
            assert result.size==(800,480)
            allowed={(0,0,0),(255,255,255),(255,255,0),(255,0,0),(0,0,255),(0,255,0)}
            assert set(result.getdata())<=allowed
            # A blue-noise render exercises the relative static asset URL.
            page.locator('[data-epd="algorithm"]').select_option('blueNoise');page.locator('#epdrender').click();page.wait_for_function("studio.epdCurrent() && !studio.busy",timeout=30000)
            assert any(r.endswith('blue-noise-1200x1600.png') for r in requests)
            assert not errors,errors
            assert all(r.startswith(url) or r.startswith('data:') for r in requests),requests
            browser.close()
    finally:s.shutdown();s.server_close()
    print('Browser smoke test passed: local assets, actual EPDOptimize, preview/compare/send, six native inks.')

if __name__=='__main__':main()
