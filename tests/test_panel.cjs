/* Exercise the actual panel logic and generated markup with a minimal DOM double. */
const {test}=require('node:test');const assert=require('node:assert/strict');
const fs=require('node:fs');const vm=require('node:vm');
function panel(){
  let C;const shadow={innerHTML:'',getElementById(){return null},querySelectorAll(){return []}};
  vm.runInNewContext(fs.readFileSync('custom_components/epaper_studio/frontend/panel.js','utf8'),{
    HTMLElement:class{attachShadow(){this.shadowRoot=shadow}},customElements:{get(){},define(_,cls){C=cls}},setInterval,clearInterval,setTimeout,clearTimeout,crypto:require("node:crypto").webcrypto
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
