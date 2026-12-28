/* Exercise the actual panel logic and generated markup with a minimal DOM double. */
const {test}=require('node:test');const assert=require('node:assert/strict');
const fs=require('node:fs');const vm=require('node:vm');
function panel(){
  let C;const shadow={innerHTML:'',getElementById(){return null},querySelectorAll(){return []}};
  vm.runInNewContext(fs.readFileSync('custom_components/epaper_studio/frontend/panel.js','utf8'),{
    HTMLElement:class{attachShadow(){this.shadowRoot=shadow}},customElements:{get(){},define(_,cls){C=cls}},setInterval,clearInterval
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
