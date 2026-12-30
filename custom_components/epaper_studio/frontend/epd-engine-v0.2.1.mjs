/* Independent adapter for the unmodified upstream EPDOptimize distribution. */
import * as EPD from './epdoptimize-1.4.2/index.mjs';
export const VERSION='1.4.2';
export const PALETTES={aitjcize:EPD.aitjcizeSpectra6Palette,spectra6:EPD.spectra6Palette,boeber:EPD.spectra6BoeberPalette,legacy:EPD.spectra6legacyPalette,ideal:EPD.spectra6OriginalPalette};
export const DEFAULTS=Object.freeze({palette:'aitjcize',preset:'balanced',algorithm:'preset',matching:'preset',fit:'cover',rotation:0,engine:'auto',serpentine:true});
export const PRESETS=['auto',...EPD.getProcessingPresetNames()];
export const ALGORITHMS=['preset','floydSteinberg','burkes','stucki','jarvisJudiceNinke','sierra3','sierra2','atkinson','blueNoise','ordered','simple2D','riemersma','quantizationOnly'];
const NATIVE=['#000000','#ffffff','#ffff00','#ff0000','#0000ff','#00ff00'];
const NAMES=['black','white','yellow','red','blue','green'];
const MAX=5*1024*1024,MAX_PIXELS=25_000_000;
const hex=rgb=>'#'+rgb.map(v=>v.toString(16).padStart(2,'0')).join('');
export function resolvePalette(name,rgb){
  if(name.startsWith('custom:')){
    if(!Array.isArray(rgb)||rgb.length!==6||rgb.some(c=>!Array.isArray(c)||c.length!==3||c.some(v=>!Number.isInteger(v)||v<0||v>255)))throw new Error('Invalid six-colour calibration');
    const palette=rgb.map((c,i)=>({name:NAMES[i],color:hex(c),deviceColor:NATIVE[i]}));
    if(new Set(palette.map(c=>c.color)).size!==6)throw new Error('Calibration contains duplicate colours');
    return palette;
  }
  if(!Object.hasOwn(PALETTES,name))throw new Error('Unknown EPDOptimize palette');
  return PALETTES[name].map(p=>({...p}));
}
export function validate(options,width,height){
  const s={...DEFAULTS,...options};
  if(!Number.isInteger(width)||!Number.isInteger(height)||width<1||height<1||width*height>2_000_000||Math.max(width,height)>2400)throw new Error('Unsupported display dimensions');
  if(typeof s.palette!=='string'||s.palette.length>100||!PRESETS.includes(s.preset)||!ALGORITHMS.includes(s.algorithm)||!['preset','rgb','lab','chroma'].includes(s.matching)||!['contain','cover','stretch'].includes(s.fit)||![0,90,180,270].includes(s.rotation)||!['auto','js','wasm'].includes(s.engine)||typeof s.serpentine!=='boolean')throw new Error('Invalid EPDOptimize settings');
  return s;
}
export function geometry(sw,sh,width,height,fit,rotation){
  const quarter=rotation===90||rotation===270;
  const rw=quarter?sh:sw,rh=quarter?sw:sh;
  const sx=width/rw,sy=height/rh;
  const scale=fit==='contain'?Math.min(sx,sy):Math.max(sx,sy);
  return {dw:sw*(fit==='stretch'?(quarter?sy:sx):scale),dh:sh*(fit==='stretch'?(quarter?sx:sy):scale)};
}
function canvas(w,h){const c=document.createElement('canvas');c.width=w;c.height=h;return c;}
export function fitImage(image,width,height,s){
  const sw=image.naturalWidth||image.width,sh=image.naturalHeight||image.height;
  if(!sw||!sh||sw*sh>MAX_PIXELS)throw new Error('Use an image up to 25 megapixels');
  const {dw,dh}=geometry(sw,sh,width,height,s.fit,s.rotation);
  const c=canvas(width,height),ctx=c.getContext('2d',{alpha:false,willReadFrequently:true});
  ctx.fillStyle='#ffffff';ctx.fillRect(0,0,width,height);ctx.imageSmoothingQuality='high';
  ctx.translate(width/2,height/2);ctx.rotate(s.rotation*Math.PI/180);ctx.drawImage(image,-dw/2,-dh/2,dw,dh);ctx.setTransform(1,0,0,1,0,0);
  return c;
}
export function assertNative(c){
  const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
  const allowed=new Set(NATIVE.map(x=>parseInt(x.slice(1),16)));
  for(let i=0;i<d.length;i+=4)if(d[i+3]!==255||!allowed.has((d[i]<<16)|(d[i+1]<<8)|d[i+2]))throw new Error('EPDOptimize returned a non-native device colour; no upload');
}
export function assertMapping(estimated,device,palette){
  const a=estimated.getContext('2d').getImageData(0,0,estimated.width,estimated.height).data;
  const b=device.getContext('2d').getImageData(0,0,device.width,device.height).data;
  const map=new Map(palette.map(x=>[parseInt(x.color.slice(1),16),parseInt(x.deviceColor.slice(1),16)]));
  for(let i=0;i<a.length;i+=4)if(map.get((a[i]<<16)|(a[i+1]<<8)|a[i+2])!==((b[i]<<16)|(b[i+1]<<8)|b[i+2]))throw new Error('EPDOptimize calibrated-to-device mapping mismatch; no upload');
}
export async function renderCanvas(source,options,rgb,profile=null){
  const s=validate(options,source.width,source.height),recipe=s.palette.startsWith('colour24:');
  const palette=recipe?validateRecipeProfile(profile):resolvePalette(s.palette,rgb);
  if(recipe&&(source.width!==800||source.height!==480||typeof s.refine!=='boolean'||(s.edge!==undefined&&typeof s.edge!=='boolean')||(s.compress!==undefined&&typeof s.compress!=='boolean')))throw new Error('Colour24 requires an 800×480 profile and explicit refinement setting');
  const recommendation=s.preset==='auto'?EPD.suggestCanvasProcessingOptions(source,palette):null;
  let opts=recommendation?{...recommendation.ditherOptions}:{processingPreset:s.preset};
  opts={...opts,palette,processingEngine:s.engine,serpentine:s.serpentine};
  if(s.algorithm!=='preset'){
    if(['blueNoise','ordered','simple2D','riemersma','quantizationOnly'].includes(s.algorithm))opts.ditheringType=s.algorithm;
    else Object.assign(opts,{ditheringType:'errorDiffusion',errorDiffusionMatrix:s.algorithm});
  }
  if(s.matching!=='preset')opts.colorMatching=s.matching;
  if(recipe&&s.compress)opts.dynamicRangeCompression={mode:'display',strength:1};
  if(recipe&&s.edge)opts.edgePreservation={enabled:true,strength:.35};
  const estimated=canvas(source.width,source.height),device=canvas(source.width,source.height);
  if(!await EPD.ditherImage(source,estimated,opts))throw new Error('EPDOptimize returned no image');
  if(recipe&&s.refine)refineBlocks(source,estimated,palette);
  EPD.replaceColors(estimated,device,palette);if(recipe)assertRecipes(device);else assertNative(device);assertMapping(estimated,device,palette);
  const png=c=>c.toDataURL('image/png').split(',')[1];
  const result={preview:png(estimated),device_png:png(device),reference:png(source),metadata:{version:VERSION,settings:s,palette,effective_options:JSON.parse(JSON.stringify(opts)),width:source.width,height:source.height,...(recipe?{recipe_token:profile.token}:{})},reasons:recommendation?.reasons||[]};
  estimated.width=device.width=0;
  return result;
}
export async function renderPhoto(base64,mime,width,height,options,rgb,profile=null){
  const s=validate(options,width,height);
  if(typeof base64!=='string'||!base64||base64.length>Math.ceil(MAX/3)*4||!['image/jpeg','image/png','image/webp'].includes(mime))throw new Error('Choose a JPEG, PNG or WebP under 5 MiB');
  const image=new Image();image.src=`data:${mime};base64,${base64}`;
  await image.decode();
  let source;
  try{source=fitImage(image,width,height,s);return await renderCanvas(source,s,rgb,profile);}
  finally{if(source)source.width=source.height=0;image.src='';}
}

// A recipe marker is an index, not an actual ink code. The HA reconstructs
// all three passes from its own validated calibration, never from JS bytes.
export function validateRecipeProfile(profile){
  if(!profile||!/^([0-9a-f]{64})$/.test(profile.token)||!Array.isArray(profile.palette)||profile.palette.length!==24)throw new Error('Colour24 needs the display calibration from Home Assistant');
  const p=profile.palette;
  if(p.some((c,i)=>c.name!==`recipe${String(i).padStart(2,'0')}`||!/^#[0-9a-f]{6}$/.test(c.color)||c.deviceColor!==`#0100${i.toString(16).padStart(2,'0')}`)||new Set(p.map(c=>c.color)).size!==24)throw new Error('Invalid Colour24 calibration entries');
  return p.map(c=>({...c}));
}
export function assertRecipes(c){
  const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
  for(let i=0;i<d.length;i+=4)if(d[i]!==1||d[i+1]!==0||d[i+2]>=24||d[i+3]!==255)throw new Error('Invalid Colour24 recipe marker');
}
// Experimental bounded direct local search. Minimise a 2×2 linear-light
// block mean error plus per-pixel error. Each accepted replacement decreases
// this surrogate objective; this is not full DBS or physical colorimetry.
export function refineBlocks(source,estimated,palette){
  const w=source.width,h=source.height,a=source.getContext('2d').getImageData(0,0,w,h),ctx=estimated.getContext('2d'),b=ctx.getImageData(0,0,w,h);
  const lin=Array.from({length:256},(_,i)=>i/255<=.04045?i/255/12.92:((i/255+.055)/1.055)**2.4);
  const rgb=palette.map(p=>[1,3,5].map(i=>parseInt(p.color.slice(i,i+2),16))),colors=rgb.map(c=>c.map(x=>lin[x]));
  const lookup=new Map(rgb.map((c,i)=>[(c[0]<<16)|(c[1]<<8)|c[2],i]));
  const sq=(a,b,c)=>a*a+b*b+c*c;
  let changed=0;
  for(let y=0;y+1<h;y+=2)for(let x=0;x+1<w;x+=2){
    const positions=[(y*w+x)*4,(y*w+x+1)*4,((y+1)*w+x)*4,((y+1)*w+x+1)*4];
    const indices=positions.map(i=>lookup.get((b.data[i]<<16)|(b.data[i+1]<<8)|b.data[i+2]));
    if(indices.some(i=>i===undefined))throw new Error('Non-palette pixel before local search');
    const target=positions.map(i=>[lin[a.data[i]],lin[a.data[i+1]],lin[a.data[i+2]]]);
    const error=[0,0,0];for(let j=0;j<4;j++)for(let k=0;k<3;k++)error[k]+=(colors[indices[j]][k]-target[j][k])/4;
    for(let j=0;j<4;j++){
      const old=colors[indices[j]],t=target[j];let best=indices[j],bestCost=sq(...error)+.12*sq(old[0]-t[0],old[1]-t[1],old[2]-t[2]);
      for(let i=0;i<colors.length;i++){const c=colors[i],cost=sq(error[0]+(c[0]-old[0])/4,error[1]+(c[1]-old[1])/4,error[2]+(c[2]-old[2])/4)+.12*sq(c[0]-t[0],c[1]-t[1],c[2]-t[2]);if(cost<bestCost-1e-10){best=i;bestCost=cost;}}
      if(best!==indices[j]){for(let k=0;k<3;k++){error[k]+=(colors[best][k]-old[k])/4;b.data[positions[j]+k]=rgb[best][k];}changed++;}
    }
  }
  ctx.putImageData(b,0,0);return changed;
}
