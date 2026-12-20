import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import L from 'leaflet';
import {Dialog} from './Dialogs';
import {api, Bounds, faDate, num, Photo} from './model';
import {relief} from './atlas';
import {addStreets} from './streets';

type Close = {close:()=>void};
type Job = {ticket:string; controller:AbortController};
const percent=(v:number)=>num(v)+'٪';
const imageUrl=(s:string)=>'data:image/png;base64,'+s;

function useLocal<T>(endpoint:string) {
  const ref=useRef<Job|null>(null);
  const [result,setResult]=useState<T>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const stop=useCallback(()=>{
    const job=ref.current;
    if(job) {
      ref.current=null;
      job.controller.abort();
      void api('coverage/cancel',{ticket:job.ticket}).catch(()=>{});
    }
  },[]);
  const run=useCallback((body:object)=>{
    stop();
    const job={ticket:crypto.randomUUID(),controller:new AbortController()};
    ref.current=job;
    setBusy(true);setError('');setResult(undefined);
    api<T>(endpoint,{...body,ticket:job.ticket},job.controller.signal).then(r=>{
      if(ref.current===job) setResult(r);
    }).catch(e=>{if(ref.current===job)setError(e.message);}).finally(()=>{
      if(ref.current===job){ref.current=null;setBusy(false);}
    });
  },[endpoint,stop]);
  useEffect(()=>stop,[stop]);
  const progress=busy ? <div className="job-progress" role="status">خواندن نمونه‌های محلی…
    <button className="secondary" onClick={()=>{stop();setBusy(false);setError('محاسبه لغو شد.');}}>لغو</button>
  </div> : error && <p className="error" role="alert">{error}</p>;
  return {result,run,progress,busy};
}

export type Place={lon:number;lat:number;radius:number};
type Entry={id:number;name:string;date:string;status:'valid'|'unmasked'|'empty'|'error';legacy:boolean;error?:string};
type History={items:Entry[];missing:number;more:boolean};

function Scene({place,item}:{place:Place;item:Entry}) {
  const {result,run,progress}=useLocal<{png:string;bounds:Bounds;mask:boolean}>('scene');
  useEffect(()=>run({...place,id:item.id}),[place,item,run]);
  return <section>
    <div className="time-frame">{progress}
      {result && <><img src={imageUrl(result.png)} alt={item.name}/><i/></>}
    </div>
    <bdi dir="auto">{item.name}</bdi> • {item.date ? faDate(item.date):'تاریخ تصویربرداری نامعلوم'}
    {result && <div className="extent" dir="ltr">WGS84 • {result.bounds.map(v=>v.toFixed(6)).join(', ')}</div>}
    {result && !result.mask && <p>اعتبار مشاهده‌ای نامعلوم است. مقدار متناهی بدون ماسک یا NoData ثبت شده است.</p>}
  </section>;
}

function TimePage({data,place}:{data:History;place:Place}) {
  const dated=data.items.filter(e=>e.status==='valid' && e.date);
  const unknown=data.items.filter(e=>e.status==='valid' && !e.date);
  const unmasked=data.items.filter(e=>e.status==='unmasked');
  const other=data.items.filter(e=>e.status==='empty'||e.status==='error');
  const [id,choose]=useState((dated[0]||unknown[0]||unmasked[0])?.id);
  const active=data.items.find(e=>e.id===id);
  const index=dated.findIndex(e=>e.id===id);
  function list(label:string,items:Entry[]) {
    return items.length>0 && <section><h3>{label} · {num(items.length)}</h3>
      {items.map(e=><button key={e.id} aria-pressed={id===e.id} onClick={()=>choose(e.id)}>
        <bdi>{e.name}</bdi><small dir="ltr">{e.date||'نامعلوم'}</small></button>)}</section>;
  }
  return <>
    <div className="time-grid">
      <div>
        {active ? <Scene key={id} place={place} item={active}/> : <p>در این صفحه پیکسل قابل نمایش پیدا نشد.</p>}
        {!!dated.length && <>
          <label>نوار زمان • قدیم به جدید {index>=0 && ' • '+num(index+1)+' از '+num(dated.length)}
            <input aria-label="نوار زمان" dir="ltr" type="range" min={0} max={dated.length-1} value={Math.max(0,index)}
              disabled={dated.length===1} onChange={e=>choose(dated[+e.target.value].id)}/></label>
          <div className="time-ends" dir="ltr"><span>{dated[0].date}</span><span>{dated.at(-1)?.date}</span></div>
        </>}
      </div>
      <div className="time-list">
        {list('پیکسل معتبر با تاریخ تصویربرداری',dated)}
        {list('پیکسل معتبر، تاریخ نامعلوم',unknown)}
        {list('اعتبار نامعلوم • بدون ماسک یا NoData',unmasked)}
        {!!other.length && <section><h3>بدون نمونهٔ معتبر یا در دسترس</h3>
          {other.map(e=><p key={e.id}><bdi>{e.name}</bdi> • {e.error||'پیکسل نامعتبر یا بیرون رستر'}</p>)}</section>}
      </div>
    </div>
    {data.items.some(e=>e.legacy) && <p>برای تکمیل تاریخ‌های کاتالوگ قدیمی، پوشه را یک بار «بررسی مجدد» کنید.</p>}
    <p>{num(data.missing)} فایل بدون مرجع مکانی قابل استفاده در آرشیو، خارج از جست‌وجوی نقطه‌اند.</p>
  </>;
}

export function TimeDialog({place,close}:Close & {place:Place}) {
  const [page,setPage]=useState(1);
  const {result,run,progress,busy}=useLocal<History>('history');
  useEffect(()=>run({...place,page}),[page,place,run]);
  return <Dialog title="ماشین زمان محله" close={close} wide>
    <div className="time-ends"><bdi dir="ltr">WGS84 · {place.lat.toFixed(6)}°, {place.lon.toFixed(6)}°</bdi>
      <div className="actions">
        <button className="secondary" disabled={busy||page===1} onClick={()=>setPage(page-1)}>قبلی</button>
        صفحه {num(page)}
        <button className="secondary" disabled={!result?.more} onClick={()=>setPage(page+1)}>بعدی</button>
      </div>
    </div>
    {progress}
    {result && <TimePage data={result} place={place}/>}
    <p>جست‌وجو در کل آرشیو شخصی، حداکثر ۲۴ نامزد مکانی در هر صفحه. نوار زمان همین صفحه فقط تاریخ صریح تصویربرداری دارد. زمان تغییر فایل و برچسب عمومی TIFF کنار گذاشته شده‌اند. مرکز و گستره در تمام تاریخ‌ها ثابت‌اند. روشنایی پیش‌نمایش ممکن است جداگانه تنظیم شود.</p>
  </Dialog>;
}

type Delta={images:string[];bounds:Bounds;common:number;width:number;height:number;scores:string;masks:boolean[];byte:boolean};
type Choice={name:string;id:number;gain:number;total:number;mask:boolean};
type Plan={selected:Choice[];total:number;remaining:number;problems:{id:number;name:string;error:string}[];
  tested:number;skipped:number;truncated:boolean;samples:number;geometry:GeoJSON.Geometry;
  points:[number,number,number][];shares:number[]};
const legend=[['پوشش منتخب','#15ce9d'],['معتبر در تصاویر دیگر','#599dff'],['نامعلوم','#f2b34a'],['بدون نمونهٔ معتبر','#ed6074']];

function AnalysisMap({plan,delta,overlay,source}:{plan?:Plan;delta?:Delta;overlay?:string;source?:number}) {
  const ref=useRef<HTMLDivElement>(null);
  const mapRef=useRef<L.Map|null>(null);
  useEffect(()=>{
    const map=mapRef.current=L.map(ref.current!,{crs:L.CRS.EPSG4326,zoomSnap:0,maxZoom:21,
      preferCanvas:true,attributionControl:false});
    relief().setOpacity(.68).addTo(map);
    const remove=addStreets(map,()=>{},()=>{});
    if(plan) {
      const area=L.geoJSON(plan.geometry,{style:{color:'#417387',weight:2,fillOpacity:.08}});
      map.fitBounds(area.getBounds(),{padding:[18,18]});
      area.addTo(map);
      for(const [lat,lon,kind] of plan.points)
        L.circleMarker([lat,lon],{color:'#182733',weight:.6,radius:4,fillOpacity:.95,
          fillColor:legend[kind][1]}).bindTooltip(legend[kind][0]).addTo(map);
    } else if(delta) {
      const [w,s,e,n]=delta.bounds;
      map.fitBounds([[s,w],[n,e]],{padding:[12,12]});
    }
    const obs=new ResizeObserver(()=>map.invalidateSize());
    obs.observe(ref.current!);
    return ()=>{obs.disconnect();remove();map.remove();mapRef.current=null;};
  },[plan,delta]);
  useEffect(()=>{
    if(!delta || !mapRef.current) return;
    const [w,s,e,n]=delta.bounds;
    const bounds=L.latLngBounds([s,w],[n,e]);
    const group=L.layerGroup().addTo(mapRef.current);
    if(source!==undefined && source<2)
      L.imageOverlay(imageUrl(delta.images[source]),bounds,{pane:'overlayPane',opacity:.86}).addTo(group);
    if(overlay) L.imageOverlay(overlay,bounds,{pane:'overlayPane',className:'change-layer'}).addTo(group);
    return ()=>{group.remove();};
  },[delta,source,overlay]);
  return <>
    <div ref={ref} className="gap-map review-map" dir="ltr" aria-label={plan?'نقشهٔ نمونه‌های پوشش':'نقشهٔ اختلاف پیکسل‌ها'}/>
    <small dir="ltr">Natural Earth · Protomaps · © OpenStreetMap contributors · ODbL · openstreetmap.org/copyright</small>
  </>;
}

function highlight(delta:Delta,sensitivity:number) {
  const raw=atob(delta.scores);
  const c=document.createElement('canvas');
  c.width=delta.width;c.height=delta.height;
  const ctx=c.getContext('2d')!;
  const pixels=ctx.createImageData(c.width,c.height);
  const threshold=1+Math.round((100-sensitivity)*254/99);
  let count=0;
  for(let i=0;i<raw.length;i+=2) {
    const score=raw.charCodeAt(i)+256*raw.charCodeAt(i+1);
    if(score===65535) pixels.data.set([53,66,85,185],2*i);
    else if(score>=threshold) {
      pixels.data.set([255,66,25,205],2*i);
      count++;
    }
  }
  ctx.putImageData(pixels,0,0);
  return {url:c.toDataURL(),count,threshold};
}

type ChangeStatus = {
  phase?:'waiting'|'project'|'read'|'render'; percent?:number;
  image?:number; completed?:number; windows?:number; result?:Delta; error?:string;
};
type ChangeView={before:number;after:number;zoom:number;x:number;y:number;side:number};

function useChangeMap({before,after,zoom,x,y,side}:ChangeView) {
  const [state,update]=useState<ChangeStatus>({phase:'waiting'});
  const [attempt,retry]=useState(0);
  const cancel=useRef(()=>{});
  useEffect(()=>{
    const ticket=crypto.randomUUID();
    let active=true,started=false,finished=false;
    let timer:number|undefined;
    const stop=()=>{
      active=false;
      window.clearTimeout(timer);
      if(started && !finished) {
        finished=true;
        void api('changes/cancel',{ticket}).catch(()=>{});
      }
    };
    cancel.current=()=>{
      stop();
      update({error:'پردازش لغو شد. انتخاب تصاویر و کادر حفظ شده‌اند.'});
    };
    async function poll(first=false) {
      try {
        const status=first
          ? await api<ChangeStatus>('changes/start',{ticket,before,after,zoom,x,y,side})
          : await api<ChangeStatus>('changes/status',{ticket});
        started=true;
        // If the user closed the dialog during registration, cancel the
        // newly acknowledged ticket even though no poll will follow.
        if(!active) return stop();
        finished=!!(status.result||status.error);
        update(status);
        if(!finished) timer=window.setTimeout(()=>void poll(),first?75:200);
      } catch(e) {
        if(active) {
          stop();
          update({error:(e as Error).message});
        }
      }
    }
    update({phase:'waiting',percent:0});
    void poll(true);
    return stop;
  },[before,after,zoom,x,y,side,attempt]);
  const busy=!state.error && !state.result;
  const label=state.phase==='read' ? 'تصویر '+num(state.image!)+' از ۲ • '+num(state.completed!)+' از '+num(state.windows!)+' پنجره'
    : state.phase==='project' ? 'تطبیق مختصات تصویر '+num(state.image!)+' از ۲'
    : state.phase==='render' ? 'ساخت نقشه و پیش‌نمایش‌ها' : 'در انتظار پردازش';
  const progress=busy ? <div className="change-progress" role="status">
    <div className="job-progress"><b>{label}</b><span>{percent(state.percent||0)}</span>
      <button className="secondary" onClick={()=>cancel.current()}>لغو پردازش</button>
    </div>
    <progress max="100" value={state.percent||0} aria-label="پیشرفت مقایسه"/>
    <small>درصد بر اساس پنجره‌های هر تصویر است. لغو بین خواندن‌ها انجام می‌شود.</small>
  </div> : state.error && <div className="job-progress">
    <p className="error" role="alert">{state.error}</p>
    <button className="secondary" onClick={()=>retry(i=>i+1)}>اجرای دوباره</button>
  </div>;
  return {busy,progress,result:state.result};
}

export function ChangeDialog({pair,close,compare}:Close & {pair:Photo[];compare:()=>void}) {
  const [sensitivity,setSensitivity]=useState(89);
  const [source,setSource]=useState(1);
  const [zoom,setZoom]=useState(1);
  const [x,setX]=useState(.5);
  const [y,setY]=useState(.5);
  const [side,setSide]=useState(448);
  const [a,b]=pair;
  const {result,progress,busy}=useChangeMap({before:a.id,after:b.id,x,y,zoom,side});
  const layer=useMemo(()=>result && highlight(result,sensitivity),[result,sensitivity]);
  return <Dialog title="نقشهٔ تغییرات" close={close} wide>
    <div className="view-actions">
      <button className="secondary" onClick={compare}>بازبینی دستی قبل و بعد</button>
      <button className="secondary" disabled={busy||zoom<=1} onClick={()=>setZoom(zoom/2)}>کادر بازتر −</button>
      <button className="secondary" disabled={busy||zoom>=128} onClick={()=>setZoom(zoom*2)}>کادر نزدیک‌تر +</button>
      ×{num(zoom)}
      {zoom>1 && <div dir="ltr">{['←','↑','↓','→'].map((arrow,i)=>
        <button key={arrow} className="secondary" disabled={busy} onClick={()=>{
          const d=.4/(zoom-1);
          setX(Math.max(0,Math.min(1,x+[-d,0,0,d][i])));
          setY(Math.max(0,Math.min(1,y+[0,-d,d,0][i])));
        }}>{arrow}</button>)}</div>}
    </div>
    <div className="change-settings">
      <label>وضوح مقایسه<select aria-label="وضوح مقایسه" disabled={busy} value={side} onChange={e=>setSide(+e.target.value)}>
        <option value="224">سریع • ضلع بلند ۲۲۴</option>
        <option value="448">معمولی • ضلع بلند ۴۴۸</option>
        <option value="768">ریزتر • ضلع بلند ۷۶۸</option>
      </select></label>
      <p>در همهٔ حالت‌ها از تمام کادر مشترک نمونه می‌گیریم. این مقایسه تقریبی است و ممکن است تغییرات ریز دیده نشوند. وضوح ریزتر می‌تواند زمان بیشتری ببرد.</p>
    </div>
    {progress}
    {result && layer && <>
      <div className="fields">
        <label>زیرلایه<select value={source} onChange={e=>setSource(+e.target.value)}>
          <option value={0}>{a.name}</option><option value={1}>{b.name}</option><option value={2}>نقشهٔ پایه</option>
        </select></label>
        <label>حساسیت {num(sensitivity)} • آستانه {num(layer.threshold)} از ۲۵۵
          <input type="range" min={1} max={100} value={sensitivity} onChange={e=>setSensitivity(+e.target.value)}/></label>
      </div>
      <AnalysisMap delta={result} overlay={layer.url} source={source}/>
      <div className="legend"><span><i style={{background:'#ff4219'}}/>اختلاف بالای آستانه</span>
        <span><i style={{background:'#475569'}}/>فاقد نمونهٔ مشترک</span>
        <b className="change-count">{num(layer.count)} از {num(result.common)} نمونهٔ معتبر مشترک • {percent(100*layer.count/result.common)}</b>
      </div>
      <p>میانگین اختلاف مطلق سه کانال نمایشی در شبکهٔ مشترک WGS84 با نزدیک‌ترین پیکسل، {num(result.width)} × {num(result.height)} نمونه.
        {result.byte?' مقادیر ۸ بیتی.':' کشش مشترک صدک ۲ تا ۹۸ برای هر کانال.'}
        {!result.masks.every(Boolean) && ' دست‌کم یک تصویر ماسک یا NoData ندارد. اعتبار آن فقط طبق مقادیر متناهی ثبت‌شده است.'}</p>
    </>}
    <p><bdi>{a.name}</bdi> و <bdi>{b.name}</bdi> • اختلاف یک نشانهٔ بصری برای بازبینی است. فصل، ابر، سایه، حسگر و جابه‌جایی ثبت تصویر هم می‌توانند باعث اختلاف شوند. این ابزار ابر را تشخیص نمی‌دهد و علت تغییر را تعیین نمی‌کند. برای محاسبهٔ مجدد از دکمه‌های کادر استفاده کنید.</p>
  </Dialog>;
}

export function PlanDialog({query,close}:Close & {query:string}) {
  const [target,setTarget]=useState('95');
  const [limit,setLimit]=useState('5');
  const [allowUnmasked,setAllow]=useState(false);
  const {result,run,progress,busy}=useLocal<Plan>('plan');
  const [last,setLast]=useState('');
  const settings={target:+target,limit:+limit,allowUnmasked,query};
  const key=JSON.stringify(settings);
  return <Dialog title="پوشش بیشتر با عکس کمتر" close={close} wide>
    <form onSubmit={e=>{e.preventDefault();setLast(key);run(settings);}}>
      <div className="fields">
        <label>هدف پوشش (درصد)<input type="number" min="0.1" step="0.1" max="100" required value={target} onChange={e=>setTarget(e.target.value)}/></label>
        <label>سقف تصاویر<input type="number" min="1" max="32" required value={limit} onChange={e=>setLimit(e.target.value)}/></label>
      </div>
      <label className="plan-check"><input type="checkbox" checked={allowUnmasked} onChange={e=>setAllow(e.target.checked)}/>
        برای تصاویر بدون ماسک، آلفا یا NoData، مقادیر متناهی را طبق دادهٔ ثبت‌شده معتبر فرض کن</label>
      <button className="primary" disabled={busy}>پیشنهاد تصاویر</button>
    </form>
    {progress}
    {result && last===key && <>
      <div className="plan-summary">
        <strong>پوشش تقریبی {percent(result.total)}</strong> · باقی‌مانده {percent(result.remaining)} · {num(result.selected.length)} تصویر
        {result.total+1e-9<+target && ' • هدف به دست نیامد'}
      </div>
      <AnalysisMap plan={result}/>
      <div className="legend">{legend.map(([title,color],i)=><span key={i}>
        <i style={{background:color}}/>{title} {percent(result.shares[i])}</span>)}</div>
      <ol className="choices">{result.selected.map(item=><li key={item.id}>
        <bdi>{item.name}</bdi>{!item.mask && ' (بدون ماسک)'} • سهم افزوده {percent(item.gain)} • مجموع {percent(item.total)}
      </li>)}</ol>
      <p>{num(result.samples)} نقطهٔ نمونه از کل محدوده · {num(result.tested)} نامزد بررسی‌شده · {num(result.skipped)} خارج از سقف
        {result.truncated && ' • فهرست مکانی بیش از ۵۱۲ مورد داشت. نقاط فاقد شاهد مثبت نامعلوم‌اند.'}</p>
      {!!result.problems.length && <details><summary>اعتبار نامعلوم یا خواندن ناموفق • {num(result.problems.length)} مورد</summary>
        {result.problems.map(p=><p key={p.id}><bdi>{p.name}</bdi> • {p.error}</p>)}</details>}
    </>}
    <p>با فیلترهای فعلی، از ۵۱۲ نتیجهٔ نخست شاخص مکانی به ترتیب شناسه، حداکثر ۳۲ تصویر با بیشترین اشتراک مساحتی بررسی می‌شوند. نقاط دستی و فایل‌های بی‌موقعیت کنار گذاشته می‌شوند. زمان پردازش ۳۰ ثانیه، سقف برآورد خواندن ۱۲۸ MiB برای هر تصویر و ۵۱۲ MiB در کل است. لغو بین خواندن بلوک‌ها انجام می‌شود.</p>
    <p>شبکهٔ نمونه‌برداری هم‌مساحت کروی با وزن مساحت هر بخش و حدود ۱۰۲۴ نقطه، حفره‌های چندضلعی را حذف می‌کند. روش حریصانه هر بار بیشترین پوشش افزوده را برمی‌گزیند. نتیجه تقریبی است و کمترین تعداد ممکن را تضمین نمی‌کند. عوارض ریز ممکن است دیده نشوند. اعتبار پیکسل به معنی نبود ابر نیست.</p>
  </Dialog>;
}
