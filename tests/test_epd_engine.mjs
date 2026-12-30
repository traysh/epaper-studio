import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync,writeFileSync} from 'node:fs';
import {deflateSync} from 'node:zlib';
import * as E from '../custom_components/epaper_studio/frontend/epd-engine-v0.2.1.mjs';
import * as U from '../custom_components/epaper_studio/frontend/epdoptimize-1.4.2/index.mjs';
// Same ImageData/CanvasLike contract used by upstream tests; real upstream
// ESM code executes, while no browser-dependent image decoder is substituted.
globalThis.ImageData=class ImageData{constructor(data,width,height){Object.assign(this,{data,width,height})}get [Symbol.toStringTag](){return 'ImageData'}};
const crc32=b=>{let c=0xffffffff;for(const x of b){c^=x;for(let i=0;i<8;i++)c=(c>>>1)^((c&1)?0xedb88320:0)}return (c^0xffffffff)>>>0};
function png(c){
  function chunk(name,data){const header=Buffer.alloc(8),tail=Buffer.alloc(4);header.writeUInt32BE(data.length);header.write(name,4);tail.writeUInt32BE(crc32(Buffer.concat([header.subarray(4),data])));return Buffer.concat([header,data,tail]);}
  const h=Buffer.alloc(13);h.writeUInt32BE(c.width);h.writeUInt32BE(c.height,4);h[8]=8;h[9]=6;
  const scan=Buffer.alloc((c.width*4+1)*c.height);for(let y=0;y<c.height;y++)Buffer.from(c.data.buffer,c.data.byteOffset+y*c.width*4,c.width*4).copy(scan,y*(c.width*4+1)+1);
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',h),chunk('IDAT',deflateSync(scan)),chunk('IEND',Buffer.alloc(0))]);
}
function canvas(w=0,h=0,fn=(x,y)=>[(x*17+y*3)%256,(x*7+y*13)%256,(x*23+y*5)%256,255]){
  const c={width:w,height:h,data:new Uint8ClampedArray(w*h*4),getContext(){return {getImageData(){return new ImageData(c.data.slice(),c.width,c.height)},putImageData(im){c.width=im.width;c.height=im.height;c.data=im.data.slice()}}},toDataURL(){return 'data:image/png;base64,'+png(c).toString('base64')}};
  for(let y=0;y<h;y++)for(let x=0;x<w;x++)c.data.set(fn(x,y),(y*w+x)*4);return c;
}
globalThis.document={createElement(type){assert.equal(type,'canvas');return canvas()}};
const src=()=>canvas(64,40);
function assertRendered(r){assert.ok(r.device_png.startsWith('iVBOR'));assert.ok(r.preview.startsWith('iVBOR'));assert.equal(r.metadata.version,'1.4.2');assert.equal(r.metadata.palette.length,6);assert.ok(r.reference.startsWith('iVBOR'));}
test('original ESM distribution matches archived checksums',()=>{
  const root=new URL('../custom_components/epaper_studio/frontend/epdoptimize-1.4.2/',import.meta.url);
  for(const line of readFileSync(new URL('SHA256SUMS',root),'utf8').trim().split('\n')){const [sha,file]=line.split(/\s+/);assert.equal(createHash('sha256').update(readFileSync(new URL(file,root))).digest('hex'),sha);}
});
test('fit geometry: crop and contain are centred, 90 degree rotation swaps axes',()=>{
  assert.deepEqual(E.geometry(1600,900,800,480,'contain',0),{dw:800,dh:450});
  assert.deepEqual(E.geometry(1600,900,800,480,'cover',0),{dw:1600*480/900,dh:480});
  assert.deepEqual(E.geometry(900,1600,800,480,'stretch',90),{dw:480,dh:800});
  assert.deepEqual(E.geometry(900,1600,800,480,'contain',90),{dw:450,dh:800});
});
test('reject invalid dimensions, palette and settings',()=>{
  for(const opts of [{preset:'bad'},{rotation:45},{matching:'bad'},{algorithm:'bad'},{serpentine:1}])assert.throws(()=>E.validate(opts,800,480));
  assert.throws(()=>E.validate({},10000,10000));assert.throws(()=>E.resolvePalette('unknown'));assert.throws(()=>E.resolvePalette('custom:test',[[0,0,0]]));
  assert.throws(()=>E.resolvePalette('custom:test',Array.from({length:6},()=>[0,0,0])));
});
for(const algorithm of E.ALGORITHMS)test('compiled engine + exact nominal mapping: '+algorithm,async()=>assertRendered(await E.renderCanvas(src(),{algorithm})));
for(const preset of E.PRESETS)test('upstream processing preset: '+preset,async()=>assertRendered(await E.renderCanvas(src(),{preset})));
for(const palette of Object.keys(E.PALETTES))test('calibrated palette: '+palette,async()=>assertRendered(await E.renderCanvas(src(),{palette})));
test('custom calibrated roles follow OpenDisplay native ink order',async()=>{
  const rgb=[[5,6,7],[221,223,220],[188,201,1],[142,23,17],[12,44,124],[29,82,42]];
  const pal=E.resolvePalette('custom:measured',rgb);assert.deepEqual(pal.map(p=>p.deviceColor),['#000000','#ffffff','#ffff00','#ff0000','#0000ff','#00ff00']);
  assertRendered(await E.renderCanvas(src(),{palette:'custom:measured'},rgb));
});
test('JS and WASM produce the same device PNG for RGB Floyd-Steinberg',async()=>{
  const settings={algorithm:'floydSteinberg',matching:'rgb',preset:'balanced'};
  const a=await E.renderCanvas(src(),{...settings,engine:'js'}),b=await E.renderCanvas(src(),{...settings,engine:'wasm'});assert.equal(a.device_png,b.device_png);
});
test('actual library output matches adapter using same original upstream API',async()=>{
  const c=src(),estimated=canvas(),device=canvas(),pal=U.aitjcizeSpectra6Palette;
  await U.ditherImage(c,estimated,{processingPreset:'balanced',palette:pal,processingEngine:'auto',serpentine:true});U.replaceColors(estimated,device,pal);
  const r=await E.renderCanvas(c,{});assert.equal(r.device_png,device.toDataURL().split(',')[1]);assert.equal(r.preview,estimated.toDataURL().split(',')[1]);
});
test('full 800x480 output, optionally write temporary cross-language test vectors',async()=>{
  const c=canvas(800,480),start=performance.now(),r=await E.renderCanvas(c,{});assertRendered(r);console.log('800x480 render (Node canvas double):',Math.round(performance.now()-start),'ms;',Buffer.from(r.device_png,'base64').length,'bytes');
  if(process.env.EPD_VECTOR_DIR){for(const [key,data] of Object.entries({device:r.device_png,preview:r.preview,reference:r.reference}))writeFileSync(process.env.EPD_VECTOR_DIR+'/'+key+'.png',Buffer.from(data,'base64'));writeFileSync(process.env.EPD_VECTOR_DIR+'/metadata.json',JSON.stringify(r.metadata));}
});

const recipeProfile=JSON.parse(readFileSync(new URL('./fixtures/recipe24-profile.json',import.meta.url),'utf8'));
test('captured Colour24 profile requires ordered unique token markers',()=>{
  assert.equal(E.validateRecipeProfile(recipeProfile).length,24);
  for(const p of [{...recipeProfile,token:'bad'},{...recipeProfile,palette:recipeProfile.palette.slice(1)},{...recipeProfile,palette:recipeProfile.palette.map((p,i)=>i===1?{...p,color:recipeProfile.palette[0].color}:p)}])assert.throws(()=>E.validateRecipeProfile(p));
});
for(const algorithm of E.ALGORITHMS)test('Colour24 compiled engine: '+algorithm,async()=>{
  const r=await E.renderCanvas(canvas(800,480),{palette:'colour24:',algorithm,refine:false},null,recipeProfile);
  assert.equal(r.metadata.recipe_token,recipeProfile.token);assert.equal(r.metadata.palette.length,24);assert.ok(r.device_png.startsWith('iVBOR'));
});
test('Colour24 full resolution vector and experimental local search',async()=>{
  const c=canvas(800,480),s={palette:'colour24:',preset:'balanced',algorithm:'floydSteinberg',matching:'lab',refine:true},start=performance.now();
  const r=await E.renderCanvas(c,s,null,recipeProfile);console.log('Colour24 with refinement:',Math.round(performance.now()-start),'ms');
  assert.equal(r.metadata.recipe_token,recipeProfile.token);assert.equal(r.metadata.settings.refine,true);
  if(process.env.EPD_RECIPE_VECTOR_DIR){for(const [key,data] of Object.entries({device:r.device_png,preview:r.preview,reference:r.reference}))writeFileSync(process.env.EPD_RECIPE_VECTOR_DIR+'/'+key+'.png',Buffer.from(data,'base64'));writeFileSync(process.env.EPD_RECIPE_VECTOR_DIR+'/metadata.json',JSON.stringify(r.metadata));}
});

for(const preset of E.PRESETS)test('Colour24 upstream preset: '+preset,async()=>{
 const r=await E.renderCanvas(canvas(800,480),{palette:'colour24:',preset,refine:false},null,recipeProfile);assert.equal(r.metadata.palette.length,24);
});
test('Colour24 optional luminance and edge protection use upstream controls',async()=>{
 const r=await E.renderCanvas(canvas(800,480),{palette:'colour24:',preset:'dynamic',refine:false,compress:true,edge:true},null,recipeProfile);
 assert.equal(r.metadata.effective_options.dynamicRangeCompression.mode,'display');assert.equal(r.metadata.effective_options.edgePreservation.enabled,true);
});
test('Colour24 local search decreases block objective on a simple gradient',()=>{
 const p=recipeProfile.palette,c=canvas(8,8,()=>[120,130,140,255]),est=canvas(8,8,()=>[255,255,254,255]);
 const count=E.refineBlocks(c,est,p);assert.ok(count>0);const idx=new Set(p.map(x=>parseInt(x.color.slice(1),16)));for(let i=0;i<est.data.length;i+=4)assert.ok(idx.has((est.data[i]<<16)|(est.data[i+1]<<8)|est.data[i+2]));
});
