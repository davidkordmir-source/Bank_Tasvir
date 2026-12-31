import {reducedMotion} from './dream';
import type {ArchiveAction} from './Archive';
import {version} from '../../package.json';
import {ReactNode, useEffect, useRef, useState} from 'react';
import {ArrowUpLeft, Check, Copy, EyeOff, FileText, Folder, FolderMinus, FolderOpen, ImageOff, LocateFixed, MapPin, RefreshCw, Star, X} from 'lucide-react';
import {api, cloudLabel, faDate, Filters, num, Photo, photoVersion, Scan, sprite, Summary} from './model';

export function Dialog({title, close, children, wide}: {title: string; close: () => void; children: ReactNode; wide?: boolean}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current!.showModal();
    const dialog = ref.current!;
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} aria-label={title} className={wide ? 'wide' : ''} onCancel={e=>{e.preventDefault(); close();}}
    onClick={e => { if (e.target === e.currentTarget) close(); }}>
    <div className="dialog-content">
      <header><h2 dir="auto">{title}</h2><button className="plain" aria-label="بستن" onClick={close}><X size={20}/></button></header>
      {children}
    </div>
  </dialog>;
}

export function ImportDialog({scan, roots, close, start, cancel, changed}: {
  changed:(added:boolean)=>void; scan: Scan; roots: Summary['roots']; close: () => void; start: (path: string) => Promise<void>; cancel: () => void;
}) {
  const [path, setPath] = useState('');
  const [remove,setRemove] = useState<Summary['roots'][number]>();
  async function sources(command:{paths:string[]}|{id:number;enabled:boolean}|{action:'remove';id:number;confirmed:true}) {
    setBusy(true);
    setError('');
    try {
      await api('sources', command);
      if ('paths' in command) setPath('');
      changed('paths' in command);
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);setRemove(undefined);}
  }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(folder?: string) {
    setError('');
    setBusy(true);
    try {
      if (folder !== undefined) await start(folder);
      else {
        const picked = await api<{path: string}>('choose', {});
        if (picked.path) setPath(p=>p.trim() ? p.trim()+'\n'+picked.path : picked.path);
      }
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  const running = scan.phase === 'running';
  return <Dialog title="پوشه‌های آرشیو" close={close}>
    <p>تغییرات تصاویر JPEG، PNG، WebP، BMP، TIFF، BigTIFF و JPEG 2000 در پوشهٔ محلی یا اشتراکی و زیرپوشه‌هایش خودکار در آرشیو دیده می‌شود. برای ECW باید درایور محلی دارای مجوز فعال باشد. فایل‌های اصلی در مسیر خود می‌مانند.</p>
    {running ?
      <div className="progress">
        <span><RefreshCw size={17} className="spin"/> در حال بررسی {num(scan.scanned)} تصویر</span>
        <bdi dir="ltr">{scan.folder}</bdi>
        <button className="secondary" onClick={cancel}>توقف بررسی</button>
      </div>
      : <form onSubmit={e => {
          e.preventDefault();
          const paths = path.split(/\r?\n/).map(p=>p.trim()).filter(Boolean);
          if (paths.length===1) void submit(paths[0]);
          else void sources({paths});
        }}>
        <label htmlFor="folder">مسیر پوشه‌ها • هر مسیر در یک سطر</label>
        <div className="input-row">
          <textarea rows={3} id="folder" value={path} dir="ltr" onChange={e => setPath(e.target.value)}
            placeholder={scan.windows ? 'D:\\Satellite\\GeoTIFF' : '/data/GeoTIFF'}/>
          {scan.windows && <button className="secondary" type="button" disabled={busy} onClick={() => submit()}><FolderOpen size={17}/> انتخاب</button>}
        </div>
        <button className="primary full" disabled={!path.trim() || busy}>شروع فهرست‌سازی</button>
      </form>}
    {error && <p className="error" role="alert">{error}</p>}
    {scan.phase !== 'idle' && !running && <div className="report">
      <b>{scan.phase === 'failed' ? 'بررسی ناموفق بود' : scan.phase === 'done' ? 'نتیجهٔ آخرین بررسی' : 'بررسی متوقف شد'}</b>
      <p>{num(scan.scanned)} فایل بررسی شد • {num(scan.skipped)} بدون تغییر • {num(scan.errors)} نیازمند بررسی</p>
      {!!scan.removed && <p>{num(scan.removed)} مسیر قدیمی از فهرست خارج شد.</p>}
      {scan.warning && <p className="error">{scan.warning}</p>}
    </div>}
    {roots.length > 0 && <div className="source-list">
      <h3>پوشه‌های ثبت‌شده</h3>
      <p>با قطع اتصال، تصاویر پوشه از نتایج و دسته‌ها پنهان می‌شوند. فایل‌ها و اطلاعات فهرست حفظ می‌شوند.</p>
      {roots.map(root => <div key={root.id}><Folder size={19}/><span><bdi dir="ltr">{root.path}</bdi>
        <small>{num(root.count)} تصویر • {!root.enabled ? 'قطع‌شده' : scan.offline.includes(root.path)
          ? 'دسترسی ناقص است. تلاش دوباره خودکار است.' : scan.checking?.includes(root.id) ? 'در حال بررسی' : 'همگام‌سازی خودکار'}</small></span>
        {!!root.enabled && <button title="بررسی مجدد پوشه" disabled={busy || running} className="secondary" onClick={() => submit(root.path)}>
          <RefreshCw size={14}/>
        </button>}
        <button className="secondary toggle-source" disabled={busy} onClick={()=>sources({id:root.id,enabled:!root.enabled})}>
          {root.enabled ? 'قطع اتصال' : 'اتصال دوباره'}</button>
        <button className="secondary remove-source" disabled={busy || running} title="حذف پوشه از فهرست"
          aria-label="حذف پوشه از فهرست" onClick={()=>setRemove(root)}><FolderMinus size={16}/>حذف از فهرست</button>
      </div>)}
    </div>}
    {remove && <Dialog title="حذف پوشه از فهرست" close={()=>{if (!busy) setRemove(undefined);}}>
      <p className="file-path" dir="ltr">{remove.path}</p>
      <p>این مسیر از فهرست پوشه‌های برنامه حذف می‌شود. پوشهٔ اصلی و فایل‌های آن روی دیسک دست‌نخورده می‌مانند. اتصال پوشه‌های دیگر تغییری نمی‌کند.</p>
      <p>برای اتصال دوباره می‌توانید همین مسیر را اضافه کنید. برای توقف موقت از «قطع اتصال» استفاده کنید.</p>
      <div className="actions">
        <button className="secondary" disabled={busy} onClick={()=>setRemove(undefined)}>انصراف</button>
        <button className="primary" disabled={busy} onClick={()=>sources({action:'remove',id:remove.id,confirmed:true})}>
          <FolderMinus size={16}/>فقط از فهرست حذف شود</button>
      </div>
    </Dialog>}
  </Dialog>;
}

export function FilterDialog({filters, demo, roots, apply, close}: {
  filters: Filters; demo: boolean; roots: Summary['roots']; apply: (patch: Partial<Filters>) => void; close: () => void;
}) {
  const [draft, setDraft] = useState(filters);
  return <Dialog title="فیلتر تصاویر" close={close}>
    <form onSubmit={e => {e.preventDefault(); apply(draft); close();}}>
      <div className="fields">
        <label>از تاریخ میلادی<input type="date" max={draft.to} value={draft.from} onChange={e => setDraft({...draft, from:e.target.value})}/></label>
        <label>تا تاریخ میلادی<input type="date" min={draft.from} value={draft.to} onChange={e => setDraft({...draft, to:e.target.value})}/></label>
      </div>
      {!demo && <><p>تاریخ از برچسب زمان TIFF و در صورت نبود آن از زمان آخرین تغییر فایل خوانده می‌شود.</p>
        <label>باندهای تصویر<select value={draft.bands} onChange={e => setDraft({...draft,bands:e.target.value})}>
          <option value="">همه باندها</option><option value="single">تک‌باند</option><option value="multi">چندباند</option>
        </select></label>
        <label>پوشه مبدأ<select value={draft.root_id} onChange={e => setDraft({...draft,root_id:e.target.value})}>
          <option value="">همه پوشه‌ها</option>{roots.filter(r=>r.enabled).map(r => <option key={r.id} value={r.id} dir="ltr">{r.path}</option>)}
        </select></label></>}
      <div className="actions">
        <button className="primary">اعمال فیلترها</button>
        <button type="button" className="secondary" onClick={() => {apply({from:'',to:'',bands:'',root_id:''}); close();}}>پاک کردن فیلترها</button>
      </div>
    </form>
  </Dialog>;
}

export function Preview({photo, offline, large=false}: {photo: Photo; offline: boolean; large?: boolean}) {
  const [failed, setFailed] = useState<string>();
  useEffect(() => {if (!offline) setFailed(undefined);}, [offline,photo.path]);
  if (photo.sample !== null) return <div className="example" style={sprite(photo.sample)}/>;
  const src = '/api/preview?id=' + photo.id + '&v=' + photoVersion(photo) + (large ? '&large=1' : '');
  if (failed === src || !photo.width) return <span className="no-preview"><ImageOff/>{large && 'پیش‌نمایش در دسترس نیست'}</span>;
  return <img alt={photo.name} loading={large ? 'eager' : 'lazy'} src={src} onError={() => setFailed(src)}/>;
}

export function Favorite({photo, toggle}: {photo: Photo; toggle: (p: Photo) => void}) {
  return <button className={'favorite' + (photo.favorite ? ' marked' : '')} aria-pressed={!!photo.favorite}
    title={photo.favorite ? 'حذف از علاقه‌مندی‌ها' : 'افزودن به علاقه‌مندی‌ها'} onClick={() => toggle(photo)}>
    <Star size={16} fill={photo.favorite ? 'currentColor' : 'none'}/>
  </button>;
}

const MB = 1_000_000;
const decimalMB = new Intl.NumberFormat('fa-IR', {maximumFractionDigits:6});
const fileSize = (bytes:number) => decimalMB.format(bytes / MB)+' مگابایت (MB)';
const roleNames = {original:'اصل', preview:'پیش‌نمایش', unknown:'بدون برچسب', conflict:'برچسب‌های ناسازگار'};
type OriginalFile = {photo:Photo; role:keyof typeof roleNames; format:string; error?:string; version:string};
type Originals = {reason:string; selected:number|null; files:OriginalFile[]};

function available(file:OriginalFile) {
  return !file.error && file.role !== 'preview';
}

function OriginalImage({file}: {file:OriginalFile}) {
  const [failed, setFailed] = useState(false);
  if (failed) return <span className="original-status" role="alert"><ImageOff/>
    خواندن فایل اصلی ممکن نشد. دسترسی به فایل را بررسی کنید و برای تصاویر بزرگ از نمایشگر دسکتاپ استفاده کنید.
  </span>;
  return <img alt={file.photo.name} src={'/api/original?id='+file.photo.id+'&v='+encodeURIComponent(file.version)}
    onError={()=>setFailed(true)}/>;
}

export function DetailDialog({photo:source, offline, windows, toggle, archive, locate, close, origin}: {
  origin?:DOMRect;
  offline: boolean; archive: ArchiveAction;
  photo: Photo; windows: boolean; toggle: (p: Photo) => void; locate: (p:Photo) => void; close: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState('');
  const demo = source.sample !== null;
  const [choices, setChoices] = useState<Originals>();
  const [loadError, setLoadError] = useState('');
  const [manual, setManual] = useState<OriginalFile>();
  const [mb, setMB] = useState(50);
  const [draftMB, setDraftMB] = useState('50');
  useEffect(() => {
    if (demo) return;
    const controller = new AbortController();
    api<Originals>('originals?id='+source.id+'&mb='+mb, undefined, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setChoices(result);
      setLoadError('');
    }).catch(e => {
      if (controller.signal.aborted) return;
      setChoices(undefined);
      setLoadError(e.message);
    });
    return () => controller.abort();
  }, [source, offline, demo, mb]);

  // Never silently switch files when a manual choice changes during a rescan.
  const chosen = choices?.files.find(f => available(f) && (manual
    ? f.photo.id===manual.photo.id && f.version===manual.version
    : f.photo.id===choices.selected));
  const photo = chosen?.photo ?? source;
  useEffect(()=>{setCopied(false);setError('');}, [photo.id, photo.path]);
  const preview=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    // Trace only the frame. Never rasterise, recolour or animate the source pixels.
    if (!origin || reducedMotion() || !Element.prototype.animate) return;
    const frame=document.createElement('span');
    frame.setAttribute('aria-hidden','true');
    frame.className='dream-transition';
    const end=()=>frame.remove();
    const id=requestAnimationFrame(()=>{
      if (!preview.current || reducedMotion()) return;
      const target=preview.current.getBoundingClientRect();
      preview.current.closest('dialog')?.append(frame);
      Object.assign(frame.style,{left:target.x+'px',top:target.y+'px',width:target.width+'px',height:target.height+'px'});
      const move='translate('+(origin.x-target.x)+'px,'+(origin.y-target.y)+'px) scale('+
        (origin.width/target.width)+','+(origin.height/target.height)+')';
      const animation=frame.animate([{transform:move,opacity:1},{transform:'none',opacity:0}],
        {duration:185,easing:'cubic-bezier(.15,.7,.25,1)'});
      animation.onfinish=end;
    });
    function motion(){if(reducedMotion()) end();}
    window.addEventListener('atlas:motion',motion);
    return ()=>{window.removeEventListener('atlas:motion',motion);cancelAnimationFrame(id);end();};
  },[origin]);
  async function action(name: 'copy'|'reveal') {
    try {
      setError('');
      if (name === 'copy') {
        await navigator.clipboard.writeText(photo.path);
        setCopied(true);
      }
      if (name === 'reveal') await api('reveal', {id: photo.id});
    } catch (e) {setError((e as Error).message);}
  }
  return <Dialog title={photo.name} wide close={close}>
    <div className="details">
      <div ref={preview} className="large-preview">
        {demo ? <Preview offline={offline} photo={photo} large/> : chosen
          ? <OriginalImage key={photo.id+':'+chosen.version} file={chosen}/>
          : <span className="original-status" role="status">{loadError || (!choices ? 'در حال بررسی فایل‌ها…'
            : choices.files.some(available) ? 'فایل اصلی را انتخاب کنید.' : 'فایل اصلی در دسترس نیست.')}</span>}
        {(demo || chosen) && <Favorite photo={photo} toggle={toggle}/>}
      </div>
      <div className="metadata">
        {!demo && <div className="original-limit">
          <h3>انتخاب فایل اصلی</h3>
          <label>سقف احتمالی پیش‌نمایش (MB)
            <input name="mb" type="number" dir="ltr" min="0" max="10000" step="1" value={draftMB}
              onChange={e => {
                const field = e.currentTarget;
                setDraftMB(field.value);
                if (field.value && field.validity.valid) setMB(field.valueAsNumber);
              }} onBlur={()=>setDraftMB(String(mb))}/>
          </label>
          <small>هر MB یک میلیون بایت است. صفر برای خاموش کردن در همین نمایش</small>
        </div>}
        {choices && <section className="original-files">
          <p role="status">{manual ? chosen ? 'انتخاب دستی برای این نمایش' : 'فایل انتخابی تغییر کرده یا در دسترس نیست. دوباره انتخاب کنید.' : choices.reason}</p>
          <div role="radiogroup" aria-label="فایل اصلی">
            {choices.files.map(f => <label key={f.photo.id}>
              <input type="radio" name="original-file" value={f.photo.id} checked={chosen===f}
                disabled={!available(f)} onChange={()=>setManual(f)}/>
              <span><bdi>{f.photo.name}</bdi>
                <small>{roleNames[f.role]} {f.format && <>· <bdi>{f.format}</bdi> </>}
                  {f.photo.width > 0 && <>· <bdi dir="ltr">{num(f.photo.width)} × {num(f.photo.height)}</bdi> </>}
                  · {fileSize(f.photo.size)}</small>
                {mb > 0 && available(f) && f.photo.size <= mb * MB && <small className="small-file">
                  حجم این فایل در حد آستانه یا کمتر است. اصل فشرده همچنان قابل انتخاب است.
                </small>}
                {f.error && <small className="error">{f.error}</small>}
              </span>
            </label>)}
          </div>
        </section>}
        {(demo || chosen) && <>
        <h3><MapPin size={19}/>{photo.mappable && [photo.country, photo.region].filter(Boolean).join('، ') || 'بدون موقعیت ثبت‌شده'}</h3>
        <dl>
          {photo.mappable && photo.lat !== null && photo.lon !== null && <>
            <dt>مرکز تصویر</dt>
            <dd dir="ltr">{photo.lat.toFixed(5)}, {photo.lon.toFixed(5)}</dd>
          </>}
          <dt>تاریخ فایل</dt><dd>{faDate(photo.date)}</dd>
          {!demo && <>
            {photo.nearby && photo.distance_m!=null && photo.mappable && <>
              <dt>نزدیک‌ترین نام ثبت‌شده</dt><dd>{photo.nearby} · {num(Math.round(photo.distance_m))} متر تا مرکز تصویر</dd>
            </>}
            <dt>پوشش ابر</dt><dd>{cloudLabel(photo)}</dd>
            <dt>زمین‌مرجع فایل</dt><dd>{photo.geo_state === 'failed' ? 'خطای خواندن' :
              photo.mappable ? 'دارد' :
              photo.geo_state === 'invalid' ? 'نامعتبر' : 'ندارد'}</dd>
            <dt>سیستم مختصات</dt><dd dir="ltr">{photo.crs || '—'}</dd>
            {photo.resolution !== null && <><dt>اندازه تقریبی پیکسل</dt><dd>{num(photo.resolution)} متر</dd></>}
            {!!photo.width && <><dt>ابعاد پیکسلی</dt><dd dir="ltr">{num(photo.width)} × {num(photo.height)}</dd>
              <dt>باند و نوع داده</dt><dd>{num(photo.bands)} • {photo.dtype}</dd></>}
            <dt>حجم فایل</dt><dd>{fileSize(photo.size)}</dd>
          </>}
        </dl>
        {demo && <p>تصویر و اطلاعات این نمونه برای نمایش امکانات برنامه شبیه‌سازی شده‌اند.</p>}
        {photo.error && <p className="error">{photo.error}</p>}
        {photo.mappable && <button className="secondary full" onClick={()=>locate(photo)}><LocateFixed size={16}/> نمایش روی نقشه</button>}
        {!demo && <>
          {!photo.mappable && <p>موقعیت معتبر در دسترس نیست. این تصویر روی نقشه یا کره نمایش داده نمی‌شود.</p>}
          <button className="secondary full" onClick={()=>archive({photo,action:'report'})}><FileText size={16}/>گزارش بررسی تصویر</button>
          <p dir="ltr" className="file-path">{photo.path}</p>
          <div className="actions">
            {windows && <button className="secondary" onClick={() => action('reveal')}><ArrowUpLeft size={15}/> نمایش در پوشه</button>}
            <button className="secondary" onClick={() => action('copy')}>{copied ? <Check size={15}/> : <Copy size={15}/>} کپی مسیر</button>
            <button className="secondary" onClick={()=>archive({photo,action:'hide'})}><EyeOff size={16}/>پنهان کردن از آرشیو</button>
          </div>
        </>}
        {error && <p className="error">{error}</p>}
        </>}
      </div>
    </div>
  </Dialog>;
}

export function Help({close,keys}: {close: () => void;keys:Record<string,string>}) {
  return <Dialog title="راهنمای بانک تصویر" close={close}>
    <p>نسخهٔ برنامه <bdi dir="ltr">v{version}</bdi></p>
    <h3>فضای کار Atlas Dream</h3>
    <p>با «فرمان سریع» {keys.palette&&<kbd dir="ltr">{keys.palette}</kbd>} ابزار را پیدا کنید. کلیدهای بالا و پایین برای گزینش، Enter برای اجرا و Esc برای بازگشت هستند. در «ظاهر و حرکت» می‌توانید تم، کاهش حرکت، حالت کم‌مصرف و میان‌برها را تنظیم کنید.</p>
    <p>با «نقشه» و «آرشیو» نمای کار را عوض کنید. «بازگشت» هر دو را کنار هم نشان می‌دهد. «حالت تمرکز» قاب‌های اضافه را تا بازگشت کنار می‌گذارد. برای کارت‌های بزرگ‌تر آیکون «گالری سینمایی» را کنار نمای شبکه‌ای بزنید.</p>
    <h3>افزودن آرشیو</h3>
    <p>از «افزودن پوشه» برای معرفی مسیر محلی یا اشتراکی استفاده کنید. هنگام شروع برنامه و در حین کار، افزودن، حذف و تغییر نام فایل‌ها خودکار در آرشیو منعکس می‌شود. اگر اتصال قطع شود، فهرست قبلی حفظ و اتصال دوباره بررسی می‌شود. آرشیو نمونه مستقل است.</p>
    <h3>نمایش فایل اصلی</h3>
    <p>در آرشیو روی تصویر کلیک کنید تا نام، قالب، ابعاد پیکسلی، حجم و دلیل انتخاب فایل را ببینید. اگر انتخاب قطعی نیست، فایل دلخواه را برای همین بار انتخاب کنید. پیش‌نمایش‌ها فقط در گالری دیده می‌شوند.</p>
    <h3>مدیریت تصاویر و پوشه‌ها</h3>
    <p>روی تصویر در گالری یا فهرست راست‌کلیک کنید تا گزارش بررسی را بخوانید، تصویر را پنهان کنید یا در ویندوز، محل آن را باز کنید. «بدون مختصات» برای بررسی تصویرهایی است که مکان معتبر ندارند. این تصاویر روی نقشه یا کره دیده نمی‌شوند.</p>
    <p>برای برگرداندن تصویر، «پنهان‌شده‌ها» را در کتابخانه باز کنید. از مرورگر نمی‌توان فایل اصلی را حذف کرد. برای کنار گذاشتن یک پوشه از فهرست به «افزودن پوشه» بروید. پوشه و فایل‌های آن روی دیسک می‌مانند.</p>
    <h3>گالری و میز کار</h3>
    <p>در «آرشیو من» گالری را باز کنید. با نوار پایین یا ورود شمارهٔ تصویر به بخش دیگری از آرشیو بروید. خط زمان از تاریخ ثبت استفاده می‌کند. اگر تاریخ ثبت مشخص نباشد، تصویر در انتهای فهرست می‌آید. در فیلترها نام کامل سنجنده را بنویسید. جست‌وجوی بالای گالری بخشی از نام سنجنده را نیز می‌یابد.</p>
    <p>با «ذخیره» از فیلترهای فعلی یک مجموعهٔ هوشمند بسازید. وضعیت بازبینی به نسخهٔ هر فایل مربوط است و در همهٔ صف‌ها اعمال می‌شود. در «سلامت آرشیو» می‌توانید بررسی محتوای فایل‌های احتمالاً یکسان را شروع یا متوقف کنید.</p>
    <p>تصاویر را از مشخصات به میز کار اضافه کنید. برای نشانه‌گذاری، عنوان را بنویسید و روی تصویر کلیک کنید. پیش از خروج یادداشت‌ها را ذخیره کنید. گزارش تصویری شامل پیش‌نمایش و یادداشت‌هاست و می‌تواند اطلاعات شخصی داشته باشد.</p>
    <h3>نقشه‌نگاری</h3>
    <p>روی میز کار، «لایه‌ها» را بزنید. تا هشت تصویر مختصات‌دار را مرتب کنید و از آیکون چشم برای نمایش هم‌زمان استفاده کنید. برش فقط کادر خروجی را عوض می‌کند. فایل GeoTIFF باندهای انتخابی بالاترین لایهٔ نمایان را با نمونه‌برداری نزدیک‌ترین همسایه نگه می‌دارد. تنظیمات نمایش در خروجی تصویری ترکیبی اعمال می‌شوند.</p>
    <h3>تولید ارتوفوتو</h3>
    <p>در «کارگاه» به «تولید ارتوفوتو» بروید. برای بررسی وضعیت JP2 و ECW روی فهرست قالب‌ها بزنید. اگر درایور مجاز ECW فعال نیست، با نرم‌افزار محلی دارای مجوز، نسخهٔ جداگانهٔ GeoTIFF بسازید و مختصات، باندها، ماسک و مدل سنجنده را بررسی کنید.</p>
    <p>برای تصحیح تصویر ماهواره‌ای، مدل RPC00B همان تصویر و ارتفاع بیضوی WGS84 برحسب متر در GeoTIFF تک‌باند لازم است. فقط تصاویر از قبل ارتوتصحیح‌شده را در حالت «ارتوفوتوی آماده» وارد کنید. مختصات به‌تنهایی نشانهٔ تصحیح نیست.</p>
    <p>پس از پیش‌نمایش، محصول اصلی GeoTIFF در پوشهٔ تازه ذخیره می‌شود. اگر قالب خروجی دیگری هم انتخاب کرده‌اید، نسخهٔ همراه در همان پوشه قرار می‌گیرد. مجوز خواندن ECW لزوماً شامل تولید ECW نیست.</p>
    <h3>رفتن به مختصات</h3>
    <p>روی «مختصات» در نقشه بزنید{keys.goto&&<> یا از <kbd dir="ltr">{keys.goto}</kbd> استفاده کنید</>}. ورودی را با جهت‌ها یا ترتیب مشخص وارد کنید، تبدیل را بررسی کنید و «نمایش روی نقشه» را بزنید. با ضربدر کنار مختصات، نشان موقت پاک می‌شود.</p>
    <h3>جست‌وجوی جغرافیایی</h3>
    <p>کشور و منطقه با نقطهٔ مرکزی و مرزهای تقریبی Natural Earth تعیین می‌شوند. با ابزار کادر روی نقشه یا ورود چندضلعی GeoJSON با مختصات WGS84، تصاویر را به ترتیب پوشش، وضوح و تازگی ببینید. «نقشهٔ کمبود آرشیو» از مرز هندسی تصاویر استفاده می‌کند.</p>
    <p>پس از انتخاب محدوده، روی کارت تصویر «سنجش پوشش واقعی» را بزنید. سهم پیکسل‌های معتبر از کل محدوده با نمونه‌گیری از فایل برآورد می‌شود. بخش‌های بیرون تصویر سهم معتبر ندارند. در «روش و محدودیت سنجش» معیارهای اعتبار را ببینید. این سنجش قابل لغو است و ترتیب نتایج را تغییر نمی‌دهد.</p>
    <h3>ماشین زمان محله</h3>
    <p>در «آرشیو من» ماشین زمان را بزنید و نقطه‌ای روی نقشه انتخاب کنید. نوار زمان فقط نمونه‌های معتبر دارای تاریخ تصویربرداری صریح را نشان می‌دهد.</p>
    <h3>نقشهٔ تغییرات</h3>
    <p>دو تصویر را برای مقایسه انتخاب کنید. در «نقشهٔ تغییرات» وضوح را انتخاب کنید. تمام کادر در چند مرحله نمونه‌برداری می‌شود. می‌توانید پردازش را لغو و با همان کادر دوباره اجرا کنید. حساسیت را تنظیم کنید و تفاوت‌ها را با «قبل و بعد» بازبینی کنید. رنگ قرمز نشان‌دهندهٔ اختلاف بصری است. نبود نمونهٔ معتبر مشترک خاکستری است.</p>
    <h3>پوشش بیشتر با عکس کمتر</h3>
    <p>پس از رسم کادر یا ورود چندضلعی، درصد هدف و سقف تعداد تصاویر را مشخص کنید. پیشنهاد بر اساس نمونه‌های معتبر با بیشترین پوشش افزوده است. فایل‌های اصلی جابه‌جا نمی‌شوند و پوشش و تعداد تصاویر بهینهٔ قطعی نیستند.</p>
    <h3>نقشهٔ پایه و بزرگ‌نمایی</h3>
    <p>برای بزرگ‌نمایی در نقطهٔ دلخواه، نشانگر را روی آن بگذارید و چرخ ماوس را بچرخانید. روی صفحهٔ لمسی دو انگشت را از هم باز کنید. نوار میان نقشه و گالری را بکشید تا فضای هر بخش تغییر کند. برای بازنشانی روی نوار دو بار کلیک کنید.</p>
    <p>نمای ماهواره‌ای از تصاویر محلی Blue Marble ناسا استفاده می‌کند. برای دیدن تصویر خودتان، از منوی نقشه «انتخاب فایل نقشه» را بزنید. اگر تصویر مختصات ندارد، چهار مرز جغرافیایی آن را در WGS84 وارد کنید. نقشهٔ پایه مستقل از پوشه‌های آرشیو است.</p>
    <h3>جزئیات شهری و شیپ‌فایل</h3>
    <p>برای خیابان‌ها و ساختمان‌ها «جزئیات جهان» را بزنید. مسیر فایل محلی <bdi>Protomaps Basemap v4</bdi> با پسوند <bdi>.pmtiles</bdi> را وارد کنید. «فعال‌سازی نقشه» را بزنید و روی شهر زوم کنید. فایل باید روی دستگاه بماند. جزئیات به پوشش داده بستگی دارد.</p>
    <p>نقشهٔ بغداد همراه برنامه است. برای افزودن منطقه، فایل <bdi dir="ltr">.btmap</bdi> را بدون استخراج کنار <bdi dir="ltr">Start-BankTasvir.cmd</bdi> بگذارید و برنامه را دوباره اجرا کنید.</p>
    <p>برای دسته‌بندی دائمی، پس از ورود لایهٔ چندضلعی «ساخت دسته از شیپ‌فایل» را بزنید. فیلد نام یا نام دستی و مسیر والد را انتخاب کنید. دسته‌ها در ستون کناری آرشیو من باقی می‌مانند. تصاویر دارای اشتراک مساحتی در همهٔ دسته‌های مرتبط دیده می‌شوند. این عضویت هندسی است و با تغییر تصاویر پوشه به‌روز می‌شود.</p>
    <p>از «افزودن شیپ‌فایل» یک ZIP یا فایل‌های هم‌نام <bdi dir="ltr">.shp .shx .dbf .prj</bdi> را انتخاب کنید. لایه‌ها تا زمان باز بودن صفحه روی نقشه می‌مانند. برای جست‌وجوی محدودهٔ چندضلعی، «محدودهٔ تحلیل» را بزنید.</p>
    <h3>قبل و بعد</h3>
    <p>در آرشیو من، دو تصویر زمین‌مرجع دارای هم‌پوشانی را از روی کارت‌ها انتخاب کنید. برای مقایسه، جداکننده را بکشید یا با Tab انتخاب کنید و کلید جهت را بزنید.</p>
    <h3>دسترسی محلی</h3>
    <p>پایگاه داده و پیش‌نمایش‌ها در پوشهٔ محلی برنامه ذخیره می‌شوند. برای نسخهٔ اصلی به درایو منبع نیاز دارید. در ویندوز، محل پیش‌فرض داده‌ها <bdi dir="ltr">%LOCALAPPDATA%\BankTasvir</bdi> است.</p>
    <h3>منابع</h3>
    <p>نقشهٔ جهانی از Protomaps و بسته‌های محلی از برش‌های Geofabrik استفاده می‌کنند. مجوز پایگاه دادهٔ برداری در <bdi dir="ltr">bank/data/ODbL-1.0.txt</bdi> آمده است.</p>
    <p dir="ltr">© OpenStreetMap contributors · ODbL 1.0<br/>https://www.openstreetmap.org/copyright</p>
    <p>نقشهٔ طبیعی، مرزها و شهرها از Natural Earth و نمای ماهواره‌ای از NASA Blue Marble در basemap-data هستند. تصاویر بخش نمونه با هوش مصنوعی تولید شده‌اند.</p>
  </Dialog>;
}
