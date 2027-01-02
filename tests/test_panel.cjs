/* Exercise the actual panel logic and generated markup with a minimal DOM double. */
const {test}=require('node:test');const assert=require('node:assert/strict');
const fs=require('node:fs');const vm=require('node:vm');
function panel(){
  let C;const shadow={innerHTML:'',getElementById(){return null},querySelectorAll(){return []}};
  vm.runInNewContext(fs.readFileSync('custom_components/epaper_studio/frontend/panel.js','utf8'),{
    HTMLElement:class{attachShadow(){this.shadowRoot=shadow}},customElements:{get(){},define(_,cls){C=cls}},setInterval,clearInterval,setTimeout,clearTimeout,performance,crypto:require("node:crypto").webcrypto
  });return new C();
}
const state=(devices=[])=>({devices,presets:{baseline:{}},palettes:{},history:[],discovery:[],version:'0.1.2',library:'8.3.1',jobs:{}});
const d={id:'d1',name:'Frame',width:800,height:480,modes:['full'],busy:false};
test('no device: preview valid, send and calibration blocked',async()=>{
  const p=panel();p.rpc=async()=>state();await p.refresh();p.source='photo';p.render();
  assert.equal(p.args().device_id,null);assert.throws(()=>p.args(true),/real loaded/);
  assert.match(p.shadowRoot.innerHTML,/simulation only/);assert.match(p.shadowRoot.innerHTML,/id="send" class="primary" disabled/);
  assert.doesNotMatch(p.shadowRoot.innerHTML,/id="preview" disabled/);
  p.tab='cal';p.render();assert.match(p.shadowRoot.innerHTML,/id="swatches" disabled/);assert.match(p.shadowRoot.innerHTML,/id="savepalette" disabled/);
});
test('discovery error survives successful file operation and refresh recovers',async()=>{
  const p=panel();p.rpc=async()=>{throw new Error('test discovery failure')};await p.refresh();
  await p.run(async()=>{p.source='photo'});
  assert.match(p.shadowRoot.innerHTML,/Device discovery failed: test discovery failure/);
  assert.equal(p.args().device_id,null);
  p.rpc=async()=>state([d]);await p.refresh();assert.equal(p.device,'d1');assert.equal(p.args(true).device_id,'d1');
  assert.doesNotMatch(p.shadowRoot.innerHTML,/Device discovery failed/);
});
test('explicit simulation choice survives refresh; stale device invalidates preview',async()=>{
  const p=panel();p.rpc=async()=>state([d]);await p.refresh();p.device='';p.offlineChosen=true;await p.refresh();assert.equal(p.device,'');
  p.device='d1';p.offlineChosen=false;p.preview='old';p.rpc=async()=>state();await p.refresh();assert.equal(p.device,'');assert.equal(p.preview,'');
  p.settings.mode='colour24';p.render();assert.match(p.shadowRoot.innerHTML,/Colour24 requires a real device/);assert.match(p.shadowRoot.innerHTML,/id="preview" disabled/);
});
test('structured transport error is readable',async()=>{
  const p=panel();await p.run(async()=>{throw {code:'disconnected',message:{reason:'lost'}}});
  assert.match(p.status,/disconnected/);assert.doesNotMatch(p.status,/\[object Object\]/);
  await p.run(async()=>{throw {error:{message:'Socket closed'}}});assert.match(p.status,/Socket closed/);
});
test('confirmed upload remains successful if preview and refresh fail',async()=>{
  const p=panel();p.pendingSend='abc';p.rpc=async()=>{throw {code:'disconnected'}};
  const message=await p.checkSend('abc',{status:'sent',warning:'history failed'});
  assert.match(message,/Image sent successfully/);assert.match(message,/history failed/);assert.match(message,/Preview unavailable/);assert.equal(p.pendingSend,null);
});
test('lost start acknowledgement is reconciled without resending',async()=>{
  const p=panel();const calls=[];p.rpc=async(op,args)=>{calls.push([op,args]);if(op==='send_start')throw {code:'disconnected'};if(op==='send_status')return {status:'sent'};if(op==='sent_preview')return {preview:'png'};return state([d]);};
  const message=await p.submitSend({device_id:'d1',image:'photo'});
  assert.match(message,/Image sent successfully/);assert.equal(calls.filter(([op])=>op==='send_start').length,1);assert.equal(calls[0][1].request_id,calls[1][1].request_id);assert.equal(p.pendingSend,null);
});
test('unknown receipt remains unknown, no resend, can check again',async()=>{
  const p=panel();p.pendingSend='abc';const message=await p.checkSend('abc',{status:'unknown'},0);
  assert.match(message,/outcome unknown/);assert.equal(p.pendingSend,'abc');p.render();assert.match(p.shadowRoot.innerHTML,/Check last upload/);
  await assert.rejects(p.submitSend({}),/Check last upload/);
});
test('temperature source is per display; sensor selection never sends a stale manual number',async()=>{
  const p=panel();p._hass={states:{'sensor.living_room':{state:'22.5',attributes:{device_class:'temperature',unit_of_measurement:'°C',friendly_name:'Living room'}},'sensor.humidity':{state:'50',attributes:{device_class:'humidity',unit_of_measurement:'%'}}}};
  p.rpc=async()=>({...state([d]),temperature_sources:{d1:'sensor.living_room'}});await p.refresh();p.source='photo';p.temp='20';p.render();
  assert.match(p.shadowRoot.innerHTML,/Living room/);assert.match(p.shadowRoot.innerHTML,/22.5 °C/);assert.doesNotMatch(p.shadowRoot.innerHTML,/sensor.humidity/);assert.equal(p.args(true).temperature,null);
  p.info.temperature_sources={};p.render();assert.equal(p.args(true).temperature,20);p.temp='';assert.equal(p.args(true).temperature,null);
  p.info.temperature_sources={d1:'sensor.removed'};p.render();assert.match(p.shadowRoot.innerHTML,/sensor.removed \(unavailable\)/);assert.equal(p.args(true).temperature,null);
});
test('Colour24 readback controls only target real selected display',async()=>{
  const p=panel();p.rpc=async()=>({...state([d]),colour24_profiles:{d1:{mode_index:9,firmware:{major:3,minor:4,patch:0},temperature_min:25,temperature_max:30}}});await p.refresh();p.render();
  assert.match(p.shadowRoot.innerHTML,/Colour24 diagnostic profile/);assert.match(p.shadowRoot.innerHTML,/Imported · mode 9 · firmware 3.4.0/);assert.match(p.shadowRoot.innerHTML,/Remove imported profile/);
  p.device='';p.offlineChosen=true;p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/id="colour24file"/);
});
test('native temperature visible without selecting external sensor',async()=>{
  const p=panel();p.rpc=async()=>({...state([d]),temperatures:{d1:{device_temperature:27,device_temperature_entity:'sensor.odc44e73_temperatura',ambient_temperature:23.7,ambient_temperature_entity:'sensor.room'}}});await p.refresh();p.render();
  assert.match(p.shadowRoot.innerHTML,/27/);assert.match(p.shadowRoot.innerHTML,/Device temperature/);
});
test('prepared PNG resets destructive processing and invalidates preview',()=>{
  const p=panel();p.settings.exposure=1.5;p.settings.rotation=90;p.settings.dbs=true;p.previewFrame='old';p.change('engine','native-png');
  assert.equal(p.settings.dither,'none');assert.equal(p.settings.rotation,0);assert.equal(p.settings.exposure,1);assert.equal(p.settings.dbs,false);assert.equal(p.previewFrame,null);
});
test('send carries preview hash; processing changes invalidate it',async()=>{
  const p=panel();p.rpc=async()=>state([d]);await p.refresh();p.source='photo';p.previewFrame='a'.repeat(64);assert.equal(p.args(true).expected_frame,p.previewFrame);p.change('exposure',1.2);assert.equal(p.args(true).expected_frame,undefined);
});

const validHash='a'.repeat(64);
function mockEpd(p){
  p.epdSourceFrom('iVBOR-source','image/png','photo.png');
  p.loadEpd=async()=>({renderPhoto:async()=>({device_png:'device',preview:'estimate',reference:'reference',metadata:{version:'1.4.2'},reasons:[]})});
}
test('EPDOptimize browser engine uses verified PNG only; comparison uses same fitted source',async()=>{
  const p=panel(),calls=[];p.rpc=async(op,args)=>{calls.push([op,args]);if(op==='state')return state([d]);return {preview:'server',frame_sha256:validHash}};await p.refresh();mockEpd(p);p.tab='epd';p.render();assert.match(p.shadowRoot.innerHTML,/EPDOptimize 1.4.2/);assert.match(p.shadowRoot.innerHTML,/id="epdsend" class="primary" disabled/);
  await p.renderEpd();assert.equal(calls.at(-1)[1].image,'device');assert.equal(calls.at(-1)[1].settings.engine,'native-png');assert.equal(calls.at(-1)[1].settings.dither,'none');
  const args=p.epdSendArgs();assert.equal(args.image,'device');assert.equal(args.expected_frame,validHash);assert.equal(args.external.source,'iVBOR-source');
  await p.compareEpd();assert.equal(calls.at(-1)[1].image,'reference');assert.equal(calls.at(-1)[1].settings.fit,'stretch');assert.equal(p.epdSendArgs(true).image,'reference');
  p.epdSettings.preset='vivid';assert.throws(()=>p.epdSendArgs(),/Render and validate/);
});
test('EPDOptimize offline can render but never send; absent server hash fails closed',async()=>{
  const p=panel();p.rpc=async(op)=>op==='state'?state():{preview:'server'};await p.refresh();mockEpd(p);await assert.rejects(p.renderEpd(),/did not validate/);assert.equal(p.epdResult,null);
  p.rpc=async()=>({preview:'server',frame_sha256:validHash});await p.renderEpd();assert.throws(()=>p.epdSendArgs(),/real loaded/);
});
test('changing device, source, or selected calibration invalidates prepared EPD frame',async()=>{
  const p=panel();p.rpc=async(op)=>op==='state'?state([d]):{preview:'server',frame_sha256:validHash};await p.refresh();mockEpd(p);
  p.info.palettes={test:{device_id:'d1',mode:'full',rgb:[[0,0,0],[250,250,250],[250,250,0],[250,0,0],[0,0,250],[0,250,0]]}};p.epdSettings.palette='custom:test';await p.renderEpd();assert.ok(p.epdCurrent());p.info.palettes.test.rgb[0][0]=1;assert.equal(p.epdCurrent(),false);
  await p.renderEpd();p.epdSourceFrom('other','image/jpeg','other');assert.equal(p.epdCurrent(),false);
  await p.renderEpd();p.device='';assert.equal(p.epdCurrent(),false);
});
test('exact experiment replay requires fresh frame hash and drops provenance on edit',async()=>{
  const p=panel();p.rpc=async()=>state([d]);await p.refresh();p.source='saved png';p.settings={...p.settings,engine:'native-png',dither:'none'};p.replayExternal={source:'photo',metadata:{version:'1.4.2'}};
  assert.throws(()=>p.args(true),/saved EPDOptimize PNG/);p.previewFrame=validHash;assert.equal(p.args(true).external.source,'photo');p.change('engine','native');assert.equal(p.args(true).external,undefined);
});

test('Colour24 browser obtains backend calibration, carries token and requires verified hash',async()=>{
  const p=panel(),calls=[];p.rpc=async(op,args)=>{calls.push([op,args]);if(op==='state')return state([d]);if(op==='recipe_profile')return {token:'b'.repeat(64),palette:[]};return {preview:'server',frame_sha256:validHash}};
  await p.refresh();mockEpd(p);p.epdSettings.palette='colour24:';p.tab='epd';p.render();assert.match(p.shadowRoot.innerHTML,/Colour24 — firmware/);
  await p.renderEpd();assert.equal(calls.at(-2)[0],'recipe_profile');const a=p.epdSendArgs();assert.equal(a.settings.mode,'colour24');assert.equal(a.settings.engine,'colour24-recipe');assert.equal(a.settings.recipe_token,'b'.repeat(64));assert.equal(a.expected_frame,validHash);
  p.epdSettings.refine=true;assert.throws(()=>p.epdSendArgs(),/Render and validate/);
});
test('four-path lab uses one fitted reference and preserves exact send arguments',async()=>{
  const p=panel(),calls=[];p.rpc=async(op,args)=>{calls.push([op,args]);if(op==='state')return state([d]);if(op==='recipe_profile')return {token:'b'.repeat(64),palette:[]};if(op==='comparison_metrics')return Array.from({length:4},()=>({mean_delta_e76_blur2:1}));return {preview:'server',frame_sha256:validHash}};
  await p.refresh();mockEpd(p);await p.compareEpdLab();assert.equal(p.epdLab.length,4);assert.equal(p.labArgs(0).image,'reference');assert.equal(p.labArgs(1).settings.engine,'native-png');assert.equal(p.labArgs(2).settings.mode,'colour24');assert.equal(p.labArgs(3).settings.engine,'colour24-recipe');assert.equal(p.labArgs(3).expected_frame,validHash);assert.equal(p.labArgs(3).external.source,'iVBOR-source');
  p.tab='epd';p.render();assert.match(p.shadowRoot.innerHTML,/Four-path comparison/);p.epdSettings.preset='vivid';assert.throws(()=>p.labArgs(3),/Compare again/);
});

test('mixture chart uses validated recipe and never silently sends',async()=>{
 const p=panel(),calls=[];p.rpc=async(op,args)=>{calls.push([op,args]);if(op==='state')return state([d]);return {preview:'png',image:'recipe',settings:{engine:'colour24-recipe'},profile:{token:validHash},pairs:args.pairs,frame_sha256:validHash}};
 await p.refresh();p.epdSettings.palette='colour24:';p.tab='epd';p.render();assert.match(p.shadowRoot.innerHTML,/Mixture measurements/);await p.renderMixture([[0,1]]);assert.equal(p.mixtureArgs().expected_frame,validHash);assert.equal(calls.filter(([op])=>op==='send_start').length,0);p.epdSettings.palette='aitjcize';assert.throws(()=>p.mixtureArgs(),/Render mixture chart again/);
});

test('Gallery and Recipes expose navigation without favorites and hardware limitations',async()=>{
  const p=panel();p.rpc=async(op)=>op==='state'?state([d]):{collections:[{id:'g',name:'Album',kind:'gallery',count:1,pages:[{id:'1',label:'Photo',mode:'full'}]},{id:'r',name:'Recipe',kind:'recipe',count:1,pages:[{id:'2',label:'Ingredients',mode:'full'}]}],session:{collection:'r',index:0,playing:false,confirmed:true},candidates:['event.button_1'],buttons:{previous:'event.button_1'},hardware:{partial_reason:'full refresh only'}};
  await p.refresh();p.tab='gallery';await p.refreshPages();assert.match(p.shadowRoot.innerHTML,/Create album/);assert.match(p.shadowRoot.innerHTML,/event.button_1/);assert.match(p.shadowRoot.innerHTML,/full refresh only/);assert.match(p.shadowRoot.innerHTML,/Add saved experiment/);assert.doesNotMatch(p.shadowRoot.innerHTML,/Add favorite|Favoritar/);
  p.tab='recipes';await p.refreshPages();assert.match(p.shadowRoot.innerHTML,/Paginate and save/);assert.match(p.shadowRoot.innerHTML,/Ingredients \/ instructions/);assert.match(p.shadowRoot.innerHTML,/Kitchen timer/);assert.doesNotMatch(p.shadowRoot.innerHTML,/Create album/);
});

test('first opening Gallery or Recipes without collections completes and leaves navigation enabled',async()=>{
  const p=panel(),calls=[];p.rpc=async(op,args)=>{calls.push([op,args]);return op==='state'?state([d]):{collections:[],session:null,candidates:[],buttons:{},hardware:{}}};
  await p.refresh();
  for(const tab of ['gallery','recipes']){
    p.tab=tab;p.pageCollection=null;p.pagePreview=null;p.pagesInfo=null;
    await p.run(()=>p.refreshPages(),false);
    assert.equal(p.busy,false);assert.equal(p.failed,false);assert.match(p.shadowRoot.innerHTML,/No collections yet/);
    assert.doesNotMatch(p.shadowRoot.innerHTML,/alt="Page preview"/);assert.doesNotMatch(p.shadowRoot.innerHTML,/data-tab="photo"[^>]*disabled/);
  }
  assert.equal(calls.filter(([op])=>op==='pages_state').length,2);
});
test('empty collection, absent selection, stale preview and real preview all render safely',()=>{
  const p=panel();p.tab='gallery';p.pagesInfo={collections:[{id:'g',name:'Empty album',kind:'gallery',count:0,pages:[]}]};p.render();assert.match(p.shadowRoot.innerHTML,/No pages yet/);
  p.pagePreview={collection:'other',image:'old'};p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/alt="Page preview"/);
  p.pagePreview={collection:'g',image:'png'};p.render();assert.match(p.shadowRoot.innerHTML,/alt="Page preview" src="data:image\/png;base64,png"/);
  p.pagesInfo={collections:[]};p.pagePreview=null;p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/alt="Page preview"/);
});
test('initial render exception releases busy and allows retry',async()=>{
  const p=panel();let n=0;const render=p.render.bind(p);p.render=()=>{if(++n===1)throw new Error('test render failure');return render()};
  let called=false;await p.run(async()=>{called=true},false);assert.equal(called,false);assert.equal(p.busy,false);assert.equal(p.failed,true);assert.match(p.status,/test render failure/);
  await p.run(async()=>{called=true},false);assert.equal(called,true);assert.equal(p.busy,false);
});
test('pages state timeout and rejection remain recoverable without a reload',async()=>{
  const p=panel();p.tab='gallery';p.rpc=()=>new Promise(()=>{});const timed=p.timedRpc.bind(p);p.timedRpc=(op,args)=>timed(op,args,5);
  await p.run(()=>p.refreshPages(),false);assert.equal(p.busy,false);assert.match(p.status,/timed out/);
  p.rpc=async()=>{throw new Error('backend failure')};await p.run(()=>p.refreshPages(),false);assert.equal(p.busy,false);assert.match(p.status,/backend failure/);
  p.rpc=async()=>({collections:[],hardware:{}});await p.run(()=>p.refreshPages(),false);assert.equal(p.failed,false);assert.equal(p.busy,false);assert.match(p.shadowRoot.innerHTML,/No collections yet/);
});

test('direct slideshow targets selected non-empty album, with settings, not active recipe',async()=>{
 const p=panel();p.rpc=async()=>state([d]);await p.refresh();p.tab='gallery';p.pagesInfo={collections:[{id:'g',name:'Album',kind:'gallery',count:1,pages:[{id:'p',label:'Photo',mode:'full'}]},{id:'r',name:'Recipe',kind:'recipe',count:1,pages:[{id:'r1',label:'Ingredients',mode:'full'}]}],session:{collection:'r',index:0,playing:false,confirmed:true}};
 p.pageInterval=123;p.pageShuffle=true;p.pageWait=10;p.render();assert.match(p.shadowRoot.innerHTML,/Start slideshow/);assert.match(p.shadowRoot.innerHTML,/Ingredients \/ instructions/);assert.equal(p.pageCommandArgs('start').collection,'g');assert.equal(p.pageCommandArgs('start').interval,123);assert.equal(p.pageCommandArgs('start').shuffle,true);
 p.pendingSend='unknown';assert.throws(()=>p.pageCommandArgs('start'),/pending upload/);p.pendingSend=null;p.pagesInfo.collections[0].pages=[];assert.throws(()=>p.pageCommandArgs('start'),/Add a page/);p.render();assert.match(p.shadowRoot.innerHTML,/id="collectionstart" class="primary" disabled/);
});
test('thumbnails have bounded pagination, preserve absolute page indices and handle missing replies',async()=>{
 const p=panel();p.tab='gallery';const pages=Array.from({length:26},(_,i)=>({id:String(i),label:'Photo '+i,mode:'full'}));p.pagesInfo={collections:[{id:'g',kind:'gallery',name:'Album',count:26,pages}]};const calls=[];p.rpc=async(op,a)=>{calls.push(a);return pages.slice(a.offset,a.offset+a.limit).map(x=>({id:x.id,image:'AAAA'}))};
 await p.refreshThumbnails();p.render();assert.equal(calls[0].limit,12);assert.equal((p.shadowRoot.innerHTML.match(/class="page-thumb"/g)||[]).length,12);assert.doesNotMatch(p.shadowRoot.innerHTML,/data-pageopen="12"/);await p.refreshThumbnails();assert.equal(calls.length,1);
 p.pageListOffset=12;await p.refreshThumbnails();p.render();assert.equal(calls.at(-1).offset,12);assert.match(p.shadowRoot.innerHTML,/data-pageopen="12"/);assert.doesNotMatch(p.shadowRoot.innerHTML,/data-pageopen="0"/);
 p.pageListOffset=24;p.rpc=async()=>{throw new Error('test failure')};await p.refreshThumbnails();p.render();assert.match(p.shadowRoot.innerHTML,/Thumbnails unavailable/);assert.match(p.shadowRoot.innerHTML,/data-pageopen="25"/);
});

test('action-rendered documents are visible in Recipes and use document navigation',()=>{
  const p=panel();p.tab='recipes';p.pagesInfo={collections:[{id:'doc',kind:'document',name:'Shopping list',count:1,pages:[{id:'p',label:'1 · text',mode:'full'}]}],session:{collection:'doc',index:0,playing:false,confirmed:true}};
  p.pageCollection='doc';assert.equal(p.pageSelection().id,'doc');p.render();assert.match(p.shadowRoot.innerHTML,/Show document/);assert.match(p.shadowRoot.innerHTML,/First page/);assert.doesNotMatch(p.shadowRoot.innerHTML,/Resume slideshow/);
});

test('refresh discards stale preview when recurring render replaces a slot',async()=>{
  const p=panel();p.tab='recipes';p.pagePreview={collection:'doc',pageId:'old',image:'oldpng'};p.pageCollection='doc';p.refreshThumbnails=async()=>{};p.rpc=async()=>({collections:[{id:'doc',kind:'document',name:'Shopping list',count:1,pages:[{id:'new',label:'Text',mode:'full'}]}]});await p.refreshPages();assert.equal(p.pagePreview,null);
});

test('Recipes offers classic default and retains explicit Atkinson selection after rerender',()=>{
 const p=panel();p.tab='recipes';p.render();assert.match(p.shadowRoot.innerHTML,/id="recipefont"/);assert.match(p.shadowRoot.innerHTML,/value="classic" selected/);
 p.recipeFont='atkinson';p.render();assert.match(p.shadowRoot.innerHTML,/value="atkinson" selected/);assert.match(p.shadowRoot.innerHTML,/Atkinson Hyperlegible Next/);
});

test('Recipe refresh strategy and benchmark display accepted mode, temperature and approval; no partial write',async()=>{
  const p=panel();p.rpc=async()=>state([d]);await p.refresh();p.tab='recipes';
  p.pagesInfo={collections:[{id:'r',kind:'recipe',name:'Test',pages:[{id:'p1',label:'1',mode:'full'},{id:'p2',label:'2',mode:'full'}],count:2}],session:{collection:'r',index:1,confirmed:true,strategy:'quick',last_timing:{total_s:12},last_refresh:'full_quick',last_refresh_actual:'full_quick',last_panel_temperature:27},hardware:{modes:[{name:'faster_warm',within_window:true,min:25,max:30}]},benchmarks:[{id:'b',mode:'full_quick',actual:'full_quick',status:'sent',signature:'sig',total_s:12,panel_temperature:27,timing:{transport:'guarded-zlib-v2',transfer_callback_s:2,after_transfer_callback_s:8}}]};p.render();
  assert.match(p.shadowRoot.innerHTML,/value="quick" selected/);assert.match(p.shadowRoot.innerHTML,/value="partial"\s+disabled/);assert.match(p.shadowRoot.innerHTML,/accepted full_quick/);assert.match(p.shadowRoot.innerHTML,/Approve quality/);assert.match(p.shadowRoot.innerHTML,/Run one benchmark/);assert.match(p.shadowRoot.innerHTML,/faster_warm — sensor eligible/);
  assert.equal(p.pageCommandArgs('open').strategy,'quick');p.pageStrategy='experimental';assert.equal(p.pageCommandArgs('open').strategy,'experimental');
  assert.match(p.shadowRoot.innerHTML,/Preload recipe to device/);assert.match(p.shadowRoot.innerHTML,/Show stored page/);
  p.pagesInfo.benchmarks[0].timing.transport='guarded-zlib-v1';p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/data-refreshapprove=/);
  p.pagesInfo.session.last_refresh_actual=null;p.pagesInfo.benchmarks[0].actual=null;p.render();assert.match(p.shadowRoot.innerHTML,/accepted not reported/);assert.doesNotMatch(p.shadowRoot.innerHTML,/data-refreshapprove=/);
});
test('qualified carrier initialize offered only for selected authenticated blank store 2',async()=>{
  const p=panel();p.rpc=async()=>state([d]);await p.refresh();p.tab='recipes';p.pagesInfo={collections:[]};
  p.flashDevice='d1';p.flashResult={status:'read_qualified',carrier_write_candidate:true,stores:[{id:1,state:'incompatible',region_bytes:2097152,advertised_flags:['initialize']},{id:2,state:'blank',region_bytes:4194304,advertised_flags:['initialize']}]};
  p.render();assert.match(p.shadowRoot.innerHTML,/id="flashinit"/);
  p.flashResult.stores[1].state='available';p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/id="flashinit"/);
  p.flashResult.stores[1].state='blank';p.flashResult.carrier_write_candidate=false;p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/id="flashinit"/);
  p.flashResult.carrier_write_candidate=true;p.flashDevice='other';p.render();assert.doesNotMatch(p.shadowRoot.innerHTML,/id="flashinit"/);
});
