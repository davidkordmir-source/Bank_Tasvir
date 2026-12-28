import {useEffect, useRef, useState} from 'react';
import {
  ArrowDown, ArrowUp, ChartNoAxesCombined, CheckCircle2, ChevronLeft, ChevronRight, CircleHelp, Eye,
  FileCheck2, FolderOpen, Grid2X2, Layers, MountainSnow, Plus, Satellite, Search, Square, X,
} from 'lucide-react';
import {api, normalizeNumbers, num, Photo, Results} from './model';
import './orthophoto.css';

type Mode = 'rpc'|'ortho';
type Output = 'tif'|'jp2'|'ecw';
export type Formats = {jp2:boolean;ecw:boolean;jp2_help:string;ecw_help:string;
  jp2_write:boolean;ecw_write:boolean;jp2_write_help:string;ecw_write_help:string};
type Product = {
  width:number; height:number; epsg:number; pixel:number; coverage:number; overlap:number; preview:string; path:string; check_file?:string;
  extra?:{file:string;driver:string;lossless:boolean;sha256:string}|null;
  inputs:{name:string;contribution:number}[]; warnings:string[]; accuracy:null|{count:number;rmse:number;east_bias:number;north_bias:number;max_error:number};
};
type Job = {
  phase:'idle'|'running'|'done'|'failed'|'cancelled';task:'preview'|'start'|'check';job:string;
  progress:number; message:string; directory:string; result:Product|null;
};
const tiff = (p:Photo)=>/\.(?:tiff?|geotiff|btf|tf8)$/i.test(p.name);
const jpeg2000 = (p:Photo)=>/\.(?:jp2|j2k|j2c|jpc)$/i.test(p.name);
const ecw = (p:Photo)=>/\.ecw$/i.test(p.name);
export const available = (p:Photo,formats?:Formats)=>tiff(p)||(jpeg2000(p)&&formats?.jp2)||(ecw(p)&&formats?.ecw);
const located = (p:Photo)=>p.mappable && !!p.crs;
const inputName = (p:Photo)=>p.name+' · '+num(p.bands)+' باند · '+(located(p)?p.crs:'بدون تبدیل مکانی معتبر')+' · '+p.path;
const precision = new Intl.NumberFormat('fa-IR',{maximumSignificantDigits:6});
export const eligible = (p:Photo)=>p.sample==null&&(tiff(p)||jpeg2000(p)||ecw(p))&&(!p.error||p.geo_state==='missing');
const phaseName = {idle:'آماده',running:'در حال پردازش',done:'تکمیل شد',failed:'ناموفق',cancelled:'لغو شد'};

export function FormatGuide({formats}:{formats:Formats}) {
  return <details className="ortho-formats">
    <summary>
      <span><bdi>TIFF</bdi> فعال</span>
      <span data-missing={!formats.jp2}><bdi>JP2</bdi> {formats.jp2?'فعال':'غیرفعال'}</span>
      <span data-missing={!formats.ecw}><bdi>ECW</bdi> {formats.ecw?'فعال':'غیرفعال'}</span>
      <CircleHelp size={16} aria-label="راهنمای قالب‌ها"/>
    </summary>
    <p><bdi>JPEG 2000</bdi> با پسوندهای <bdi dir="ltr">.jp2 .j2k .j2c .jpc</bdi> خوانده می‌شود،
      به شرط آنکه رمزگشای محلی <bdi>OpenJPEG</bdi> فعال باشد.</p>
    {!formats.jp2&&<p className="wb-warning">{formats.jp2_help}</p>}
    <p className={formats.ecw?'':'wb-warning'}>{formats.ecw_help}</p>
    <p>موقعیت ثبت‌شده در آرشیو جای مدل سنجنده یا تبدیل مکانی داخل تصویر را نمی‌گیرد.</p>
  </details>;
}

// Search explicitly, page by page. Keep selected scenes available across searches.
export function ArchiveSearch({change,formats}:{change:(rows:Photo[])=>void;formats?:Formats}) {
  const [term,edit]=useState(''), [applied,setApplied]=useState('');
  const [results,setResults]=useState<Results>(), [busy,setBusy]=useState(false), [error,setError]=useState('');
  const search=async(q:string,page:number)=>{
    setBusy(true);setError('');
    try {
      const next=await api<Results>('images?demo=0&q='+encodeURIComponent(q)+'&page='+page);
      setResults(next);setApplied(q);change(next.items);
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  };
  return <details className="ortho-search">
    <summary>جست‌وجو در تمام پوشه‌های متصل</summary>
    <form className="wb-row" onSubmit={e=>{e.preventDefault();if (!busy) void search(term.trim(),1);}}>
      <input value={term} onChange={e=>edit(e.target.value)} placeholder="نام یا مسیر فایل" aria-label="جست‌وجوی فایل" maxLength={160}/>
      <button disabled={busy} className="secondary"><Search size={15}/>جست‌وجو</button>
    </form>
    {error&&<p role="alert" className="wb-error">{error}</p>}
    {busy?<p role="status">در حال جست‌وجو…</p>:results&&<div className="wb-row">
      <p role="status">{num(results.items.filter(p=>eligible(p)&&available(p,formats)).length)} فایل با قالب قابل خواندن در این صفحه</p>
      <span className="spacer"/>
      <button className="plain" disabled={results.page===1} aria-label="نتایج قبلی" onClick={()=>search(applied,results.page-1)}><ChevronRight size={17}/></button>
      <bdi>{num(results.page)} / {num(results.pages)}</bdi>
      <button className="plain" disabled={results.page===results.pages} aria-label="نتایج بعدی" onClick={()=>search(applied,results.page+1)}><ChevronLeft size={17}/></button>
    </div>}
  </details>;
}

function LocalText({label,ext,max,value,change,placeholder,valid}:{label:string;ext:string;max:number;value:string;
  valid?:(isValid:boolean)=>void;
  change:(s:string)=>void;placeholder:string}) {
  const [error,setError]=useState('');
  const file=useRef<HTMLInputElement>(null);
  const revision=useRef(0);
  useEffect(()=>()=>{revision.current++;},[]);
  const read=async(f:File)=>{
    const id=++revision.current;
    valid?.(false);
    try {
      if (f.size>4*max) throw Error();
      const text=await f.text();
      if (id!==revision.current) return;
      if (!text.trim()||text.length>max||text.includes('\uFFFD')||text.includes('\0')) throw Error();
      setError('');change(text);valid?.(true);
    } catch {
      if (id===revision.current) setError('فایل باید متنی با کدگذاری UTF-8 و حداکثر '+num(max)+' نویسه باشد. متن را اصلاح یا فایل دیگری انتخاب کنید.');
    }
  };
  return <div className="ortho-text">
    <div className="wb-row">{label}<span className="spacer"/>
      <input type="file" hidden ref={file} accept={ext} aria-label={'فایل '+label}
        onChange={e=>{const f=e.target.files?.[0];e.target.value='';if (f) void read(f);}}/>
      <button className="secondary" onClick={()=>file.current?.click()}><FolderOpen size={16}/>خواندن {ext.includes(',')?'فایل مدل':ext}</button>
    </div>
    <textarea dir="ltr" rows={3} spellCheck={false} aria-label={label} value={value}
      placeholder={placeholder} onChange={e=>{revision.current++;setError('');change(e.target.value);valid?.(true);}}/>
    {(error||value.length>max)&&<p role="alert" className="wb-error">{error||'حداکثر '+num(max)+' نویسه مجاز است.'}</p>}
  </div>;
}

function Report({result:r}:{result:Product}) {
  return <>
    <figure className="ortho-preview">
      <img alt="نمای کوچک‌شدهٔ محصول" src={r.preview}/>
    </figure>
    <div className="ortho-numbers">
      <div>پوشش معتبر{!r.path&&' تقریبی'}<strong>{num(r.coverage)}٪</strong></div>
      <div>ابعاد خروجی<strong dir="ltr">{num(r.width)} × {num(r.height)}</strong></div>
      <div>اندازهٔ پیکسل<strong>{precision.format(r.pixel)} متر</strong></div>
      <div>دستگاه مختصات<strong dir="ltr">EPSG:{r.epsg}</strong></div>
    </div>
    <div className="ortho-report">
      {r.inputs.map((row,i)=><div className="wb-row" key={i}>
        <bdi title={row.name} className="wb-elide">{row.name}</bdi><span className="spacer"/>
        <span>سهم از شبکه</span><strong>{num(row.contribution)}٪</strong>
      </div>)}
      {r.inputs.length>1&&<p>هم‌پوشانی ورودی‌ها در {num(r.overlap)}٪ شبکه</p>}
      {r.warnings.map((w,i)=><p className="wb-warning" key={i}>{w}</p>)}
      {r.path?<><p>پوشهٔ خروجی شامل <bdi>ortho.tif</bdi>، گزارش <bdi>report.json</bdi> و <bdi>preview.png</bdi></p>
        {r.extra&&<details className="ortho-extra">
          <summary>نسخهٔ همراه <bdi>{r.extra.file}</bdi> · {r.extra.lossless?'بدون افت':'با افت کیفیت'}</summary>
          <p>درایور <bdi>{r.extra.driver}</bdi> · SHA-256</p>
          <code dir="ltr">{r.extra.sha256}</code>
        </details>}
        <div className="wb-path" dir="ltr">{r.path}</div></>:
        <p>پیش‌نمایش نمونه‌برداری شده است. پوشش و سهم نهایی با تولید فایل محاسبه می‌شوند.</p>}
      {r.accuracy&&<div className="ortho-accuracy">
        <h3>آخرین گزارش موفق ذخیره‌شده</h3>
        <p><strong>ریشهٔ میانگین مربعات خطای افقی (RMSE) {precision.format(r.accuracy.rmse)} متر روی شبکهٔ تصویرشده</strong>
          {' '}در {num(r.accuracy.count)} نقطهٔ بررسی. نتیجه فقط به همین نمونه‌ها مربوط است.</p>
        <p>بیشترین خطا {precision.format(r.accuracy.max_error)} متر، میانگین اختلاف شرقی {num(r.accuracy.east_bias)} و شمالی {num(r.accuracy.north_bias)} متر روی همین شبکه</p>
        {r.check_file&&<p>گزارش در <bdi>{r.check_file}</bdi> ذخیره شد.</p>}
      </div>}
    </div>
  </>;
}

export type OrthoRecipe={mode:Mode;output:Output;method:string;epsg:number;pixel:number};
export function Orthophoto({active,photos,sources,recipe}:{active:boolean;photos:Photo[];sources:()=>void;recipe?:OrthoRecipe}) {
  const [mode,setMode]=useState<Mode>(recipe?.mode??'rpc'), [rows,setRows]=useState<Photo[]>([]);
  const [scenes,setScenes]=useState<Photo[]>([]), [dem,setDem]=useState<Photo>();
  const [rpc,setRpc]=useState(''), [confirmed,confirm]=useState(false);
  const [formats,setFormats]=useState<Formats>(), [formatError,setFormatError]=useState(false);
  const [licensed,setLicensed]=useState(false);
  const [output,setOutput]=useState<Output>(recipe?.output??'tif'), [writeLicence,setWriteLicence]=useState(false);
  const [rpcValid,setRpcValid]=useState(true);
  const [epsg,setEpsg]=useState(String(recipe?.epsg||'')), [pixel,setPixel]=useState(String(recipe?.pixel||''));
  const [method,setMethod]=useState(recipe?.method??'nearest');
  const fresh=useRef(!!recipe);
  const [csv,setCsv]=useState(''), [job,setJob]=useState<Job>(), [preview,setPreview]=useState('');
  const [error,setError]=useState(''), [statusError,setStatusError]=useState('');
  const [busy,setBusy]=useState(false), [reload,refresh]=useState(0);
  const stage=useRef<HTMLDivElement>(null);
  const isRpc=mode==='rpc', running=job?.phase==='running', blocked=busy||running;
  const result=job?.result;
  const files=new Map([...rows,...photos,...scenes,...(dem?[dem]:[])].filter(eligible).map(p=>[p.id,p]));
  const options=[...files.values()];
  const canCreate=!!preview&&preview===job?.job&&job.task==='preview'&&job.phase==='done';
  const needsLicence=scenes.some(ecw);
  const allowedOutput=output==='tif'||(output==='jp2'?formats?.jp2_write:formats?.ecw_write&&writeLicence);
  const ready=!!scenes.length&&confirmed&&scenes.every(p=>available(p,formats))&&(!needsLicence||licensed)
    &&allowedOutput&&(isRpc?!!dem&&tiff(dem)&&located(dem)&&rpcValid&&rpc.length<=65536:scenes.every(located));

  // The decoder list belongs to the local service, not the browser's image codecs.
  useEffect(()=>{
    if (!active) return;
    const c=new AbortController();
    setFormatError(false);
    api<Formats>('ortho',{action:'formats'},c.signal).then(info=>{
      if (!c.signal.aborted) setFormats(info);
    }).catch(()=>{
      if (!c.signal.aborted) {setFormats(undefined);setFormatError(true);}
    });
    return ()=>c.abort();
  },[active,reload]);

  // Reconnect on tab changes. Poll only while running so a finished PNG is fetched once.
  useEffect(()=>{
    if (!active||busy) return;
    const c=new AbortController();
    let timer:number;
    const poll=async()=>{
      try {
        const next=await api<Job>('ortho',{action:'status'},c.signal);
        if (c.signal.aborted) return;
        if (!fresh.current||next.phase==='running') setJob(next);
        setStatusError('');
        if (next.phase!=='running') return;
      } catch(e) {if (c.signal.aborted) return;setStatusError((e as Error).message);}
      timer=window.setTimeout(poll,650);
    };
    void poll();
    return ()=>{c.abort();clearTimeout(timer);};
  },[active,busy,reload]);

  const reset=()=>{setPreview('');setError('');};
  const select=(chosen:Photo[])=>{
    setScenes(chosen);confirm(false);setLicensed(false);setWriteLicence(false);reset();
    if (isRpc) {setRpc('');setRpcValid(true);}
  };
  const move=(i:number,delta:number)=>{
    const copy=[...scenes];
    copy.splice(i+delta,0,...copy.splice(i,1));select(copy);
  };
  const send=async(action:'preview'|'start'|'check'|'cancel')=>{
    if (busy) return;
    setBusy(true);setError('');fresh.current=false;
    try {
      let args:object={action,job:job?.job};
      if (action==='check') args={...args,checkpoints:csv};
      if (action==='preview'||action==='start') {
        if (!ready) return;
        const code=normalizeNumbers(epsg.trim()), spacing=normalizeNumbers(pixel.trim());
        if (code&&(!/^\d{1,6}$/.test(code)||!Number(code))) throw Error('کد عددی EPSG را وارد کنید یا فیلد را خالی بگذارید.');
        if (spacing&&(!/^(?:\d+\.?\d*|\.\d+)$/.test(spacing)||Number(spacing)<.01||Number(spacing)>10000)) throw Error('اندازهٔ پیکسل باید بین ۰٫۰۱ و ۱۰٬۰۰۰ متر باشد.');
        args={action,mode,ids:scenes.map(p=>p.id),epsg:Number(code),pixel:Number(spacing),method,output,
          ...(needsLicence?{ecw_confirmed:licensed}:{}),
          ...(output==='ecw'?{ecw_write_confirmed:writeLicence}:{}),
          ...(isRpc?{dem_id:dem?.id,rpc_json:rpc.trim(),heights_confirmed:confirmed}:{ortho_confirmed:confirmed}),
          ...(action==='start'?{preview_job:preview}:{})};
      }
      const next=await api<Job>('ortho',args);
      setJob(next);
      if (action==='preview') setPreview(next.job);
      if (action==='start') setCsv('');
      if (window.innerWidth<900&&action!=='check') stage.current?.scrollIntoView({block:'start'});
    } catch(e) {
      setError((e as Error).message);
      if (window.innerWidth<900) stage.current?.scrollIntoView({block:'start'});
    } finally {setBusy(false);}
  };

  return <div className="wb-scroll ortho">
    <div className="ortho-layout">
      <div className="ortho-settings">
        <header className="wb-row"><MountainSnow size={23}/><h2>تولید ارتوفوتو</h2><span className="spacer"/>
          <button className="secondary" onClick={sources} disabled={blocked}><FolderOpen size={16}/>پوشه‌ها</button>
        </header>
        <fieldset disabled={blocked}>
          <div className="ortho-modes">
            <button aria-pressed={isRpc} onClick={()=>{if (!isRpc) {setMode('rpc');select([]);}}}><Satellite size={17}/>تصحیح با RPC</button>
            <button aria-pressed={!isRpc} onClick={()=>{if (isRpc) {setMode('ortho');select([]);}}}><Layers size={17}/>ارتوفوتوی آماده</button>
          </div>
          <p>{isRpc?'تصویر ماهواره‌ای با مدل سنجندهٔ RPC و مدل ارتفاعی GeoTIFF را انتخاب کنید. بازسازی از عکس خام هوایی پشتیبانی نمی‌شود.':
            'یک تا ۸ ارتوفوتوی سازگار انتخاب کنید. داشتن مختصات به‌تنهایی نشان نمی‌دهد که تصویر ارتوتصحیح شده است.'}</p>
          <section>
            <h3><span>۱</span>ورودی‌های محلی</h3>
            {formats?<FormatGuide formats={formats}/>:formatError?
              <div className="wb-row"><p role="alert">وضعیت خواندن JP2 و ECW مشخص نیست.</p>
                <button className="secondary" onClick={()=>refresh(n=>n+1)}>بررسی مجدد</button></div>:
              <p role="status">بررسی قالب‌های محلی…</p>}
            <ArchiveSearch change={setRows} formats={formats}/>
            <label>{isRpc?'تصویر ماهواره‌ای':'افزودن ارتوفوتو'}
              <select value={isRpc?scenes[0]?.id??'':''} disabled={!isRpc&&scenes.length===8}
                onChange={e=>{const p=files.get(Number(e.target.value));select(!p?[]:isRpc?[p]:[...scenes,p]);}}>
                <option value="">{scenes.length===8?'ظرفیت تکمیل است':'انتخاب از آرشیو و میز کار'}</option>
                {options.filter(p=>isRpc?p.id!==dem?.id:!scenes.some(s=>s.id===p.id)).map(p=>
                  <option key={p.id} value={p.id} disabled={!available(p,formats)||(!isRpc&&!located(p))}>
                    {inputName(p)}{!available(p,formats)&&' · رمزگشا غیرفعال است'}</option>)}
              </select>
            </label>
            {isRpc?<><label>مدل ارتفاع تک‌باند (DEM)
              <select value={dem?.id??''} onChange={e=>{setDem(files.get(Number(e.target.value)));confirm(false);reset();}}>
                <option value="">انتخاب GeoTIFF ارتفاع</option>
                {options.filter(p=>tiff(p)&&p.id!==scenes[0]?.id&&p.bands===1&&located(p)).map(p=>
                  <option key={p.id} value={p.id}>{inputName(p)}</option>)}
              </select>
            </label>
            <details>
              <summary>{rpc.trim()?'مدل سنجندهٔ واردشده':'مدل سنجندهٔ داخل تصویر یا فایل RPC'}</summary>
              <p>فقط مدل <bdi>RPC00B</bdi> همان تصویر پشتیبانی می‌شود. اگر مدل داخلی ندارید، فایل
                {' '}<bdi>GDAL JSON</bdi>، XML، RPB یا <bdi dir="ltr">_RPC.TXT</bdi> را انتخاب کنید.
                فایل جانبی خودکار خوانده نمی‌شود.</p>
              <LocalText key={scenes[0]?.id} label="مدل RPC" ext=".json,.xml,.rpb,.txt" max={65536} value={rpc}
                placeholder="RPC00B · GDAL JSON / XML / RPB / _RPC.TXT" valid={ok=>{setRpcValid(ok);reset();}}
                change={s=>{setRpc(s);reset();}}/>
            </details></>:!!scenes.length&&<>
              <p>در هم‌پوشانی‌ها، اولین پیکسل معتبر به ترتیب زیر استفاده می‌شود.</p>
              {scenes.map((p,i)=><div key={p.id} className="wb-row ortho-source">
                <strong>{num(i+1)}</strong><bdi title={p.path} className="wb-elide">{p.name}</bdi><span className="spacer"/>
                <button className="plain" aria-label="افزایش اولویت" disabled={i===0} onClick={()=>move(i,-1)}><ArrowUp size={16}/></button>
                <button className="plain" aria-label="کاهش اولویت" disabled={i===scenes.length-1} onClick={()=>move(i,1)}><ArrowDown size={16}/></button>
                <button className="plain" aria-label="خروج از موزاییک" onClick={()=>select(scenes.filter(s=>s!==p))}><X size={16}/></button>
              </div>)}
            </>}
            {needsLicence&&<label className="ortho-check"><input type="checkbox" checked={licensed}
              onChange={e=>{setLicensed(e.target.checked);reset();}}/>
              تأیید می‌کنم برای خواندن این تصاویر با درایور محلی ECW مجوز معتبر دارم.</label>}
            <label className="ortho-check"><input type="checkbox" checked={confirmed} disabled={!scenes.length||(isRpc&&!dem)}
              onChange={e=>{confirm(e.target.checked);reset();}}/>
              {isRpc?'تأیید می‌کنم ارتفاع‌ها برحسب متر نسبت به بیضوی WGS84 هستند، نه سطح متوسط دریا.':
                'تأیید می‌کنم تمام ورودی‌ها از قبل ارتوتصحیح شده‌اند.'}</label>
          </section>
          <section>
            <h3><span>۲</span>شبکهٔ خروجی</h3>
            <div className="ortho-grid">
              <label>کد EPSG متری<input dir="ltr" inputMode="numeric" maxLength={6} value={epsg}
                onChange={e=>{setEpsg(e.target.value);reset();}} placeholder="UTM خودکار"/></label>
              <label>اندازهٔ پیکسل (متر)<input dir="ltr" inputMode="decimal" maxLength={16} value={pixel}
                onChange={e=>{setPixel(e.target.value);reset();}} placeholder="خودکار"/></label>
            </div>
            <p>UTM روی WGS84 یا کد 3857 با اعوجاج مقیاس. برای انتخاب خودکار، فیلدها را خالی بگذارید.</p>
            <label>بازنمونه‌گیری<select value={method} onChange={e=>{setMethod(e.target.value);reset();}}>
              <option value="nearest">نزدیک‌ترین همسایه · حفظ مقادیر</option>
              <option value="bilinear">دوخطی · داده‌های پیوسته</option>
            </select></label>
            <label>قالب خروجی<select value={output} onChange={e=>{
              setOutput(e.target.value as Output);setWriteLicence(false);reset();
            }}>
              <option value="tif">GeoTIFF · محصول اصلی</option>
              <option value="jp2" disabled={!formats?.jp2_write}>GeoTIFF + JP2 · {formats?.jp2_write?'بدون افت':'غیرفعال'}</option>
              <option value="ecw" disabled={!formats?.ecw_write}>GeoTIFF + ECW · {formats?.ecw_write?'با افت کیفیت':'غیرفعال'}</option>
            </select></label>
            {output==='jp2'&&<p>نسخهٔ همراه JP2 برای یک باند خاکستری یا سه باند RGB از نوع صحیح بدون علامت ۸ یا ۱۶ بیتی است.
              نواحی بدون داده با کانال شفافیت مشخص می‌شوند.</p>}
            {output!=='tif'&&<p>برای باندهای دارای واحد، مقیاس یا آفست علمی فقط GeoTIFF را انتخاب کنید.</p>}
            {output==='ecw'&&<><p className="wb-warning">ECW با افت کیفیت، فقط برای سه باند RGB هشت‌بیتی و پوشش کامل است.
              برای اندازه‌گیری از GeoTIFF استفاده کنید.</p>
              <label className="ortho-check"><input type="checkbox" checked={writeLicence}
                onChange={e=>{setWriteLicence(e.target.checked);reset();}}/>
                مجوز تولید ECW با درایور محلی را دارم و افت کیفیت نسخهٔ همراه را می‌پذیرم.</label></>}
            {formats&&<details className="ortho-write">
              <summary>شرایط تولید JP2 و ECW</summary>
              <p>{formats.jp2_write_help}</p><p>{formats.ecw_write_help}</p>
              <p>هنگام ساخت نسخهٔ همراه، ممکن است درخواست لغو تا پایان کدگذاری منتظر بماند.</p>
            </details>}
          </section>
        </fieldset>
        <div className="ortho-actions">
          <button className={canCreate?'secondary':'primary'} disabled={blocked||!ready} onClick={()=>send('preview')}>
            <Eye size={17}/>پیش‌نمایش</button>
          <button className={canCreate?'primary':'secondary'} disabled={blocked||!ready||!canCreate}
            aria-label={output==='tif'?'تولید GeoTIFF':'تولید GeoTIFF و '+output.toUpperCase()} onClick={()=>send('start')}>
            <FileCheck2 size={17}/>{output==='tif'?'تولید GeoTIFF':'تولید هر دو فایل'}</button>
        </div>
        {statusError&&<p className="wb-error" role="alert">{statusError}</p>}
        <p>هر خروجی در پوشه‌ای تازه ذخیره می‌شود. فایل‌های اصلی تغییر نمی‌کنند.</p>
      </div>
      <div className="ortho-stage" ref={stage} data-phase={job?.phase}>
        <header className="wb-row">
          <Grid2X2 size={20}/><h3>{result?.path?'آخرین محصول ذخیره‌شده':canCreate?'پیش‌نمایش شبکهٔ خروجی':
            result?'پیش‌نمایش قبلی':'بازبینی خروجی'}</h3><span className="spacer"/>
          {job&&<span className="wb-chip" role="status">{phaseName[job.phase]}</span>}
          {running&&<button disabled={busy} className="secondary" onClick={()=>send('cancel')}><Square size={14}/>لغو</button>}
        </header>
        {error&&<p className="wb-error" role="alert">{error}</p>}
        {job?.phase==='failed'?<p className="wb-error" role="alert">{job.message}</p>:
          job&&job.phase!=='idle'&&<p className="ortho-status" role="status">{job.message}{running&&' · '+num(job.progress)+'٪'}</p>}
        {running&&<progress max={100} value={job.progress} aria-label="پیشرفت ارتوفوتو"/>}
        {result?<Report result={result}/>:<div className="ortho-empty wb-empty">
          {running?<><MountainSnow size={60}/><h3>پردازش محلی</h3><p>تا پایان پردازش، برنامه را باز نگه دارید.</p></>:
            <><div className="wb-row">{isRpc?<Satellite/>:<Layers/>}<Plus/><MountainSnow/><ChevronLeft/><Grid2X2/></div>
              <h3>{isRpc?'از تصویر سنجنده تا شبکهٔ زمینی':'یک شبکه برای ارتوفوتوهای آماده'}</h3>
              <p>پس از انتخاب ورودی‌ها و تأیید مشخصات، پیش‌نمایش را اجرا کنید تا ابعاد، پوشش و هشدارهای محصول را پیش از ذخیره ببینید.</p>
              <button className="secondary" disabled={busy} onClick={()=>refresh(n=>n+1)}>بررسی وضعیت پردازش</button></>}
        </div>}
        {result?.path&&<details className="ortho-validation">
          <summary><ChartNoAxesCombined size={17}/> بررسی دقت با نقاط مستقل</summary>
          <p>حداکثر ۲۵۶ نقطهٔ مرجع مستقل با طول و عرض جغرافیایی WGS84 برحسب درجه و ستون و سطر متناظر در فایل نهایی وارد کنید.
            مبدا مرکز پیکسل بالا و چپ با شمارهٔ صفر است. از پیکسل‌های پیش‌نمایش یا مختصات محاسبه‌شده از خود خروجی استفاده نکنید.</p>
          <fieldset disabled={blocked}>
            <LocalText label="نقاط بررسی" ext=".csv" max={32768} value={csv} change={setCsv} placeholder="id,lon,lat,column,row"/>
            {result.accuracy&&<p>نتیجهٔ بالا مربوط به گزارش ذخیره‌شده است. تغییر متن یا بررسی ناموفق آن را به‌روزرسانی نمی‌کند.</p>}
            <button className="secondary" disabled={!csv.trim()||csv.length>32768} onClick={()=>send('check')}>
              <CheckCircle2 size={16}/>ثبت گزارش دقت</button>
          </fieldset>
        </details>}
      </div>
    </div>
  </div>;
}
