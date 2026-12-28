import {PointerEvent, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {Activity, Crosshair, Expand, FolderOpen, ListPlus, Play} from 'lucide-react';
import {api, normalizeNumbers, num, Photo, photoVersion} from './model';
import {clamp, Docks} from './Docks';

type Band={index:number;name:string;value:number|null;unit:string};
type Sample={
  width:number;height:number;x:number;y:number;bands:Band[];value:number|null;
  source:string;source_x:number;source_y:number;source_width:number;source_height:number;
  png:string;min:number|null;max:number|null;valid:number;
  preview_x:number;preview_y:number;preview_width:number;preview_height:number;
};
export type BatchRecipe={formula:string;format:string};
type Args={recipe?:BatchRecipe;photos:Photo[];board:Photo[];pageItems:Photo[];picked?:Photo;revision:number;active:boolean;
  collections:{id:number;name:string}[];busy:boolean;enqueue:(args:object)=>Promise<void>;
  sources:()=>void;open:(photo:Photo)=>void};
const value=(n:number|null)=>n===null?'بدون داده':String(n);
const short=(n:number|null)=>n===null?'—':String(+n.toPrecision(6));
const presets=['B1','B2 - B1','nd(B2, B1)','(B1+B2+B3)/3','clip(B1, 0, 255)'];

function Spectrum({bands,insert}:{bands:Band[];insert:(code:string)=>void}) {
  const values=bands.flatMap(b=>b.value===null?[]:[b.value]);
  const low=Math.min(...values),high=Math.max(...values);
  const x=(i:number)=>bands.length>1 ? 12+(i-1)*252/(bands.length-1) : 138;
  const scale=Math.max(Math.abs(low),Math.abs(high),Number.MIN_VALUE);
  const y=(n:number)=>high===low?70:122-(n/scale-low/scale)/(high/scale-low/scale)*108;
  return <div className="wb-block">
    <h3 className="wb-row"><Activity size={17}/>پروفایل طیفی پیکسل</h3>
    {values.length>0&&<>
      <div className="wb-row wb-ends" dir="ltr"><bdi>{short(low)}</bdi><span>کمینه تا بیشینه</span><bdi>{short(high)}</bdi></div>
      <svg className="wb-spectrum" role="img" aria-label="مقادیر خام به ترتیب شمارهٔ باند" viewBox="0 0 276 138">
        {[14,41,68,95,122].map(v=><path key={v} d={'M12 '+v+'H264'} stroke="#294154" strokeDasharray="4 4"/>)}
        {bands.map((b,i)=>{
          if (b.value===null) return null;
          const prev=bands[i-1];
          return <g key={b.index}>
            {prev&&prev.value!==null&&<line x1={x(prev.index)} x2={x(b.index)} y1={y(prev.value)} y2={y(b.value)} stroke="#53e3c5"/>}
            <circle cx={x(b.index)} cy={y(b.value)} r={bands.length>48?1.8:4} fill="#65efd0">
              <title>{'B'+b.index+' '+b.name+' • '+b.value+' '+b.unit}</title>
            </circle>
          </g>;
        })}
      </svg>
      <div className="wb-row wb-ends" dir="ltr"><span>B1</span><span>شمارهٔ باند</span><span>B{bands.length}</span></div>
    </>}
    <p>مقدار خام، بدون اعمال ضریب و آفست. برای درج در فرمول، باند را انتخاب کنید.</p>
    {bands.map(b=><div key={b.index} className="wb-row wb-band" dir="ltr">
      <button className="secondary" onClick={()=>insert('B'+b.index)}>B{b.index}</button>
      <bdi title={b.name} className="wb-elide">{b.name==='undefined'?'':b.name}</bdi>
      <span className="spacer"/><strong>{value(b.value)} {b.unit}</strong>
    </div>)}
  </div>;
}

function SampleImage({sample,native=false,pick}:{sample:Sample;native?:boolean;pick:(x:number,y:number)=>void}) {
  const box=useRef<HTMLDivElement>(null);
  const tile=useRef<HTMLButtonElement>(null);
  const [size,resize]=useState([320,240,1]);
  const [x,y,w,h]=native?[sample.source_x,sample.source_y,sample.source_width,sample.source_height]
    :[sample.preview_x,sample.preview_y,sample.preview_width,sample.preview_height];
  useLayoutEffect(()=>{
    const el=box.current!;
    const sync=()=>{if (el.clientWidth) resize([el.clientWidth,el.clientHeight,window.devicePixelRatio || 1]);};
    const observer=new ResizeObserver(sync);
    sync();observer.observe(el);
    window.addEventListener('resize',sync);
    return ()=>{observer.disconnect();window.removeEventListener('resize',sync);};
  },[]);
  const scale=native?1/size[2]:Math.min(size[0]/w,size[1]/h);
  useLayoutEffect(()=>{
    // Align the tile with physical pixel edges, including at fractional desktop scaling.
    if (!native||!tile.current) return;
    const el=tile.current;
    el.style.transform='';
    const rect=el.getBoundingClientRect();
    const snap=(n:number)=>Math.round(n*size[2])/size[2]-n;
    el.style.transform='translate('+snap(rect.left)+'px,'+snap(rect.top)+'px)';
  },[native,size,w,h]);
  const click=(ev:PointerEvent<HTMLButtonElement>)=>{
    if (ev.button!==0||!ev.isPrimary) return;
    const rect=ev.currentTarget.getBoundingClientRect();
    const u=clamp((ev.clientX-rect.left)/rect.width,0,1),v=clamp((ev.clientY-rect.top)/rect.height,0,1);
    const pixel=(f:number,n:number)=>native?Math.min(n-1,Math.floor(f*n)):Math.round(f*(n-1));
    pick(x+pixel(u,w),y+pixel(v,h));
  };
  return <div ref={box} className={native?'wb-native':'wb-preview'}>
    <button className="wb-sample" ref={tile} tabIndex={-1} aria-label={native?'انتخاب پیکسل اصلی':'انتخاب پیکسل در پیش‌نمایش'}
      onPointerUp={click} style={{width:w*scale,height:h*scale}}>
      <img draggable={false} src={'data:image/png;base64,'+(native?sample.source:sample.png)} alt={native?'رنگ اصلی':'نتیجهٔ محاسبه'}/>
      <i style={{left:(sample.x-x+.5)/w*100+'%',top:(sample.y-y+.5)/h*100+'%'}}/>
    </button>
  </div>;
}

export function Calculator({recipe,photos,board,pageItems,picked,revision,active,collections,busy,enqueue,sources,open}:Args) {
  const [id,setId]=useState(picked?.id);
  const [formula,setFormula]=useState(recipe?.formula??'B1');
  const [applied,apply]=useState<{formula:string;x?:number;y?:number;scene?:number}>({formula:recipe?'':'B1'});
  const [coords,setCoords]=useState(['','']);
  const [sample,setSample]=useState<Sample>();
  const [loading,setLoading]=useState(false),[error,setError]=useState('');
  const [scope,setScope]=useState('single'),[format,setFormat]=useState(recipe?.format??'tif');
  const [jobError,setJobError]=useState('');
  const field=useRef<HTMLTextAreaElement>(null);
  const current=id===undefined?photos[0]:photos.find(p=>p.id===id);
  const version=current&&photoVersion(current);
  useEffect(()=>{if (picked) setId(picked.id);},[picked]);
  useEffect(()=>{
    setCoords(['','']);setSample(undefined);
  },[current?.id]);
  useEffect(()=>{
    if (!active||!current||!applied.formula) return;
    const c=new AbortController();
    setLoading(true);setError('');setSample(undefined);
    const {formula,x,y,scene}=applied;
    const coords=scene===current.id?{x,y}:{};
    api<Sample>('calculator',{id:current.id,formula,...coords},c.signal).then(result=>{
      if (c.signal.aborted) return;
      setSample(result);setCoords([String(result.x),String(result.y)]);
    }).catch(e=>{if (!c.signal.aborted) setError(e.message);})
      .finally(()=>{if (!c.signal.aborted) setLoading(false);});
    return ()=>c.abort();
  },[current?.id,version,active,applied,revision]);
  const insert=(code:string)=>{
    const el=field.current!;
    const next=formula.slice(0,el.selectionStart)+code+formula.slice(el.selectionEnd);
    if (next.length>256) return;
    const pos=el.selectionStart+code.length;
    setFormula(next);el.focus();
    requestAnimationFrame(()=>el.setSelectionRange(pos,pos));
  };
  const submit=()=>{
    const [x,y]=coords.map(normalizeNumbers);
    if (!x&&!y) apply({formula:formula.trim()});
    else if (!/^\d+$/.test(x)||!/^\d+$/.test(y)) setError('ستون و سطر باید عدد صحیح نامنفی باشند.');
    else apply({formula:formula.trim(),x:Number(x),y:Number(y),scene:current?.id});
  };
  const selection=scope==='board'?board:scope==='page'?pageItems:current?[current]:[];
  const start=async()=>{
    setJobError('');
    if (formula.trim()!==applied.formula&&!confirm('فرمول جدید هنوز در پیش‌نمایش اجرا نشده است. همین فرمول وارد صف شود؟')) return;
    const payload=scope.startsWith('set:')?{collection:Number(scope.slice(4))}:{ids:selection.map(p=>p.id)};
    try {await enqueue({action:'start',format,formula:formula.trim(),...payload});}
    catch (e) {setJobError((e as Error).message);}
  };
  const pick=(x:number,y:number)=>apply({formula:applied.formula,x,y,scene:current?.id});
  const controls=<>
    <div className="wb-block">
      <label>تصویر ورودی<select value={current?.id??''} onChange={ev=>setId(Number(ev.target.value))} dir="auto">
        {!current&&<option value="">تصویری انتخاب نشده</option>}
        {photos.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
      </select></label>
      {current&&<p>{num(current.bands)} باند · <bdi>{current.dtype}</bdi> · <bdi dir="ltr">{current.width} × {current.height}</bdi></p>}
      <label>فرمول باندها<textarea dir="ltr" ref={field} maxLength={256} rows={2} spellCheck={false} value={formula}
        onKeyDown={ev=>{if (ev.key==='Enter') {ev.preventDefault();submit();}}}
        onChange={ev=>setFormula(normalizeNumbers(ev.target.value).replace(/[\r\n\t]/g,' '))}/></label>
      <div dir="ltr" className="wb-row wb-wrap wb-presets">
        {presets.map(p=><button key={p} onClick={()=>setFormula(p)}>{p}</button>)}
      </div>
      <details>
        <summary>راهنمای محاسبه</summary>
        <p>باندها را با شمارهٔ واقعی وارد کنید. تابع <bdi>nd(a,b)</bdi> برابر <bdi>(a−b)/(a+b)</bdi> است. تطبیق قرمز یا فروسرخ به حسگر بستگی دارد. خروجی نامعتبر یا تقسیم بر صفر بدون داده می‌ماند.</p>
        <p dir="ltr">+ − * / ( ) · min(a,b), max(a,b), sqrt(a), abs(a), log(a), clip(a,min,max)</p>
      </details>
      <button className="primary full" disabled={!current||!formula.trim()} onClick={submit}><Play size={16}/>محاسبهٔ پیش‌نمایش</button>
    </div>
    <div className="wb-block">
      <h3>پردازش فایل‌ها</h3>
      <label>دامنهٔ پردازش<select value={scope} onChange={ev=>setScope(ev.target.value)}>
        <option value="single">همین تصویر</option>
        <option value="page" disabled={!pageItems.length}>صفحهٔ فعلی آرشیو ({num(pageItems.length)})</option>
        <option value="board" disabled={!board.length}>میز کار ({num(board.length)})</option>
        {collections.map(c=><option key={c.id} value={'set:'+c.id}>مجموعهٔ هوشمند · {c.name}</option>)}
      </select></label>
      <label>خروجی<select value={format} onChange={ev=>setFormat(ev.target.value)}>
        <option value="tif">تصویر GeoTIFF • Float32</option><option value="json">آمار فایل • JSON</option>
      </select></label>
      <p>فرمول بالا روی حداکثر ۲۰۰۰ فایل اجرا می‌شود. خروجی‌ها جدا از اصل تصاویر ذخیره می‌شوند.</p>
      <button className="secondary full" onClick={start} disabled={busy||!formula.trim()||(!scope.startsWith('set:')&&!selection.length)}>
        <ListPlus size={17}/>افزودن به صف</button>
      {jobError&&<p role="alert" className="wb-error">{jobError}</p>}
    </div>
  </>;
  const inspector=sample?<><div className="wb-block">
    <div className="wb-row"><h3>تصویر اصلی</h3><span className="spacer"/><strong>۱ ∶ ۱</strong></div>
    <SampleImage sample={sample} native pick={pick}/>
    <p>رنگ پنجره برای نمایش تنظیم شده است.</p>
    <div className="wb-row"><span>مقدار فرمول</span><span className="spacer"/><strong dir="ltr">{value(sample.value)}</strong></div>
  </div><Spectrum bands={sample.bands} insert={insert}/></>:<p className="wb-block">یک تصویر و فرمول معتبر انتخاب کنید.</p>;
  return <Docks controls={controls} inspector={inspector} names={['فرمول و خروجی','طیف پیکسل']}>
    <div className="wb-row wb-tools">
      <bdi className="wb-elide" title={current?.name}>{current?.name}</bdi>
      <span className="spacer"/>
      {current&&<button className="secondary" onClick={()=>open(current)}><Expand size={14}/>اصل تصویر</button>}
    </div>
    <form className="wb-row wb-coordinates" onSubmit={ev=>{ev.preventDefault();submit();}}>
      {['ستون X','سطر Y'].map((label,i)=><label key={i}>{label}
        <input dir="ltr" maxLength={12} inputMode="numeric" placeholder="۰" value={coords[i]}
          onChange={ev=>setCoords(coords.map((x,j)=>i===j?ev.target.value:x))}/></label>)}
      <button className="secondary" disabled={!current||!formula.trim()} title="خواندن پیکسل با مبدأ صفر"><Crosshair size={16}/>خواندن</button>
      <button className="plain" type="button" disabled={!current||!formula.trim()} onClick={()=>apply({formula:formula.trim()})}>مرکز</button>
    </form>
    <div className="wb-stage">
      {!current?<div className="wb-empty"><p>یک تصویر قابل خواندن از آرشیو یا میز کار انتخاب کنید.</p>
        <button className="secondary" onClick={sources}><FolderOpen size={16}/>پوشه‌ها</button></div>
      :loading?<span className="wb-loading" role="status">در حال نمونه‌برداری…</span>
      :error?<p role="alert" className="wb-error">{error}</p>
      :sample&&<SampleImage sample={sample} pick={pick}/>}
    </div>
    <div className="wb-stats">
      <div className="wb-row"><bdi className="wb-elide" dir="ltr" title={applied.formula}>{applied.formula}</bdi>
        <span className="spacer"/>{sample&&<span>{num(sample.valid)} نمونهٔ معتبر</span>}</div>
      {sample&&<>
        {sample.valid>0&&<div className="wb-row" dir="ltr"><bdi title={value(sample.min)}>{short(sample.min)}</bdi>
          <div className="wb-ramp"/><bdi title={value(sample.max)}>{short(sample.max)}</bdi></div>}
        <p>{sample.width===sample.preview_width&&sample.height===sample.preview_height?'پیش‌نمایش کل تصویر':'پیش‌نمایش بخشی از تصویر'} ·
          برای خواندن مقادیر خام کلیک کنید. مبدأ سطر و ستون صفر است.</p>
        {formula.trim()!==applied.formula&&<p className="wb-warning">تغییر فرمول هنوز روی پیش‌نمایش اعمال نشده است.</p>}
      </>}
    </div>
  </Docks>;
}
