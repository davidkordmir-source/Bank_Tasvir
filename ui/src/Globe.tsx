import {reducedMotion} from './dream';
import {useEffect, useRef, useState} from 'react';
import {Earth, MapPinned, Minus, Plus, RotateCw, Scan, X} from 'lucide-react';
import {api, type Bounds, type Photo} from './model';
import './globe.css';

type Camera = {lon:number;lat:number;scale:number};
type Props = {photos:Photo[]; initial?:Photo; close:()=>void; open:(photo:Photo)=>void};
type Pin = {x:number; y:number; id:number};
type Base = {custom:boolean; name:string; bounds:Bounds};
const home = {lon:43,lat:28,scale:1};
const rad = Math.PI/180;
const wrap = (degrees:number) => ((degrees+180)%360+360)%360-180;
const clamp = (n:number,min:number,max:number) => Math.max(min,Math.min(max,n));
function eligible(p:Photo) {
  return p.mappable === true && p.sample == null && !p.manual && !p.error && p.lon!=null && p.lat!=null && p.crs &&
    (!p.geo_state || p.geo_state==='native') && [p.west,p.east,p.south,p.north].every(Number.isFinite);
}
function fit([w,s,e,n]:Bounds):Camera {
  const span = e<w ? e+360-w : e-w;
  const lat = (s+n)/2;
  return {lon:wrap(w+span/2), lat, scale:1.57/(rad*Math.max(1e-9,n-s,span*Math.cos(lat*rad)))};
}
function extent(p:Photo):Bounds { return [p.west,p.south,p.east,p.north]; }

// In motion draw only a small, local Blue Marble sphere. The idle renderer
// projects the selected, version-checked rasters and optional DEM in Python.
function preview(canvas:HTMLCanvasElement, earth:ImageData, camera:Camera) {
  const n = 248, ctx = canvas.getContext('2d')!;
  canvas.width = canvas.height = n;
  const out = ctx.createImageData(n,n), a=out.data;
  const {data:b,width,height}=earth;
  const s=Math.sin(camera.lat*rad), c=Math.cos(camera.lat*rad);
  for (let j=0;j<n;j++) {
    const y=(n-2*j-1)/(n*camera.scale);
    for (let i=0;i<n;i++) {
      const x=(2*i+1-n)/(n*camera.scale), z2=1-x*x-y*y;
      if (z2<0) continue;
      const z=Math.sqrt(z2);
      const lon=wrap(camera.lon+Math.atan2(x,z*c-y*s)/rad);
      const lat=Math.asin(clamp(z*s+y*c,-1,1))/rad;
      const u=Math.min(width-1,Math.floor((180+lon)*width/360));
      const v=Math.min(height-1,Math.floor((90-lat)*height/180));
      const l=4*(u+v*width), k=4*(i+j*n);
      const f=.53+.47*z, glow=(1-z)**4;
      a[k]=b[l]*f+glow*60;
      a[k+1]=b[l+1]*f+glow*152;
      a[k+2]=b[l+2]*f+glow*210;
      a[k+3]=255;
    }
  }
  ctx.putImageData(out,0,0);
}

function markers(canvas:HTMLCanvasElement, rows:Photo[], camera:Camera, selected?:number):Pin[] {
  const ctx=canvas.getContext('2d')!, n=canvas.width;
  const pins:Pin[]=[];
  if (camera.scale>8) return pins;
  const s=Math.sin(camera.lat*rad), c=Math.cos(camera.lat*rad);
  for (const row of [...rows].sort((a,b)=>Number(a.id===selected)-Number(b.id===selected))) {
    const lon=(row.lon!-camera.lon)*rad, lat=row.lat!*rad;
    const x=Math.cos(lat)*Math.sin(lon), y=c*Math.sin(lat)-s*Math.cos(lat)*Math.cos(lon);
    const z=s*Math.sin(lat)+c*Math.cos(lat)*Math.cos(lon);
    if (z<=0 || Math.max(Math.abs(x),Math.abs(y))*camera.scale>=1) continue;
    const u=.5+x*.5*camera.scale, v=.5-y*.5*camera.scale;
    pins.push({x:u,y:v,id:row.id});
    ctx.beginPath();
    ctx.arc(u*n,v*n,n*.0078,0,Math.PI*2);
    ctx.fillStyle=row.id===selected ? '#ffbc51' : '#00b9b2';
    ctx.strokeStyle='#f2fff9';
    ctx.lineWidth=n*.0026;
    ctx.fill();ctx.stroke();
  }
  return pins;
}

export function GlobeDialog({photos,initial,close,open}:Props) {
  const [rows,setRows] = useState(()=>[...new Map([...(initial?[initial]:[]),...photos.slice(0,72)]
    .filter(eligible).map(p=>[p.id,p])).values()]);
  const [photo,setPhoto]=useState(initial && eligible(initial)?initial:undefined);
  const [dem,setDem]=useState<Photo>();
  const [bearing,setBearing]=useState(0);
  const [camera,setCamera]=useState<Camera>(()=>photo ? {lon:photo.lon!,lat:photo.lat!,scale:1}:home);
  const [base,setBase]=useState<Base>();
  const [earth,setEarth]=useState<ImageData>();
  const [loaded,setLoaded]=useState(false);
  const [status,setStatus]=useState('آماده‌سازی نما…');
  const panel=useRef<HTMLDialogElement>(null);
  const canvas=useRef<HTMLCanvasElement>(null);
  const anim=useRef(0);
  const pins=useRef<Pin[]>([]);
  const target=useRef<Camera>(camera);
  const press=useRef<{x:number;y:number;anchorX:number;anchorY:number;id:number}|null>(null);

  useEffect(()=>{
    const dialog = panel.current!;
    dialog.showModal();
    canvas.current?.focus();
    const ctrl = new AbortController();
    const signal = ctrl.signal;
    const config=api<Base>('basemap',undefined,signal).then(setBase);
    const board=api<Array<Photo & {available:boolean}>>('board',undefined,signal).then(entries=>{
      if (!signal.aborted) setRows(prev=>[...new Map([...prev,...entries.filter(p=>p.available && eligible(p))]
        .map(p=>[p.id,p])).values()]);
    });
    const texture=fetch('/data/bmng.jpg',{signal}).then(r=>r.blob())
      .then(blob=>createImageBitmap(blob,{resizeWidth:2048,resizeHeight:1024,resizeQuality:'high'}))
      .then(bitmap=>{
        try {
          if (signal.aborted) return;
          const c=document.createElement('canvas');
          c.width=2048;c.height=1024;
          const ctx=c.getContext('2d')!;
          ctx.drawImage(bitmap,0,0,c.width,c.height);
          setEarth(ctx.getImageData(0,0,c.width,c.height));
        } finally {bitmap.close();}
      }).catch(()=>{}); // Full rendering also works without the interactive texture.
    Promise.allSettled([config,board,texture]).then(()=>{if (!signal.aborted) setLoaded(true);});
    return ()=>{ctrl.abort();cancelAnimationFrame(anim.current);dialog.close();};
  },[]);

  useEffect(()=>{
    if (!loaded) return;
    const surface=canvas.current!;
    setStatus('در حال ترسیم لایه‌های محلی…');
    pins.current=[];
    if (earth) {
      preview(surface,earth,camera);
      if (!dem) pins.current=markers(surface,rows,camera,photo?.id);
    }
    const ctrl=new AbortController();
    const signal=ctrl.signal;
    const timer=window.setTimeout(async()=>{
      try {
        const params=new URLSearchParams({
          lon:String(camera.lon),lat:String(camera.lat),scale:String(camera.scale),bearing:String(bearing),
        });
        if (photo) params.set('id',String(photo.id));
        if (dem) params.set('dem',String(dem.id));
        const response=await fetch('/api/globe?'+params,{signal});
        if (!response.ok) throw Error((await response.json()).error || 'خطا در بازسازی نما');
        const bitmap=await createImageBitmap(await response.blob());
        try {
          if (signal.aborted) return;
          surface.width=bitmap.width;surface.height=bitmap.height;
          surface.getContext('2d')!.drawImage(bitmap,0,0);
          if (!dem) pins.current=markers(surface,rows,camera,photo?.id);
          setStatus(dem ? 'زمین‌نما  ·  جهت '+bearing+'°' : 'نمای کروی  ·  '+(base?.name || 'Blue Marble'));
        } finally {bitmap.close();}
      } catch(e) {
        if (!signal.aborted) setStatus(e instanceof Error ? e.message : 'امکان نمایش نیست.');
      }
    },155);
    return ()=>{clearTimeout(timer);ctrl.abort();};
  },[loaded,earth,base,camera,bearing,photo,dem,rows]);

  function stop() {cancelAnimationFrame(anim.current);target.current=camera;}
  function move(next:Camera,terrain=!!dem) {
    stop();
    const end={...next,scale:clamp(next.scale,terrain?8:1,2000000)};
    target.current=end;
    if (reducedMotion()) return setCamera(end);
    const start=performance.now();
    function frame(now:number) {
      const t=1-(1-clamp((now-start)/260,0,1))**3;
      if(t>=1 || reducedMotion()) return setCamera(end);
      setCamera({lon:wrap(camera.lon+t*wrap(end.lon-camera.lon)),lat:camera.lat+(end.lat-camera.lat)*t,
        scale:camera.scale*(end.scale/camera.scale)**t});
      anim.current=requestAnimationFrame(frame);
    }
    anim.current=requestAnimationFrame(frame);
  }
  function zoom(factor:number) {move({...target.current,scale:target.current.scale*factor});}
  function pan(dx:number,dy:number) {
    stop();
    const step=2/(rad*canvas.current!.clientWidth*camera.scale), a=bearing*rad;
    const next={lon:wrap(camera.lon-(dx*Math.cos(a)-dy*Math.sin(a))*step/Math.max(.01,Math.cos(rad*camera.lat))),
      lat:clamp(camera.lat+(dy*Math.cos(a)+dx*Math.sin(a))*step,-90,90),scale:camera.scale};
    target.current=next;
    setCamera(next);
  }
  function reset() {setDem(undefined);setBearing(0);move(home,false);}
  function focus(p:Photo) {setPhoto(p);move(fit(extent(p)));}
  return <dialog className="earth-shell" dir="rtl" ref={panel} aria-labelledby="earth-title"
    onCancel={ev=>{ev.preventDefault();close();}} onKeyDown={e=>e.stopPropagation()}>
    <section className="earth-tools">
      <div className="earth-row"><span className="earth-caption">بانک تصویر / کاوش آفلاین</span>
        <button onClick={close} aria-label="بستن کره"><X size={18}/></button></div>
      <h2 id="earth-title">کرهٔ سه‌بعدی</h2>
      <p role="status">{status}</p>
      <label>تصویر زمین‌مرجع · صفحه و میز کار
        <select value={photo?.id??''} onChange={e=>setPhoto(rows.find(p=>p.id===+e.target.value))}>
          <option value="">فقط نقشهٔ پایه</option>
          {rows.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <div className="earth-row">
        <button disabled={!photo} onClick={()=>photo && focus(photo)}><MapPinned size={16}/> نمای تصویر</button>
        <button disabled={!photo} className="earth-detail" onClick={()=>photo && open(photo)}><Scan size={16}/> جزئیات</button>
      </div>
      <label>مدل ارتفاع محلی · DEM
        <select value={dem?.id??''} onChange={e=>{
          const d=rows.find(p=>p.id===+e.target.value);
          setDem(d);setBearing(0);
          if (d) move(fit(extent(d)),true);
        }}>
          <option value="">خاموش  ·  سطح کروی</option>
          {rows.filter(p=>p.bands===1).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <p>فقط فایل ارتفاع تک‌باند بر حسب متر را برگزینید. دید مایل ۳۵° با بزرگ‌نمایی عمودی ۲ برابر.</p>
      <button disabled={!dem} onClick={()=>setBearing((bearing+45)%360)}><RotateCw size={16}/>چرخش زمین‌نما ۴۵°</button>
      <output dir="ltr">{camera.lat.toFixed(4)}° · {camera.lon.toFixed(4)}° / {camera.scale.toFixed(1)}×</output>
      <div className="earth-row">
        <button onClick={()=>zoom(1.65)} aria-label="بزرگ‌نمایی کره"><Plus size={17}/></button>
        <button onClick={()=>zoom(1/1.65)} aria-label="کوچک‌نمایی کره"><Minus size={17}/></button>
        <button onClick={reset}><Earth size={17}/>جهان</button>
      </div>
      {base?.custom && <button onClick={()=>{setPhoto(undefined);setDem(undefined);setBearing(0);move(fit(base.bounds),false);}}>نمای نقشهٔ پایهٔ محلی</button>}
      <p>برای چرخاندن بکشید و برای زوم از چرخ ماوس یا کلیدهای مثبت و منفی استفاده کنید.</p>
      <small dir="ltr">NASA Earth Observatory  ·  Blue Marble</small>
    </section>
    <div className={'earth-sky'+(camera.scale===1?' whole':'')}>
      <canvas ref={canvas} width={248} height={248} tabIndex={0} aria-label="زمین سه‌بعدی، چرخش با کلیدهای جهت"
        onWheel={e=>zoom(1.32**clamp(-e.deltaY/(e.deltaMode===1?3:100),-5,5))}
        onDoubleClick={()=>zoom(2)}
        onPointerDown={e=>{
          if (!e.isPrimary || e.button!==0) return;
          stop(); e.currentTarget.setPointerCapture(e.pointerId);
          press.current={x:e.clientX,y:e.clientY,anchorX:e.clientX,anchorY:e.clientY,id:e.pointerId};
        }}
        onPointerMove={e=>{
          const drag=press.current;
          if(!drag || drag.id!==e.pointerId) return;
          pan(e.clientX-drag.x,e.clientY-drag.y);drag.x=e.clientX;drag.y=e.clientY;
        }}
        onPointerUp={e=>{
          const drag=press.current;
          if (!drag || drag.id!==e.pointerId) return;
          press.current=null;
          if(Math.hypot(e.clientX-drag.anchorX,e.clientY-drag.anchorY)>5) return;
          const rect=e.currentTarget.getBoundingClientRect();
          const pin=[...pins.current].reverse().find(p=>Math.hypot(
            p.x*rect.width-e.clientX+rect.left,p.y*rect.height-e.clientY+rect.top)<13);
          const p=rows.find(p=>p.id===pin?.id);
          if (p) focus(p);
        }}
        onPointerCancel={()=>{press.current=null;}}
        onKeyDown={e=>{
          switch(e.key) {
            case 'ArrowLeft':pan(36,0);break;case 'ArrowRight':pan(-36,0);break;
            case 'ArrowUp':pan(0,36);break;case 'ArrowDown':pan(0,-36);break;
            case '+':case '=':zoom(1.6);break;case '-':zoom(1/1.6);break;
            case 'Home':reset();break;default:return;
          }
          e.preventDefault();
        }}/>
    </div>
  </dialog>;
}
