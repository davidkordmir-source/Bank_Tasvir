import {useEffect, useRef, useState} from 'react';
import {Calculator, Crosshair, Expand, FolderOpen, Maximize, Minus, Plus, RotateCcw, SlidersHorizontal, ZoomIn} from 'lucide-react';
import {api, Bounds, num, Photo, Summary} from './model';
import {clamp, Docks} from './Docks';
import {Backend, Engine, ToneCanvas} from './ToneCanvas';

type Candidate = {
  id:number;name:string;acquired:string|null;cloud_pct:number|null;cloud_source:string|null;
  resolution:number|null;coverage:number;used:number;score:number;error:string|null;
};
type Frame = {
  png:string;bounds:Bounds;width:number;height:number;items:Candidate[];valid:number;
  warnings:string[];examined:number;limited:boolean;pitch:number;center_id:number|null;
};
type Props = {
  summary?:Summary; revision:number; photos:Photo[]; area:string; project?:string; active:boolean;
  choose:(id:number,calc:boolean)=>void; sources:()=>void;
};

function moveBounds([w,s,e,n]:Bounds,dx:number,dy:number,factor=1,cx=.5,cy=.5):Bounds {
  const width=clamp((e-w)*factor,1e-7,360),height=clamp((n-s)*factor,1e-7,180);
  const x=clamp(w-dx*(e-w)+cx*(e-w-width),-180,180-width);
  const y=clamp(n+dy*(n-s)-cy*(n-s-height),-90+height,90);
  return [x,y-height,x+width,y];
}
function areaBounds(text:string):Bounds|undefined {
  const [w,s,e,n]=text.split(',').map(Number);
  if (w>=-180&&e<=180&&w<e&&s>=-90&&n<=90&&s<n) return [w,s,e,n];
}

export function VirtualMosaic({summary,revision,photos,area,project,active,choose,sources}:Props) {
  const available=photos.filter(p=>p.mappable && p.geo_state==='native');
  const home=areaBounds(area);
  const [district,setDistrict]=useState(project ?? '');
  const [scene,setScene]=useState<number|undefined>(available[0]?.id);
  const [bounds,setBounds]=useState<Bounds|undefined>(project?undefined:home);
  const [root,setRoot]=useState('');
  const [from,setFrom]=useState(''), [to,setTo]=useState('');
  const [cloud,setCloud]=useState(''),[policy,setPolicy]=useState('balanced');
  const [brightness,setBrightness]=useState(0),[contrast,setContrast]=useState(100);
  const [engine,setEngine]=useState<Engine>('auto'),[backend,setBackend]=useState<Backend>('CPU');
  const [frame,setFrame]=useState<Frame>();
  const [loading,setLoading]=useState(false),[error,setError]=useState('');
  const [space,setSpace]=useState([900,600]);
  const stage=useRef<HTMLDivElement>(null), view=useRef<HTMLDivElement>(null);
  const drag=useRef<{id:number;start:Bounds;x:number;y:number;w:number;h:number}|null>(null);
  useEffect(()=>{
    const el=stage.current!;
    const observer=new ResizeObserver(()=>{
      if (el.clientWidth) setSpace([el.clientWidth,el.clientHeight]);
    });
    observer.observe(el);
    return ()=>observer.disconnect();
  },[]);
  const request = JSON.stringify({bounds,project:district||undefined,id:scene,root_id:root||undefined,
    acquired_from:from,acquired_to:to,max_cloud:cloud,policy,
    width:clamp(Math.ceil(space[0]*window.devicePixelRatio/128)*128,512,1536)});
  useEffect(()=>{
    if (!active) return;
    const c=new AbortController();
    setLoading(true);setError('');
    const timer=setTimeout(()=>{
      api<Frame>('mosaic',JSON.parse(request),c.signal)
        .then(result=>{if (!c.signal.aborted) setFrame(result);})
        .catch(e=>{if (!c.signal.aborted) {setError(e.message);setFrame(undefined);}})
        .finally(()=>{if (!c.signal.aborted) setLoading(false);});
    },190);
    return ()=>{clearTimeout(timer);c.abort();};
  },[active,request,revision]);
  const target=bounds??frame?.bounds;
  const zoom=(factor:number,cx=.5,cy=.5)=>{
    setBounds(prev=>prev||frame ? moveBounds((prev??frame?.bounds)!,0,0,factor,cx,cy):undefined);
  };
  const fit=(id?:number)=>{setBounds(undefined);setScene(id);setDistrict('');};
  const reset=()=>{setScene(available[0]?.id);setDistrict(project??'');setBounds(project?undefined:home);};
  const aspect=target?(target[2]-target[0])/(target[3]-target[1]):1;
  const width=Math.min(space[0],space[1]*aspect), height=width/aspect;
  const [w,s,e,n]=target??[0,0,1,1];
  const [fw,fs,fe,fn]=frame?.bounds??[0,0,1,1];
  const controls=<>
    <div className="wb-block">
      <label>ناحیهٔ موزاییک<select value={district} onChange={ev=>{setDistrict(ev.target.value);setBounds(undefined);}}>
        <option value="">کل کادر نمایش</option>
        {summary?.districts.map(d=><option key={d.id} value={d.key}>{d.path}</option>)}
      </select></label>
      <label>رفتن به تصویر<select dir="auto" value={district||bounds?'current':scene??''}
        onChange={ev=>fit(Number(ev.target.value)||undefined)}>
        {(district||bounds)&&<option disabled value="current">نمای انتخابی</option>}
        <option value="">اولین تصویر زمین‌مرجع</option>
        {available.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
        {scene&&!available.some(p=>p.id===scene)&&<option value={scene}>{frame?.items.find(i=>i.id===scene)?.name??num(scene)}</option>}
      </select></label>
      <label>منبع تصاویر<select value={root} onChange={ev=>setRoot(ev.target.value)}>
        <option value="">همهٔ پوشه‌های متصل</option>
        {summary?.roots.filter(r=>r.enabled).map(r=><option dir="ltr" key={r.id} value={r.id}>{r.path}</option>)}
      </select></label>
    </div>
    <div className="wb-block">
      <h3>ترکیب و رتبه‌بندی</h3>
      <label>اولویت<select value={policy} onChange={ev=>setPolicy(ev.target.value)}>
        <option value="balanced">متعادل</option><option value="clear">ابر کمتر</option>
        <option value="latest">تاریخ جدیدتر</option><option value="detail">تفکیک بالاتر</option>
        <option value="coverage">پوشش بیشتر</option>
      </select></label>
      <label>از تاریخ برداشت<input type="date" dir="ltr" value={from} max={to} onChange={ev=>setFrom(ev.target.value)}/></label>
      <label>تا تاریخ برداشت<input type="date" dir="ltr" value={to} min={from} onChange={ev=>setTo(ev.target.value)}/></label>
      <label>حداکثر ابر (٪)<input type="number" dir="ltr" placeholder="۰ – ۱۰۰" min="0" max="100" step="any"
        value={cloud} onChange={ev=>setCloud(ev.target.value)}/></label>
      <p>با تعیین تاریخ یا ابر، تصاویر فاقد آن مقدار کنار گذاشته می‌شوند.</p>
      {(from||to||cloud||root||policy!=='balanced')&&<button className="plain" onClick={()=>{
        setFrom('');setTo('');setCloud('');setRoot('');setPolicy('balanced');
      }}><RotateCcw size={14}/>پاک‌کردن فیلترها</button>}
    </div>
    <div className="wb-block">
      <h3 className="wb-row"><SlidersHorizontal size={16}/>تنظیم نمایش<span className="spacer"/>
        <button className="plain" title="بازنشانی رنگ" onClick={()=>{setBrightness(0);setContrast(100);}}><RotateCcw size={14}/></button>
      </h3>
      <label>روشنایی <bdi>{num(brightness)}</bdi>
        <input type="range" dir="ltr" min="-100" max="100" value={brightness} onChange={ev=>setBrightness(+ev.target.value)}/></label>
      <label>کنتراست <bdi>{num(contrast)}٪</bdi>
        <input type="range" dir="ltr" min="0" max="200" value={contrast} onChange={ev=>setContrast(+ev.target.value)}/></label>
      <label>پردازش رنگ<select value={engine} onChange={ev=>setEngine(ev.target.value as Engine)}>
        <option value="auto">خودکار • WebGL یا CPU</option><option value="cpu">فقط CPU</option>
      </select></label>
      <p>تنظیمات رنگ روی نمایش اثر دارند. برای مقادیر اصلی از ماشین‌حساب استفاده کنید.</p>
    </div>
  </>;
  const inspector=frame?<div aria-busy={loading}>
    <div className="wb-block">
      <div className="wb-row"><b>پوشش معتبر</b><span className="spacer"/><strong>{num(frame.valid)}٪</strong></div>
      <progress value={frame.valid} max="100" aria-label="پوشش معتبر"/>
      <p>{num(frame.examined)} تصویر بررسی شد. امتیاز از ۱۰۰ است. پیکسل‌های معتبر به‌ترتیب امتیاز چیده می‌شوند. درصد ابر برای کل تصویر است.</p>
      {frame.warnings.map(x=><p className="wb-warning" key={x}>{x}</p>)}
    </div>
    {frame.items.map((row,i)=><div className="wb-block wb-rank" key={row.id}>
      <div className="wb-row"><b>{num(i+1)}</b><bdi className="wb-elide" title={row.name}>{row.name}</bdi>
        <span className="spacer"/><strong title="امتیاز از صد">{num(row.score)}</strong></div>
      <p>{row.acquired?<bdi>{row.acquired}</bdi>:'تاریخ نامشخص'} · {row.resolution?num(row.resolution)+' متر':'تفکیک نامشخص'}</p>
      <p>ابر {row.cloud_pct==null?'نامشخص':num(row.cloud_pct)+'٪ '}<bdi>{row.cloud_source==='RGB'?'برآورد RGB':row.cloud_source}</bdi></p>
      <div className="wb-row"><span>هم‌پوشانی {num(row.coverage)}٪</span><span className="spacer"/><strong>سهم {num(row.used)}٪</strong></div>
      {row.error&&<p className="wb-warning">{row.error}</p>}
      <div className="wb-row"><button className="secondary" onClick={()=>choose(row.id,false)}><Expand size={14}/>اصل تصویر</button>
        <button className="plain" title="رفتن به کادر این تصویر" onClick={()=>fit(row.id)}><ZoomIn size={17}/></button>
        <button className="plain" title="محاسبه روی این تصویر" onClick={()=>choose(row.id,true)}><Calculator size={17}/></button>
      </div>
    </div>)}
  </div>:<p className="wb-block">رتبه‌بندی پس از ساخت نما در این پنل نشان داده می‌شود.</p>;

  return <Docks controls={controls} inspector={inspector} names={['تنظیمات موزاییک','رتبهٔ تصاویر']}>
    <div className="wb-tools wb-row">
      <button className="secondary" title="نزدیک‌تر" onClick={()=>zoom(.5)} disabled={!target}><Plus size={19}/></button>
      <button className="secondary" title="دورتر" onClick={()=>zoom(2)} disabled={!target}><Minus size={19}/></button>
      <button className="secondary" title="نمای اولیه" onClick={reset}><Maximize size={16}/></button>
      {bounds&&district&&<button className="plain" onClick={()=>setBounds(undefined)}>کل ناحیه</button>}
      <span className="spacer"/>
      {frame?.center_id&&<button className="secondary" title="اصل تصویر در مرکز کادر" disabled={loading}
        onClick={()=>choose(frame.center_id!,false)}><Crosshair size={16}/>تصویر مرکز</button>}
    </div>
    <div ref={stage} className="wb-stage wb-map" tabIndex={0} role="region" aria-label="نمای موزاییک" aria-busy={loading}
      onKeyDown={ev=>{
        if (!target) return;
        const d:Record<string,[number,number]>={ArrowLeft:[.2,0],ArrowRight:[-.2,0],ArrowUp:[0,.2],ArrowDown:[0,-.2]};
        if (ev.key in d) {ev.preventDefault();setBounds(moveBounds(target,...d[ev.key]));}
        if (ev.key==='+'||ev.key==='=') zoom(.5);
        if (ev.key==='-') zoom(2);
      }}
      onWheel={ev=>{
        if (!view.current||!ev.deltaY) return;
        const box=view.current.getBoundingClientRect();
        zoom(ev.deltaY>0?1.35:1/1.35,clamp((ev.clientX-box.left)/box.width,0,1),clamp((ev.clientY-box.top)/box.height,0,1));
      }}
      onDoubleClick={ev=>{
        if (!view.current) return;
        const box=view.current.getBoundingClientRect();
        zoom(.5,clamp((ev.clientX-box.left)/box.width,0,1),clamp((ev.clientY-box.top)/box.height,0,1));
      }}
      onPointerDown={ev=>{
        if (!target||!frame||ev.button!==0||!ev.isPrimary) return;
        ev.currentTarget.setPointerCapture(ev.pointerId);
        drag.current={id:ev.pointerId,start:target,x:ev.clientX,y:ev.clientY,w:width,h:height};
      }}
      onPointerMove={ev=>{
        const d=drag.current;
        if (d?.id===ev.pointerId) setBounds(moveBounds(d.start,(ev.clientX-d.x)/d.w,(ev.clientY-d.y)/d.h));
      }} onLostPointerCapture={()=>drag.current=null}>
      {frame&&<div className="wb-frame" ref={view} style={{width,height}}>
        <div style={{position:'absolute',left:(fw-w)/(e-w)*100+'%',top:(n-fn)/(n-s)*100+'%',
          width:(fe-fw)/(e-w)*100+'%',height:(fn-fs)/(n-s)*100+'%'}}>
          <ToneCanvas png={frame.png} brightness={brightness} contrast={contrast} status={setBackend} engine={engine}/>
        </div>
      </div>}
      {loading&&<span className="wb-loading" role="status">در حال ترکیب تصاویر…</span>}
      {error&&<div className="wb-empty"><p role="alert" className="wb-error">{error}</p>
        <button className="secondary" onClick={()=>fit()}><RotateCcw size={16}/>اولین تصویر معتبر</button>
        <button className="secondary" onClick={sources}><FolderOpen size={16}/>پوشه‌ها</button>
      </div>}
    </div>
    <div className="wb-bottom wb-row">
      {frame?<><bdi dir="ltr" title="مرکز کادر به ترتیب طول و عرض جغرافیایی">WGS84 · {((w+e)/2).toFixed(5)}, {((n+s)/2).toFixed(5)}</bdi>
        <span className="spacer"/><span>≈ {num(frame.pitch)} متر/پیکسل</span><strong>{backend==='fallback'?'CPU جایگزین':backend}</strong>
      </>:<span>فقط تصاویر دارای زمین‌مرجع اصلی قابل استفاده‌اند.</span>}
    </div>
  </Docks>;
}
