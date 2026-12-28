import {useEffect, useRef, useState} from 'react';
import {ArrowDown, ArrowUp, BookmarkPlus, Crop, Download, Eye, EyeOff,
  Hand, Layers3, Maximize, Minus, Plus, Printer, Ruler, Trash2, Undo2, X} from 'lucide-react';
import {api, Bounds, num, Photo} from './model';
import './cartography.css';

type Point = [number,number];
export type Layer = {
  id:number; bands:number[]; opacity:number; brightness:number; contrast:number;
  hidden:boolean; group:string; label:string;
};
type Rendered = {
  png:string;bounds:Bounds;histogram:number[];scale_m:number;scale_px:number;width:number;height:number;
};
type Measure = {length_m:number;area_m2:number};
type Bookmark = {id:number;name:string;bounds:Bounds};
const tools = [['pan','جابجایی',Hand],['crop','برش کادر',Crop],['measure','اندازه‌گیری',Ruler]] as const;
type Mode = typeof tools[number][0];

const initLayer = (photo:Photo):Layer=>({id:photo.id,bands:[],opacity:1,brightness:0,contrast:100,
  hidden:false,group:'',label:photo.name.slice(0,100)});
const clamp = (value:number,min:number,max:number)=>Math.max(min,Math.min(max,value));
function frame(x:number,y:number,width:number,height:number):Bounds {
  const w = clamp(width,1e-7,360);
  const h = clamp(height,1e-7,180);
  const left = clamp(x-w/2,-180,180-w);
  const bottom = clamp(y-h/2,-90,90-h);
  return [left,bottom,left+w,bottom+h];
}
const distance = (metres:number) => metres>=1000?num(metres/1000)+' کیلومتر':num(metres)+' متر';
const area = (metres:number) => metres>=1e6 ? num(metres/1e6)+' کیلومتر مربع':num(metres)+' متر مربع';

export type MapSettings={bounds:Bounds|null;format:string;crs:string;width:number};
export type ProjectMap={layers:Layer[];settings:MapSettings;apply:(layers:Layer[],settings:MapSettings)=>void};
export function Cartography({photos,close,project}:{photos:Photo[];close:()=>void;project?:ProjectMap}) {
  const modal = useRef<HTMLDialogElement>(null);
  const [layers,setLayers] = useState<Layer[]>(()=>project?.layers??photos.slice(0,8).map((p,i)=>({...initLayer(p),hidden:i!==0})));
  const [selected,setSelected] = useState(layers[0]?.id);
  const layer = layers.find(l=>l.id===selected);
  const [bounds,setBounds] = useState<Bounds|undefined>(project?.settings.bounds??undefined);
  const [result,setResult] = useState<Rendered>();
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [saving,setSaving] = useState(false);
  const [mode,setMode] = useState<Mode>('pan');
  const [points,setPoints] = useState<Point[]>([]);
  const [measured,setMeasured] = useState<Measure>();
  const [drag,setDrag] = useState<{start:Point;end:Point}>();
  const [title,setTitle] = useState('نقشهٔ تصاویر آرشیو');
  const [name,setName] = useState('');
  const [places,setPlaces] = useState<Bookmark[]>([]);
  const [format,setFormat] = useState(project?.settings.format??'tif');
  const [crs,setCrs] = useState(project?.settings.crs??'EPSG:4326');
  const [width,setWidth] = useState(String(project?.settings.width??1600));
  const [panel,setPanel] = useState<'layers'|'output'|'map'>('map');
  const top = layers.find(l=>!l.hidden&&l.opacity>0);
  const photo = photos.find(p=>p.id===selected);
  const rendered = result?.bounds;
  const max = Math.max(1,...(result?.histogram||[]));
  const groups = [...new Set(layers.map(l=>l.group.trim()).filter(Boolean))];
  const report = (e:Error)=>setError(e.message);
  const ensure = (p:Photo) => p.mappable && p.west!=null && p.south!=null && p.east>p.west && p.north>p.south;
  useEffect(()=>{
    const el = modal.current!;
    el.showModal();
    const controller = new AbortController();
    api<Bookmark[]>('cartography',{action:'bookmarks'},controller.signal)
      .then(setPlaces).catch(e=>{if (!controller.signal.aborted) report(e);});
    return ()=>{el.close();controller.abort();};
  },[]);
  useEffect(()=>{
    setError('');
    if (!top) {setResult(undefined);setBusy(false);return;}
    const controller = new AbortController();
    setBusy(true);
    const timer = window.setTimeout(()=>{
      api<Rendered>('cartography',{action:'render',layers,bounds},controller.signal)
        .then(value=>{if (!controller.signal.aborted) setResult(value);})
        .catch(e=>{if (!controller.signal.aborted) {setResult(undefined);report(e);}})
        .finally(()=>{if (!controller.signal.aborted) setBusy(false);});
    },230);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[bounds,layers]);
  useEffect(()=>{
    setMeasured(undefined);
    if (points.length<2) return;
    const controller = new AbortController();
    api<Measure>('cartography',{action:'measure',points},controller.signal)
      .then(setMeasured).catch(e=>{if (!controller.signal.aborted) report(e);});
    return ()=>controller.abort();
  },[points]);
  function patch(change:Partial<Layer>) {
    setLayers(items=>items.map(l=>l.id===selected?{...l,...change}:l));
  }
  function shift(i:number,delta:number) {
    const next = [...layers];
    next.splice(i+delta,0,next.splice(i,1)[0]);
    setLayers(next);
  }
  function toWorld(e:React.PointerEvent<HTMLDivElement>):Point {
    const box = e.currentTarget.getBoundingClientRect();
    const [w,s,east,n] = rendered!;
    return [w+(east-w)*clamp((e.clientX-box.left)/box.width,0,1),
      n-(n-s)*clamp((e.clientY-box.top)/box.height,0,1)];
  }
  function normalized([x,y]:Point):Point {
    const [w,s,e,n] = rendered!;
    return [(x-w)/(e-w),(n-y)/(n-s)];
  }
  const projectPoint = (p:Point)=>normalized(p).map(v=>v*1000).join(',');
  function zoom(factor:number) {
    setBounds(current=>{
      const [w,s,e,n] = current || rendered!;
      return frame((w+e)/2,(s+n)/2,(e-w)*factor,(n-s)*factor);
    });
  }
  function finish(e:React.PointerEvent<HTMLDivElement>) {
    if (!drag || !rendered) return;
    setDrag(undefined);
    const [x,y] = drag.start;
    const [u,v] = toWorld(e);
    const [w,s,east,n] = rendered;
    if (mode==='crop') {
      if (Math.abs(x-u)>(east-w)*.008 && Math.abs(y-v)>(n-s)*.008) {
        setBounds([Math.min(x,u),Math.min(y,v),Math.max(x,u),Math.max(y,v)]);
        setMode('pan');
      }
    } else if (mode==='pan') {
      setBounds(frame((w+east)/2+x-u,(s+n)/2+y-v,east-w,n-s));
    }
  }
  async function bookmark(id?:number) {
    if (id && !confirm('این نشان جغرافیایی حذف شود؟')) return;
    try {
      await api('cartography',id ? {action:'bookmark',id,delete:true}:{action:'bookmark',name,bounds:rendered});
      setPlaces(await api<Bookmark[]>('cartography',{action:'bookmarks'}));
      setName('');
    } catch(e) {report(e as Error);}
  }
  async function download(action:'layout'|'export') {
    if (!result || saving || busy) return;
    setSaving(true);setError('');
    try {
      const response = await fetch('/api/cartography',{method:'POST',
        headers:{'Content-Type':'application/json','X-Bank-Tasvir':'1'},
        body:JSON.stringify({action,layers,bounds:rendered,title,format,width:Number(width),crs:format==='tif'?crs:'EPSG:4326'})});
      if (!response.ok) throw new Error((await response.json()).error || 'ذخیرهٔ خروجی انجام نشد.');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = 'BankTasvir-map.'+(action==='layout'?'html':format);
      link.click();
      window.setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    } catch(e) {report(e as Error);}
    finally {setSaving(false);}
  }
  const disabled = !result || busy || saving;
  return <dialog className="studio cart" aria-label="نقشه‌نگاری" ref={modal}
    onCancel={e=>{e.preventDefault();close();}}>
    <div className="st-top">
      <Layers3 size={21}/><h2>نقشه‌نگاری</h2>
      <nav aria-label="ابزار نقشه">
        {tools.map(([key,label,Icon])=><button key={key} aria-pressed={mode===key} title={label}
          onClick={()=>{setMode(key);setPanel('map');setDrag(undefined);}}><Icon size={17}/><span>{label}</span></button>)}
      </nav>
      <div className="spacer"/>
      {project&&<button className="primary ct-apply" disabled={saving||!Number.isInteger(+width)||+width<64||+width>4096}
        onClick={()=>project.apply(layers,{format,crs:format==='tif'?crs:'EPSG:4326',width:+width,bounds:bounds??null})}>اعمال در پروژه</button>}
      <button className="plain ct-toggle" title="فهرست لایه‌ها" onClick={()=>setPanel(panel==='layers'?'map':'layers')}><Layers3 size={18}/></button>
      <button className="plain ct-toggle" title="پنل خروجی" onClick={()=>setPanel(panel==='output'?'map':'output')}><Download size={18}/></button>
      <button className="plain" aria-label="بستن نقشه‌نگاری" onClick={close}><X size={20}/></button>
    </div>
    {error && <button className="st-error" role="alert" onClick={()=>setError('')}>{error}<X size={14}/></button>}
    {!photos.length ? <div className="st-empty"><Layers3 size={44}/>
      <h2>برای ساخت نقشه، تصویر مختصات‌دار به میز کار اضافه کنید.</h2>
      <p>فقط تصاویر موجود با دستگاه مختصات و محدودهٔ معتبر قابل استفاده هستند.</p>
      <button className="primary" onClick={close}>بازگشت به میز کار</button></div> :
    <div className={'ct-layout ct-'+panel}>
      <div className="ct-layers st-editor">
        <div className="st-heading"><h3>لایه‌ها</h3><small>{num(layers.length)} از ۸</small></div>
        {layers.map((l,i)=><div className={'ct-layer'+(selected===l.id?' current':'')} key={l.id}>
          <button className="plain" title={l.hidden?'نمایش لایه':'پنهان کردن لایه'} onClick={()=>
            setLayers(layers.map(item=>item.id===l.id?{...l,hidden:!l.hidden}:item))}>
            {l.hidden?<EyeOff size={16}/>:<Eye size={16}/>}</button>
          <button className="ct-name" title={l.label} aria-pressed={selected===l.id} onClick={()=>setSelected(l.id)}>
            <bdi>{l.label}</bdi>{l.group && <small>{l.group}</small>}</button>
          <button className="plain" title="یک لایه بالاتر" disabled={!i} onClick={()=>shift(i,-1)}><ArrowUp size={14}/></button>
          <button className="plain" title="یک لایه پایین‌تر" disabled={i===layers.length-1} onClick={()=>shift(i,1)}><ArrowDown size={14}/></button>
          <button className="plain" title="کنار گذاشتن لایه" onClick={()=>{
            const rest = layers.filter(o=>o.id!==l.id);
            setLayers(rest);
            if (l.id===selected) setSelected(rest[0]?.id);
          }}><X size={14}/></button>
        </div>)}
        {layers.length<8 && photos.length>layers.length && <select aria-label="افزودن لایه" value="" onChange={e=>{
          const p = photos.find(v=>v.id===Number(e.target.value));
          if (p) {setLayers([initLayer(p),...layers]);setSelected(p.id);}
        }}><option value="">{project?'+ افزودن از پروژه':'+ افزودن از میز کار'}</option>
          {photos.filter(p=>!layers.some(l=>l.id===p.id)).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
        </select>}
        {groups.map(group=>{
          const hidden = !layers.some(l=>l.group.trim()===group&&!l.hidden);
          return <button key={group} className="secondary full ct-group" onClick={()=>setLayers(layers.map(l=>
            l.group.trim()===group?{...l,hidden:!hidden}:l))}>
            {hidden?<EyeOff size={16}/>:<Eye size={16}/>}<span>{group}</span>
          </button>;
        })}
        {layer && photo && <>
          <h3>تنظیم لایهٔ انتخابی</h3>
          <label>گروه<input value={layer.group} maxLength={50} placeholder="نام مشترک لایه‌ها"
            onChange={e=>patch({group:e.target.value})}/></label>
          <label>ترکیب باندها<select value={layer.bands.length} onChange={e=>patch({bands:e.target.value==='1'?[1]:e.target.value==='3'?[1,2,3]:[]})}>
            <option value={0}>خودکار</option><option value={1}>تک‌باند</option>
            {photo.bands>=3 && <option value={3}>RGB</option>}
          </select></label>
          {layer.bands.length>0 && <div className="st-row" dir="ltr">
            {layer.bands.map((b,i)=><label key={i}>{layer.bands.length===3?'RGB'[i]:'باند'}
              <input type="number" value={b} min={1} max={photo.bands} onChange={e=>
                patch({bands:layer.bands.map((v,j)=>i===j?clamp(Math.round(+e.target.value),1,photo.bands):v)})}/>
            </label>)}
          </div>}
          {([['opacity','شدت نمایش',0,1,.01],['brightness','روشنایی',-100,100,1],['contrast','تضاد',0,200,1]] as const)
            .map(([field,label,min,max,step])=><label key={field}>{label} · {num(field==='opacity'?layer[field]*100:layer[field])}
              <input type="range" dir="ltr" min={min} max={max} step={step} value={layer[field]}
                onChange={e=>patch({[field]:Number(e.target.value)})}/></label>)}
          <button className="secondary full" onClick={()=>patch({opacity:1,brightness:0,contrast:100,bands:[]})}>
            بازنشانی تنظیمات
          </button>
          {ensure(photo) && <button className="secondary full" onClick={()=>{
            patch({hidden:false});setBounds([photo.west,photo.south,photo.east,photo.north]);setPanel('map');
          }}>نمای این لایه</button>}
        </>}
      </div>
      <div className="ct-map-area">
        <div className="ct-controls">
          <button className="plain" title="بزرگ‌نمایی" disabled={!result} onClick={()=>zoom(.65)}><Plus size={19}/></button>
          <button className="plain" title="کوچک‌نمایی" disabled={!result} onClick={()=>zoom(1.6)}><Minus size={19}/></button>
          <button className="plain" title="همهٔ لایه‌های نمایان" onClick={()=>setBounds(undefined)}><Maximize size={17}/></button>
          <div className="spacer"/>
          {busy && <small role="status">ترسیم…</small>}
          {points.length>0 && <>
            <button className="plain" title="حذف آخرین رأس" onClick={()=>setPoints(points.slice(0,-1))}><Undo2 size={18}/></button>
            <button className="plain" title="پاک کردن ترسیم" onClick={()=>setPoints([])}><Trash2 size={17}/></button>
          </>}
        </div>
        <div className="ct-stage">
          {result ? <div className={'ct-image mode-'+mode} style={{width:'min(100cqw,'+100*result.width/result.height+'cqh)',aspectRatio:result.width+'/'+result.height}}
            onPointerDown={e=>{
              if (e.button!==0 || busy) return;
              const start = toWorld(e);
              if (mode==='measure') {if (points.length<64) setPoints([...points,start]);return;}
              e.currentTarget.setPointerCapture(e.pointerId);
              setDrag({start,end:start});
            }}
            onPointerMove={e=>{if (drag) setDrag({...drag,end:toWorld(e)});}}
            onPointerUp={finish} onPointerCancel={()=>setDrag(undefined)}>
            <img alt="ترکیب لایه‌ها" draggable={false} src={'data:image/png;base64,'+result.png}/>
            <svg aria-hidden="true" className="ct-lines" viewBox="0 0 1000 1000" preserveAspectRatio="none">
              <polyline points={points.map(projectPoint).join(' ')} vectorEffect="non-scaling-stroke"/>
              {points.length>2 && <polyline points={[points.at(-1)!,points[0]].map(projectPoint).join(' ')}
                strokeDasharray="6 4" vectorEffect="non-scaling-stroke"/>}
              {drag && <polyline className="ct-crop" vectorEffect="non-scaling-stroke"
                points={(mode==='crop' ? [drag.start,[drag.end[0],drag.start[1]],drag.end,[drag.start[0],drag.end[1]],drag.start]
                  :[drag.start,drag.end]).map(p=>projectPoint(p as Point)).join(' ')}/>}
            </svg>
            {points.map((p,i)=><i key={i} style={{left:normalized(p)[0]*100+'%',top:normalized(p)[1]*100+'%'}}/>)}
            {result.scale_m>0 && <span className="ct-scale" style={{width:100*result.scale_px/result.width+'%'}}>{distance(result.scale_m)}</span>}
          </div> : <p>{top?'در انتظار نمای معتبر':'یک لایه را نمایش دهید.'}</p>}
        </div>
        <div className="ct-caption">
          <p>{mode==='measure'?'با کلیک، مسیر یا چندضلعی رسم کنید. خط‌چین بستن شکل در طول مسیر حساب نمی‌شود.':
            mode==='crop'?'برای انتخاب کادر خروجی، مستطیلی روی نقشه بکشید.':'برای جابه‌جایی، نقشه را بکشید.'}</p>
          {measured && <b>طول مسیر {distance(measured.length_m)} {points.length>=3 && ' · مساحت '+area(measured.area_m2)}</b>}
          {rendered && <small dir="ltr">WGS 84 · {rendered.map(n=>n.toFixed(5)).join(' , ')}</small>}
        </div>
      </div>
      <div className="ct-output st-editor">
        <h3>توزیع روشنایی نما</h3>
        <svg className="ct-hist" viewBox="0 0 256 72" role="img" aria-label="نمودار توزیع روشنایی">
          {result?.histogram.map((v,i)=><rect key={i} x={i} width={1} y={72-72*v/max} height={72*v/max}/>)}
        </svg>
        <h3>نشان‌های جغرافیایی</h3>
        <div className="st-row">
          <input aria-label="نام نشان" value={name} placeholder="نام نشان" maxLength={90} onChange={e=>setName(e.target.value)}/>
          <button className="plain" title="ذخیرهٔ نشان" disabled={disabled||!name.trim()} onClick={()=>bookmark()}>
            <BookmarkPlus size={17}/></button>
        </div>
        {places.map(b=><div className="st-row ct-place" key={b.id}>
          <button onClick={()=>{setBounds(b.bounds);setPanel('map');}}><span>{b.name}</span></button>
          <button className="plain" title="حذف نشان جغرافیایی" onClick={()=>bookmark(b.id)}><Trash2 size={15}/></button>
        </div>)}
        <h3>خروجی از کادر فعلی</h3>
        <form onSubmit={e=>{e.preventDefault();void download('export');}}>
          <label>نوع فایل<select value={format} onChange={e=>setFormat(e.target.value)}>
            <option value="tif">GeoTIFF · باندهای خام</option><option value="png">PNG · نمای ترکیبی</option>
            <option value="jpg">JPEG · نمای ترکیبی</option>
          </select></label>
          {format==='tif' && <label>سیستم مختصات<select value={crs} onChange={e=>setCrs(e.target.value)}>
            <option>EPSG:4326</option><option>EPSG:3857</option>
          </select></label>}
          <label>عرض (پیکسل)<input type="number" required value={width} min={64} max={4096} onChange={e=>setWidth(e.target.value)}/></label>
          <p>{format==='tif' ? <>فقط بالاترین لایهٔ نمایان · <bdi>{top?.label}</bdi> · نمونه‌برداری نزدیک‌ترین همسایه، بدون تنظیمات نمایشی</> :
            'ترکیب نمایشی در WGS 84، بدون نشانه‌ها و ترسیم‌ها'}</p>
          <button className="primary full" disabled={disabled}><Download size={16}/>ذخیرهٔ نسخهٔ جدید</button>
        </form>
        <h3>چیدمان چاپی</h3>
        <label>عنوان نقشه<input maxLength={100} value={title} onChange={e=>setTitle(e.target.value)}/></label>
        <button className="secondary full" disabled={disabled} onClick={()=>download('layout')}><Printer size={17}/>دریافت نقشهٔ چاپی</button>
        <p>سند آفلاین HTML همراه با راهنما و مقیاس، بدون ترسیم‌های موقت.</p>
      </div>
    </div>}
  </dialog>;
}
