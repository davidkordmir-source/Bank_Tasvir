import {useEffect, useRef, useState} from 'react';
import {ArrowUp, Binary, CheckCircle2, Columns2, Eye, FolderOpen, Layers, Maximize2, Sparkles, Square, X} from 'lucide-react';
import {api, normalizeNumbers, num, Photo, size} from './model';
import {ArchiveSearch, available, eligible, FormatGuide, Formats} from './Orthophoto';
import './resolution.css';

const modes=[
  ['science','علمی',Binary,'مقادیر اصلی هر باند تکرار می‌شوند. مختصات، ماسک و اطلاعات طیفی در فایل اصلی حفظ می‌شوند.'],
  ['ai','هوش مصنوعی',Sparkles,'مدل FSRCNN برای عکس‌های عمومی است. بافت تخمینی ممکن است نادرست باشد. خروجی ۸ بیتی فقط برای نمایش است.'],
  ['multi','چندتصویری',Layers,'۲ تا ۸ تصویر ثبت‌شده، دست‌کم ۵۰٪ هم‌پوشانی، باندهای سازگار و جابه‌جایی زیرپیکسلی لازم است. محدوده از نخستین تصویر است.'],
] as const;
type Mode=typeof modes[number][0];
type Output='tif'|'jp2'|'ecw';
type Drivers=Formats&{models:Record<string,boolean>;model_help:string};
type Result={
  width:number;height:number;before:string;after:string;path:string;scale:number;mode:Mode;scope:'preview'|'full';
  coverage:number;inputs:{name:string;width:number;height:number}[];count:number;dtype:string;required_bytes:number;
  model:null|{model:string;backend:string};modelled_pct?:number;multiple_pct?:number;
  fusion:null|{frames:{overlap_pct:number;sample_check:null|{valid_pairs:number}}[]};
  crs:string|null;units:string|null;source_step:number[]|null;nominal_step:number[]|null;
  center_metres:number[]|null;nominal_center_metres:number[]|null;
  downsample_rmse:number[]|null;display_bands:number[];display_limits:number[];warnings:string[];
  extra:null|{file:string;lossless:boolean;sha256:string};output_sha256?:string;
};
type Job={phase:'idle'|'running'|'done'|'failed'|'cancelled';task:string;progress:number;message:string;job:string;result:Result|null};
const precision=new Intl.NumberFormat('fa-IR',{maximumSignificantDigits:6});
const pair=(n:number[]|null)=>n?<bdi dir="ltr">{n.map(v=>precision.format(v)).join(' × ')}</bdi>:'نامعلوم';
const units:Record<string,string>={degree:'درجه',metre:'متر',foot:'فوت','US survey foot':'فوت نقشه‌برداری آمریکا'};

function numbers(raw:string) {
  const values=normalizeNumbers(raw.trim()).replaceAll('٫','.').split(/[،,\s]+/).filter(Boolean);
  if (!values.every(v=>/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(v)&&Number.isFinite(Number(v))))
    throw Error('برای باندها و دامنهٔ نمایش عدد وارد کنید.');
  return values.map(Number);
}

function Comparison({r}:{r:Result}) {
  const [cut,move]=useState(50);
  const position=(e:React.PointerEvent<HTMLDivElement>)=>{
    const box=e.currentTarget.getBoundingClientRect();
    move(Math.min(100,Math.max(0, Math.round(100*(e.clientX-box.left)/box.width))));
  };
  const src=r.inputs[0], unit=r.units && (units[r.units]??r.units);
  return <>
    <div className="sr-plate" dir="ltr">
      <div className="sr-photo" onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);position(e);}}
        onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId)) position(e);}}>
        <img src={r.after} draggable={false} alt="خروجی"/>
        <img src={r.before} draggable={false} alt="ورودی" style={{clipPath:'inset(0 '+(100-cut)+'% 0 0)'}}/>
        <i style={{left:cut+'%'}}><Columns2 size={17}/></i>
      </div>
    </div>
    <div className="wb-row sr-cut" dir="ltr">
      ورودی<input type="range" min="0" max="100" value={cut} aria-label="مرز مقایسهٔ قبل و بعد" onChange={e=>move(Number(e.target.value))}/>
      <strong>خروجی</strong>
    </div>
    <div className="ortho-numbers">
      <div>ورودی<strong>{pair([src.width,src.height])}</strong></div>
      <div>شبکهٔ خروجی<strong>{pair([r.width,r.height])}</strong></div>
      <div>پوشش {r.scope==='full'?'کل تصویر':'برش'}<strong>{num(r.coverage)}٪</strong></div>
      <div>تفکیک واقعی<strong>نامعلوم</strong></div>
    </div>
    <div className="ortho-report">
      {r.model&&<p><strong><bdi>{r.model.model}</bdi> · نمایشی</strong> · <bdi>{r.model.backend}</bdi> · استفاده از مدل در {num(r.modelled_pct!)}٪ پیکسل‌های معتبر</p>}
      {r.fusion&&<p><strong>Drizzle</strong> · مشارکت حداقل دو تصویر در {num(r.multiple_pct!)}٪ پیکسل‌های معتبر</p>}
      <p>گام ورودی {pair(r.source_step)} {unit} · گام اسمی خروجی {pair(r.nominal_step)} {unit} · <bdi>{r.crs||'بدون مختصات'}</bdi></p>
      {r.center_metres&&<p>فاصلهٔ تقریبی در مرکز تصویر، ورودی {pair(r.center_metres)} متر · خروجی {pair(r.nominal_center_metres)} متر</p>}
      {r.warnings.map((w,i)=><p key={i} className="wb-warning">{w}</p>)}
      <details className="sr-detail">
        <summary>کیفیت، ورودی‌ها و فضای لازم</summary>
        <p>حجم پیشنهادی {size(r.required_bytes)} · {num(r.count)} باند · <bdi>{r.dtype}</bdi></p>
        <p>باندهای نمایش <bdi dir="ltr">{r.display_bands.map(num).join(', ')}</bdi> · حدود روشنایی <bdi dir="ltr">{r.display_limits.map(n=>precision.format(n)).join(' – ')}</bdi></p>
        {r.downsample_rmse&&<p>اختلاف RMS پس از بازکاهش در {r.model?'نمایش ۸ بیتی':'مقادیر خام'} <bdi dir="ltr">
          {r.downsample_rmse.map(n=>precision.format(n)).join(' / ')}</bdi>. این کنترل، دقت در برابر مرجع مستقل را نمی‌سنجد.</p>}
        {r.inputs.map((item,k)=><p key={k}>{num(k+1)} · <bdi dir="auto">{item.name}</bdi>
          {r.fusion&&<> · هم‌پوشانی {num(r.fusion.frames[k].overlap_pct)}٪
            {k>0&&<> · {num(r.fusion.frames[k].sample_check!.valid_pairs)} جفت نمونه</>}</>}</p>)}
      </details>
      {r.path?<div className="sr-files">
        <strong><CheckCircle2 size={16}/> خروجی بازخوانی شد</strong>
        <p><bdi>resolution.tif</bdi> · <bdi>report.json</bdi> · قبل و بعد
          {r.fusion&&<> · <bdi>support.tif</bdi></>}
          {r.extra&&<> · <bdi>{r.extra.file}</bdi> {r.extra.lossless?'بدون اتلاف':'با اتلاف'}</>}</p>
        <div className="wb-path" dir="ltr">{r.path}</div>
        <details className="ortho-extra"><summary>شناسهٔ SHA-256</summary>
          <code dir="ltr">{r.output_sha256}</code>{r.extra&&<code dir="ltr">{r.extra.sha256}</code>}
        </details>
      </div>:<p>این برش از تصویر است. فایل نهایی روی تمام تصویر ساخته می‌شود.</p>}
    </div>
  </>;
}

export type ResolutionRecipe={mode:Mode;scale:number;gpu:boolean;output:Output;limits:number[];bands:number[];focus:number[]};
export function Resolution({active,photos,sources,recipe}:{active:boolean;photos:Photo[];sources:()=>void;recipe?:ResolutionRecipe}) {
  const [mode,setMode]=useState<Mode>(recipe?.mode??'science'), [scale,zoom]=useState(recipe?.scale??2);
  const [gpu,useGpu]=useState(recipe?.gpu??false), [confirmed,confirm]=useState(false);
  const [scenes,select]=useState<Photo[]>([]), [rows,setRows]=useState<Photo[]>([]), [output,deliver]=useState<Output>(recipe?.output??'tif');
  const [authorization,license]=useState(false), [write,grant]=useState(false);
  const [limits,stretch]=useState(recipe?.limits.join(', ')??''), [bands,channels]=useState(recipe?.bands.join(', ')??'');
  const [focus,pan]=useState(recipe?.focus.map(String)??['50','50']);
  const [caps,drivers]=useState<Drivers>(), [job,update]=useState<Job>(), [busy,block]=useState(false);
  const [error,warn]=useState(''), [preview,approved]=useState(''), [reload,refresh]=useState(0);
  const stage=useRef<HTMLDivElement>(null), tracked=useRef<string|null>(recipe?'':null);
  const options=new Map([...rows,...photos,...scenes].filter(eligible).map(p=>[p.id,p]));
  const multi=mode==='multi', ai=mode==='ai', running=job?.phase==='running', locked=busy||running;
  const r=job?.result, needsECW=scenes.some(p=>/\.ecw$/i.test(p.name));
  const help=!caps?'':ai&&!caps.models[scale]?caps.model_help:
    output==='jp2'?caps.jp2_write_help:output==='ecw'?caps.ecw_write_help:'فایل اصلی، گزارش و هر دو پیش‌نمایش در پوشه‌ای تازه ذخیره می‌شوند.';
  const ready=!!caps&&(!ai||caps.models[scale])&&(!multi||confirmed&&scenes.length>=2)&&scenes.length>0&&
    scenes.every(p=>available(p,caps))&&(!needsECW||authorization)&&
    (output==='tif'||(output==='jp2'?caps.jp2_write:caps.ecw_write&&write));
  const reset=()=>{
    tracked.current='';approved('');update(undefined);warn('');
  };
  const choose=(files:Photo[])=>{
    select(files);confirm(false);license(false);grant(false);reset();
  };
  useEffect(()=>{
    if (!active) return;
    const c=new AbortController();
    api<Drivers>('resolution',{action:'formats'},c.signal).then(result=>{if (!c.signal.aborted) drivers(result);})
      .catch(e=>{if(!c.signal.aborted) warn(e.message);});
    return ()=>c.abort();
  },[active,reload]);
  useEffect(()=>{
    if (!active||busy) return;
    const c=new AbortController();
    let timer:number;
    const poll=async()=>{
      try {
        const state=await api<Job>('resolution',{action:'status'},c.signal);
        if(c.signal.aborted) return;
        if(tracked.current===state.job || state.phase==='running' || tracked.current===null&&state.task==='start') {
          if (tracked.current!==state.job) approved('');
          tracked.current=state.job;
          update(state);
        }
        if(state.phase!=='running') return;
      } catch(e) {if(c.signal.aborted) return;warn((e as Error).message);}
      timer=window.setTimeout(poll,450);
    };
    void poll();
    return ()=>{c.abort();clearTimeout(timer);};
  },[active,busy,reload]);
  const submit=async(action:'preview'|'start'|'cancel')=>{
    block(true);warn('');
    try {
      const area=focus.map(s=>normalizeNumbers(s.trim()));
      if(action!=='cancel'&&area.some(s=>!/^\d{1,3}$/.test(s)||Number(s)>100))
        throw Error('جای کادر را از صفر تا صد درصد وارد کنید.');
      const args=action==='cancel'?{action,job:job?.job}:{
        action,ids:scenes.map(p=>p.id),mode,scale,gpu:ai&&gpu,scene_confirmed:confirmed,output,
        limits:numbers(limits),bands:numbers(bands),focus:area.map(Number),
        ecw_confirmed:authorization,ecw_write_confirmed:write,...(action==='start'?{preview_job:preview}:{})};
      const next=await api<Job>('resolution',args);
      tracked.current=next.job;
      update(next);
      approved(action==='preview'?next.job:'');
      if(window.innerWidth<900) stage.current?.scrollIntoView({block:'start'});
    } catch(e) { warn((e as Error).message); }
    finally {block(false);refresh(v=>v+1);}
  };
  return <div className="wb-scroll ortho sr">
    <div className="ortho-layout">
      <div className="ortho-settings">
        <header className="wb-row"><Maximize2 size={22}/><h2>افزایش وضوح</h2><span className="spacer"/>
          <button className="secondary" disabled={locked} onClick={sources}><FolderOpen size={16}/>پوشه‌ها</button>
        </header>
        <fieldset disabled={locked}>
          <div className="ortho-modes sr-modes">
            {modes.map(([key,name,Icon])=><button key={key} aria-pressed={mode===key}
              onClick={()=>{if(mode!==key){setMode(key);choose(scenes.slice(0,1));}}}><Icon size={16}/>{name}</button>)}
          </div>
          <p>{modes.find(m=>m[0]===mode)![3]}</p>
          <div className="ortho-modes sr-factor">{[2,4].map(n=><button key={n} aria-pressed={n===scale}
            disabled={ai&&!!caps&&!caps.models[n]} dir="ltr" onClick={()=>{zoom(n);reset();}}>{num(n)}×</button>)}</div>
          {ai&&<label className="ortho-check"><input type="checkbox" checked={gpu} onChange={e=>{useGpu(e.target.checked);reset();}}/>
            شتاب OpenCL در صورت امکان و بازگشت خودکار به CPU</label>}
          <section>
            <h3><span>۱</span>انتخاب از آرشیو</h3>
            {caps&&<FormatGuide formats={caps}/>}
            <ArchiveSearch change={setRows} formats={caps}/>
            <label>{multi?'افزودن تصویر هم‌پوشان':'تصویر ورودی'}
              <select aria-label="تصویر ورودی" value={multi?'':scenes[0]?.id??''} disabled={scenes.length>=8}
                onChange={e=>{const p=options.get(Number(e.target.value));choose(p?(multi?[...scenes,p]:[p]):[]);}}>
                <option value="" disabled={multi}>از آرشیو انتخاب کنید…</option>
                {[...options.values()].map(p=><option key={p.id} title={p.path} value={p.id} disabled={!available(p,caps)||
                  multi&&(!p.mappable||scenes.some(s=>s.id===p.id))}>{p.name} · {num(p.bands)} باند · {p.crs||"بدون مختصات"} · #{num(p.id)}</option>)}
              </select>
            </label>
            {multi&&scenes.map((p,k)=><div key={p.id} className="wb-row ortho-source">
              <strong>{k?num(k+1):'مرجع'}</strong><bdi className="wb-elide" title={p.path}>{p.name}</bdi>
              <span className="spacer"/>
              {k>0&&<button className="plain" aria-label="انتخاب به عنوان مرجع" onClick={()=>choose([p,...scenes.filter(s=>s!==p)])}><ArrowUp size={16}/></button>}
              <button className="plain" aria-label="حذف از فهرست" onClick={()=>choose(scenes.filter(s=>s!==p))}><X size={15}/></button>
            </div>)}
            {multi&&<label className="ortho-check"><input type="checkbox" checked={confirmed} onChange={e=>{confirm(e.target.checked);reset();}}/>
              ثبت هندسی، باندهای پیوسته، کالیبراسیون، ثبات صحنه و نبود ابر را بررسی کردم.</label>}
            {needsECW&&<label className="ortho-check"><input type="checkbox" checked={authorization} onChange={e=>{license(e.target.checked);reset();}}/>
              مجوز محلی خواندن ECW را تأیید می‌کنم</label>}
          </section>
          <section>
            <h3><span>۲</span>جای برش پیش‌نمایش</h3>
            <div className="ortho-grid">{['از چپ، درصد','از بالا، درصد'].map((name,i)=><label key={name}>{name}
              <input inputMode="numeric" maxLength={3} dir="ltr" value={focus[i]} onChange={e=>{pan(focus.map((n,k)=>i===k?e.target.value:n));reset();}}/>
            </label>)}</div>
            <details>
              <summary>تنظیم باند و روشنایی</summary>
              <p>یک باند یا سه باند قرمز، سبز و آبی. خالی یعنی خودکار. در روش علمی و چندتصویری فقط روی نمایش اثر دارد.</p>
              <label>باندها<input value={bands} maxLength={36} dir="ltr" placeholder="3, 2, 1" onChange={e=>{channels(e.target.value);reset();}}/></label>
              <label>حد پایین و بالای روشنایی<input value={limits} maxLength={70} dir="ltr" placeholder="0, 4095" onChange={e=>{stretch(e.target.value);reset();}}/></label>
            </details>
          </section>
          <section>
            <h3><span>۳</span>خروجی مستقل</h3>
            <select aria-label="قالب خروجی" value={output} onChange={e=>{deliver(e.target.value as Output);grant(false);reset();}}>
              <option value="tif">GeoTIFF · فایل اصلی</option>
              <option value="jp2">GeoTIFF + JP2 · بدون اتلاف</option>
              <option value="ecw">GeoTIFF + ECW · با اتلاف</option>
            </select>
            <p className="sr-guidance">{help}</p>
            {output==='ecw'&&caps?.ecw_write&&<label className="ortho-check">
              <input type="checkbox" checked={write} onChange={e=>{grant(e.target.checked);reset();}}/>مجوز نوشتن و افت کیفیت ECW را می‌پذیرم</label>}
          </section>
        </fieldset>
        <div className="ortho-actions">
          <button className="secondary" disabled={!ready||locked} onClick={()=>submit('preview')}><Eye size={16}/>پیش‌نمایش</button>
          <button className="primary" disabled={!ready||locked||!preview||preview!==job?.job||job.phase!=='done'}
            onClick={()=>submit('start')}>تولید خروجی</button>
        </div>
      </div>
      <div className="ortho-stage" ref={stage}>
        <header className="wb-row">
          <Columns2 size={21}/><h2>{r?.path?'خروجی نهایی':'مقایسهٔ قبل و بعد'}</h2><span className="spacer"/>
          <strong>{r?.scope==='preview'?'برش پیش‌نمایش':'پردازش محلی'}</strong>
        </header>
        {error&&<div role="alert" className="wb-error">{error}</div>}
        {job?.phase==='failed'&&<div role="alert" className="wb-error">{job.message}</div>}
        {running&&<><progress max="100" value={job.progress} aria-label="پیشرفت"/>
          <div className="wb-row ortho-status"><p role="status">{job.message}</p><span className="spacer"/>
            <button disabled={busy} className="secondary" onClick={()=>submit('cancel')}><Square size={13}/>توقف پردازش</button></div></>}
        {job?.phase==='cancelled'&&<p role="status">{job.message}</p>}
        {r?<Comparison r={r}/>:<div className="ortho-empty wb-empty">
          <div className="wb-row"><Binary/><Columns2/><Maximize2/></div>
          <h3>مقایسه روی یک شبکه</h3>
          <p>نیازی به وارد کردن رزولوشن نیست. گام شبکه از فایل خوانده می‌شود. بدون اطلاعات مکانی، مقیاس زمین نامعلوم می‌ماند.</p>
          <p>فایل اصلی دست‌نخورده می‌ماند. افزایش ابعاد به معنی جزئیات واقعی بیشتر نیست.</p>
        </div>}
      </div>
    </div>
  </div>;
}
