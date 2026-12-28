import {useEffect, useRef, useState} from 'react';
import {Activity, BookmarkPlus, Check, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Cloud, Copy, Download,
  EyeOff, FileText, FileWarning, FolderOpen, Frame, GalleryHorizontalEnd, HardDrive, ImageOff, Images,
  Info, Layers3, LayoutGrid, ListChecks, MapPinOff, Menu, Orbit, PanelsTopLeft, Pencil,
  Pin, Plus, Search, SlidersHorizontal, Trash2, X} from 'lucide-react';
import brand from '../../bank/data/brand.svg?url';
import {api, cloudLabel, faDate, Filters, groupCountries, normalizeNumbers, num, Photo, photoVersion, Results, size, Summary, views} from './model';
import {Dialog, Preview} from './Dialogs';
import {ArchiveAction, archiveMenu} from './Archive';
import {CompareDialog, Project} from './Analysis';
import {GlobeDialog} from './Globe';
import {Cartography} from './Cartography';
import {Landscape} from './Landscape';
import './studio.css';

type Query = Record<string, string>;
type Saved = {id:number;name:string;filters:Query};
type Mark = {x:number;y:number;text:string};
type PinItem = Photo & {available:boolean;marks:Mark[];note:string};
type Data = {
  counts: Record<string,number>;
  board:PinItem[];
  collections:Saved[];
  sources:(Summary['roots'][number] & {offline:boolean;checking:boolean;free:number|null;capacity:number|null;size:number})[];
  hashing:{running:boolean;checked:number;errors:number};
};
type Act = (args:object,done?:()=>void)=>Promise<void>;
type Props = {archive:ArchiveAction; reviewHidden:()=>void; summary?: Summary; filters: Filters; project?: Project; revision:number; demo:boolean;
  close:()=>void; open:(p:Photo)=>void; sources:()=>void; offline:(p:Photo)=>boolean};
const reviewViews = {...views,duplicates:'تکراری‌ها'};
const kinds = ['all','duplicates','cloudy','estimated','unknown','missing','failed','favorites'] as const;
const tabs = [['gallery','گالری',LayoutGrid],['time','خط زمان',GalleryHorizontalEnd],
  ['board','میز کار',PanelsTopLeft],['health','سلامت آرشیو',Activity]] as const;
type Tab = typeof tabs[number][0];
const clean = (filters:Query) => Object.fromEntries(Object.entries(filters).filter(([,value])=>value));
const defaults:Query = {view:'all',sort:'newest'};
const valid = (p:Photo)=>p.mappable && !!p.crs && p.sample === null;
const acquisition = (p:Photo) => p.acquired || (p.sample != null ? p.date : '');
const date = (p:Photo) => acquisition(p) ? faDate(acquisition(p)) : 'تاریخ نامعلوم';

export function Studio({archive,reviewHidden,summary,filters,project,revision,demo,close,open,sources,offline}:Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [tab,setTab] = useState<Tab>('gallery');
  const [data,setData] = useState<Data>();
  const [trigger,reload] = useState(0);
  const [error,setError] = useState('');
  const [search,setSearch] = useState(filters.q);
  const [query,setQuery] = useState<Query>(()=>clean({...defaults,...filters,project:project?.key||''}));
  const [dialog,setDialog] = useState<'filters'|'save'|'delete'|'compare'|'globe'|'map'|''>('');
  const [name,setName] = useState('');
  const [saved,setSaved] = useState<Saved>();
  const [side,setSide] = useState(false);
  const [pair,setPair] = useState<Photo[]>([]);
  const [globe,setGlobe] = useState<Photo>();
  const [busy,setBusy] = useState(false);
  const [dirty,setDirty] = useState(false);
  const edit = (q:Query) => setQuery(current=>clean({...current,...q}));
  const closeDialog = ()=>setDialog('');
  const review = !!query.review || !['all','favorites'].includes(query.view);
  const canLeave = ()=> !dirty || confirm('تغییرات ذخیره‌نشدهٔ میز کار کنار گذاشته شود؟');
  function switchTab(next:Tab) {
    if (next!==tab && !canLeave()) return;
    if (next!==tab) setDirty(false);
    setTab(next);
    setSide(false);
    if (next==='time' && !['timeline','newest'].includes(query.sort)) edit({sort:'timeline'});
  }
  function apply(q:Query,collection?:Saved) {
    setSaved(collection);
    setSearch(q.q||'');
    setQuery(clean({...defaults,...q}));
    setSide(false);
  }
  function saveDialog() {
    setName(saved?.name||'');
    setDialog('save');
  }
  useEffect(()=>{
    const modal = ref.current!;
    modal.showModal();
    return ()=>modal.close();
  },[]);
  useEffect(()=>{
    if ((query.q||'')===search.trim()) return;
    const timer = window.setTimeout(()=>edit({q:search.trim()}),300);
    return ()=>clearTimeout(timer);
  },[search,query.q]);
  useEffect(()=>{
    if (demo) return;
    const controller = new AbortController();
    let timer = 0;
    const load = async()=>{
      try {
        const value = await api<Data>('studio',undefined,controller.signal);
        if (!controller.signal.aborted) {
          setData(value);
          if (value.hashing.running || tab==='health') timer = window.setTimeout(load,value.hashing.running?1500:10000);
        }
      } catch (e) {if (!controller.signal.aborted) setError((e as Error).message);}
    };
    void load();
    return ()=>{controller.abort();clearTimeout(timer);};
  }, [demo,revision,trigger,tab]);
  useEffect(()=>{
    // Reconcile selections outside the visible page after a hide, disconnect or rescan.
    const c = new AbortController();
    for (const p of pair) {
      api<Photo>('item?id='+p.id,undefined,c.signal)
        .then(next=>sync(valid(next) ? next : undefined))
        .catch(e=>{if ([400,404].includes(e.status)) sync();});
      function sync(next?:Photo) {
        if (c.signal.aborted) return;
        setPair(items=>items.flatMap(item=>item!==p ? [item] : next ? [next] : []));
        if (!next) setDialog(d=>d==='compare'?'':d);
      }
    }
    return ()=>c.abort();
  },[revision]);
  const act:Act = async (args,done)=>{
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await api('studio',args);
      done?.();
      reload(i=>i+1);
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  };
  const active = tab==='gallery'||tab==='time';
  const board = data?.board ?? [];
  const counts = data?.counts;
  const current = {...query,q:search.trim()};
  const advanced = Object.keys(clean(query)).filter(k=>!['q','view','sort','review'].includes(k));
  const reset = ()=>apply(defaults);
  const closeStudio = ()=>{if (canLeave()) close();};
  const errorBanner = error && <button role="alert" className="st-error" onClick={()=>setError('')}>{error}<X size={15}/></button>;
  return <dialog ref={ref} className="studio" aria-label="گالری و میز کار"
    onCancel={e=>{if (e.target!==e.currentTarget) return; e.preventDefault(); if (side) setSide(false); else closeStudio();}}>
    <div className="st-top">
      <img src={brand} alt="" width="34" height="34"/>
      <h2>بانک تصویر</h2>
      <nav aria-label="فضای کار">
        {tabs.map(([key,label,Icon])=>(!demo||key==='gallery'||key==='time') &&
          <button key={key} title={label} aria-label={label} aria-pressed={key===tab} onClick={()=>switchTab(key)}>
            <Icon size={18}/><span>{label}</span>{key==='board' && board.length>0 && <small>{num(board.length)}</small>}
          </button>)}
      </nav>
      <div className="spacer"/>
      {demo ? <strong>نمونه</strong> : <button className="secondary" title="نقشه‌نگاری" onClick={()=>setDialog('map')}>
        <Layers3 size={17}/><span>نقشه‌نگاری</span></button>}
      <button className="plain" aria-label="بستن گالری" onClick={closeStudio}><X size={21}/></button>
    </div>
    {!['save','delete'].includes(dialog) && errorBanner}
    {active && <div className={'st-shell'+(side?' st-side-open':'')}>
      {side && <button className="st-shade" aria-label="بستن فهرست" onClick={()=>setSide(false)}/>}
      <div className="st-menu">
        <h3><ListChecks size={17}/>کتابخانه و بازبینی</h3>
        {kinds.map(view=>{
          if (demo && !['all','favorites','missing'].includes(view)) return null;
          const Icon = {all:Images,duplicates:Copy,cloudy:Cloud,estimated:Cloud,unknown:Info,missing:MapPinOff,failed:FileWarning,favorites:Pin}[view];
          const key = view==='all'?'total':view;
          const n = demo ? summary?.[key as 'total'|'missing'|'favorites'] : counts?.[key];
          return <button key={view} className="st-queue" data-view={view} aria-pressed={view===query.view}
            onClick={()=>{edit({view});setSide(false);setSaved(undefined);}}><Icon size={16}/>{reviewViews[view]}
            <small>{n==null?'—':num(n)}</small></button>;
        })}
        {!demo && <>
          <button className="st-queue" data-view="hidden" onClick={reviewHidden} title="بازگردانی در کتابخانهٔ اصلی">
            <EyeOff size={16}/>{views.hidden}<small>{num(summary?.hidden ?? 0)}</small></button>
          <label className="st-review">وضعیت بازبینی
            <select value={query.review||''} onChange={e=>edit({review:e.target.value})}>
              <option value="">همهٔ وضعیت‌ها</option><option value="pending">در انتظار بازبینی</option><option value="done">بازبینی شده</option>
            </select>
          </label>
          <h3>مجموعه‌های هوشمند<button className="plain" title="ذخیرهٔ جست‌وجو" onClick={saveDialog}><Plus size={17}/></button></h3>
          {!data?.collections.length && <p>با ذخیرهٔ فیلترها مجموعه‌ای بسازید که همراه آرشیو به‌روز می‌شود.</p>}
          {data?.collections.map(c=><button className="st-collection" aria-pressed={saved?.id===c.id} key={c.id}
            title={c.name} onClick={()=>apply(c.filters,c)}><FolderOpen size={17}/><span>{c.name}</span></button>)}
          {saved && <div className="st-row">
            <button className="secondary" onClick={saveDialog}><Pencil size={14}/>ویرایش</button>
            <button className="plain" title="حذف مجموعه" onClick={()=>setDialog('delete')}><Trash2 size={16}/></button>
          </div>}
        </>}
      </div>
      <div className="st-content">
        <div className="st-tools">
          <button className="plain st-burger" title="کتابخانه و بازبینی" onClick={()=>setSide(true)}><Menu size={19}/></button>
          <div className="search">
            <Search size={18}/><input aria-label="جست‌وجوی آرشیو" maxLength={256} value={search}
              placeholder="نام تصویر، کشور یا منطقه…" onChange={e=>setSearch(e.target.value)}/>
            {search && <button className="plain" title="پاک کردن" onClick={()=>setSearch('')}><X size={15}/></button>}
          </div>
          <button title="فیلترهای آرشیو" className={'secondary'+(advanced.length?' selected':'')} onClick={()=>setDialog('filters')}>
            <SlidersHorizontal size={16}/><span>فیلترها</span>{advanced.length>0 && num(advanced.length)}
          </button>
          {!demo && <button className="secondary" title="ذخیرهٔ مجموعه" onClick={saveDialog}><BookmarkPlus size={16}/><span>ذخیره</span></button>}
          <select value={query.sort} aria-label="ترتیب تصاویر" onChange={e=>edit({sort:e.target.value})}>
            {!['newest','timeline','name','size'].includes(query.sort) && <option value={query.sort}>ترتیب ذخیره‌شده</option>}
            <option value="newest">جدیدترین ثبت</option><option value="timeline">قدیمی‌ترین ثبت</option>
            {tab!=='time' && <><option value="name">نام فایل</option><option value="size">بیشترین حجم</option></>}
          </select>
        </div>
        {!demo && query.view==='duplicates' && <HashBar data={data} act={act} busy={busy}/>}
        <Shelf archive={archive} key={JSON.stringify(query)} query={new URLSearchParams({...query,demo:demo?'1':'0'}).toString()}
          revision={revision+'-'+trigger+'-'+counts?.duplicates} timeline={tab==='time'} demo={demo} board={board}
          caption={saved?.name || reviewViews[query.view as keyof typeof reviewViews]} reset={reset}
          filtered={review || query.view!=='all' || advanced.length>0 || !!query.q}
          offline={offline} open={open} act={act} busy={busy}
          globe={p=>{setGlobe(p);setDialog('globe');}} pair={pair} setPair={setPair} compare={()=>setDialog('compare')}/>
      </div>
    </div>}
    {tab==='health' && data && <Health data={data} sources={sources} act={act} busy={busy}
      queue={view=>{apply({view});switchTab('gallery');}}/>}
    {tab==='board' && <Board board={board} act={act} busy={busy} dirty={dirty} setDirty={setDirty}
      gallery={()=>switchTab('gallery')} map={()=>setDialog('map')}/>}
    {dialog==='filters' && <FiltersDialog query={query} summary={summary} demo={demo}
      close={closeDialog} done={value=>{setQuery(clean(value));closeDialog();}}/>}
    {dialog==='save' && <Dialog title="مجموعهٔ هوشمند" close={closeDialog}>
      <p>فیلترهای فعلی ذخیره می‌شوند. فایل‌های اصلی در محل خود می‌مانند.</p>
      {errorBanner}
      <form onSubmit={e=>{e.preventDefault();void act({action:'save',id:saved?.id,name,filters:clean(current)},()=>{
        if (saved) setSaved({...saved,name,filters:clean(current)});
        closeDialog();
      });}}>
        <label>نام مجموعه<input required maxLength={100} value={name} onChange={e=>setName(e.target.value)}/></label>
        <button className="primary full" disabled={!name.trim()||busy}>{saved?'به‌روزرسانی نام و فیلترها':'ساخت مجموعه'}</button>
        {saved && <button type="button" className="secondary full" disabled={!name.trim()||busy} onClick={()=>act({
          action:'save',name,filters:clean(current)},()=>{setSaved(undefined);closeDialog();})}>ذخیره به‌صورت مجموعهٔ جدید</button>}
      </form>
    </Dialog>}
    {dialog==='delete' && saved && <Dialog title="حذف مجموعه" close={closeDialog}>
      <p>فقط مجموعهٔ «{saved.name}» حذف می‌شود و تصاویر باقی می‌مانند.</p>{errorBanner}
      <button className="primary full" disabled={busy} onClick={()=>act({action:'delete',id:saved.id},
        ()=>{reset();closeDialog();})}>تأیید حذف مجموعه</button>
    </Dialog>}
    {dialog==='compare' && <CompareDialog pair={pair} close={closeDialog}/>}
    {dialog==='globe' && globe && <GlobeDialog initial={globe} photos={[globe]} close={closeDialog} open={p=>{closeDialog();open(p);}}/>}
    {dialog==='map' && <Cartography photos={board.filter(p=>p.available && valid(p))} close={closeDialog}/>}
  </dialog>;
}

function FiltersDialog({query,summary,demo,close,done}:{query:Query;summary?:Summary;demo:boolean;close:()=>void;done:(q:Query)=>void}) {
  const [q,set] = useState(query);
  const field = (name:string)=>({value:q[name]||'',onChange:(e:React.ChangeEvent<HTMLInputElement|HTMLSelectElement>)=>set({...q,[name]:e.target.value})});
  const countries = groupCountries(summary);
  return <Dialog title="فیلترهای آرشیو" wide close={close}>
    <form onSubmit={e=>{e.preventDefault();done(q);}}>
      <div className="st-form">
        <label>کشور<select value={q.country||''} onChange={e=>set({...q,country:e.target.value,region:''})}>
          <option value="">همهٔ کشورها</option>{countries.map(c=><option key={c.name}>{c.name}</option>)}
        </select></label>
        <label>استان یا منطقه<select {...field('region')}>
          <option value="">همهٔ مناطق</option>
          {countries.find(c=>c.name===q.country)?.regions.map(r=><option key={r.region}>{r.region}</option>)}
        </select></label>
        {!demo && <>
          <label>محدودهٔ جغرافیایی<select value={q.project||''} onChange={e=>set({...q,project:e.target.value,bbox:''})}>
            <option value="">{q.bbox?'کادر نقشه':'تمام نقشه'}</option>
            {q.project && !summary?.districts.some(d=>d.key===q.project) && <option value={q.project}>محدودهٔ انتخابی</option>}
            {summary?.districts.map(d=><option key={d.key} value={d.key}>{d.path}</option>)}
          </select></label>
          <label>پوشهٔ منبع<select {...field('root_id')} dir="ltr">
            <option value="">همهٔ پوشه‌ها</option>
            {summary?.roots.filter(r=>r.enabled).map(r=><option key={r.id} value={r.id}>{r.path}</option>)}
          </select></label>
          <label>از تاریخ ثبت (میلادی)<input type="date" max={q.acquired_to} {...field('acquired_from')}/></label>
          <label>تا تاریخ ثبت (میلادی)<input type="date" min={q.acquired_from} {...field('acquired_to')}/></label>
          <label>سنجنده<input placeholder="نام کامل سنجنده" dir="auto" maxLength={120} {...field('sensor')}/></label>
          <label>باندها<select {...field('bands')}><option value="">همه</option><option value="single">تک‌باند</option><option value="multi">چندباند</option></select></label>
          <label>حداکثر ابر (درصد)<input type="number" min="0" max="100" step="any" {...field('max_cloud')}/></label>
          <label>حداکثر اندازهٔ پیکسل (متر)<input type="number" min="0" max="10000000" step="any" {...field('max_resolution')}/></label>
        </>}
        {(q.from||q.to) && <>
          <label>تاریخ فایل از<input type="date" {...field('from')}/></label>
          <label>تاریخ فایل تا<input type="date" {...field('to')}/></label>
        </>}
      </div>
      <p>تصاویر فاقد تاریخ ثبت در پایان خط زمان قرار دارند. تاریخ تغییر فایل جایگزین تاریخ ثبت نمی‌شود.</p>
      <div className="st-row">
        <button className="primary">اعمال فیلترها</button>
        <button type="button" className="secondary" onClick={()=>done({view:q.view,sort:q.sort,q:q.q})}>پاک کردن فیلترها</button>
      </div>
    </form>
  </Dialog>;
}

// Chrome's maximum scroll height is smaller than a million cards. Keep a
// bounded scrolling window with an absolute catalog slider for random access.
const PAGE = 24;
const WINDOW = PAGE * 100;
type ShelfProps = {
  archive:ArchiveAction;
  query:string; revision:string; timeline:boolean; demo:boolean; board:PinItem[]; caption:string;
  reset:()=>void; filtered:boolean; offline:Props['offline']; open:Props['open']; act:Act; busy:boolean;
  globe:(p:Photo)=>void; pair:Photo[]; setPair:(pair:Photo[])=>void; compare:()=>void;
};
function Shelf({archive,query,revision,timeline,demo,board,caption,reset,filtered,offline,open,act,busy,globe,pair,setPair,compare}:ShelfProps) {
  const viewport = useRef<HTMLDivElement>(null);
  const [box,setBox] = useState({width:800,height:580});
  const [scroll,setScroll] = useState(0);
  const [index,select] = useState(0);
  const [count,setCount] = useState<number>();
  const [cache,setCache] = useState<Map<number,Photo[]>>(new Map());
  const [preview,setPreview] = useState(false);
  const [error,setError] = useState('');
  const [retry,reload] = useState(0);
  const [typed,setTyped] = useState('');
  const columns = Math.max(1,Math.floor((box.width+12)/((box.width<530?166:211))));
  const step = timeline ? 132 : Math.min(278, Math.round((box.width+12)/columns*0.68)+63);
  const base = Math.floor(index/WINDOW)*WINDOW;
  const total = Math.min(WINDOW,Math.max(0,(count??1)-base));
  const rows = Math.ceil(total/columns);
  const first = Math.max(0,Math.floor(scroll/step)-1)*columns;
  const last = Math.min(total,Math.ceil((scroll+box.height)/step+1)*columns);
  const pages = new Set<number>([Math.floor(index/PAGE)]);
  for (let i=Math.floor((first+base)/PAGE); i<=Math.floor((last+base-1)/PAGE);i++) pages.add(i);
  const needed = [...pages].join(',');
  const get = (at:number)=>cache.get(Math.floor(at/PAGE))?.[at%PAGE];
  const active = get(index);
  const goto = (at:number)=>select(Math.max(0,Math.min(at,(count||1)-1)));
  useEffect(()=>{
    const el = viewport.current!;
    const observer = new ResizeObserver(()=>{
      if (el.clientWidth) setBox({width:el.clientWidth,height:el.clientHeight});
    });
    observer.observe(el);
    return ()=>observer.disconnect();
  },[]);
  useEffect(()=>{
    const el = viewport.current!;
    const target = Math.floor((index-base)/columns)*step;
    if (target < el.scrollTop || target+step > el.scrollTop+box.height)
      el.scrollTop = Math.max(0,target - Math.floor((box.height-step)/2));
  },[index,columns,step,box.height,base,rows]);
  useEffect(()=>{
    setCache(new Map());
    setError('');
  },[revision,retry]);
  const lastRevision = useRef('');
  useEffect(()=>{
    const controller = new AbortController();
    const stamp = revision+'-'+retry;
    const fresh = lastRevision.current!==stamp;
    lastRevision.current=stamp;
    const keys = needed.split(',').map(Number);
    // Fetch only visible and selected pages. Do not issue requests for each
    // intermediate scroll position while the user drags the timeline.
    const timer = setTimeout(()=>{
      for (const page of keys) {
        if (!fresh && cache.has(page)) continue;
        api<Results>('images?'+query+'&page='+(page+1),undefined,controller.signal).then(result=>{
          if (controller.signal.aborted) return;
          setCount(result.count);
          select(i=>Math.min(i,Math.max(0,result.count-1)));
          setCache(previous=>{
            const next = new Map(previous);
            next.set(result.page-1,result.items);
            for (const old of next.keys()) {
              if (next.size<=Math.max(7,keys.length)) break;
              if (!keys.includes(old)) next.delete(old);
            }
            return next;
          });
        }).catch(e=>{if (!controller.signal.aborted) setError(e.message);});
      }
    },count==null?0:70);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[needed,query,revision,retry]);
  const pinned = board.some(p=>p.id===active?.id);
  const paired = pair.some(p=>p.id===active?.id);
  const togglePair = (p:Photo)=>setPair(paired?pair.filter(i=>i.id!==p.id):[...pair.slice(-1),p]);
  function jump() {
    const value = Number(normalizeNumbers(typed));
    if (Number.isSafeInteger(value) && value>0) goto(value-1);
    setTyped('');
  }
  return <div className={'st-shelf'+(timeline?' st-time':'')+(preview?' st-inspecting':'')}>
    <div className="st-catalog">
      <div className="st-heading">
        <h3 title={caption}>{caption}</h3><small role="status">{count==null?'…':num(count)+' تصویر'}</small>
        {filtered && <button className="plain" title="پاک کردن جست‌وجو و فیلترها" onClick={reset}><X size={15}/></button>}
        <div className="spacer"/>
        {pair.length>0 && <button className="secondary" disabled={pair.length!==2} onClick={compare}>
          قبل و بعد · {num(pair.length)}</button>}
        {count!==0 && active && <button className="plain st-info" title="مشخصات تصویر" onClick={()=>setPreview(true)}><Info size={19}/></button>}
      </div>
      {timeline && count!==0 && <div className="st-cinema">
        {active && <><button onContextMenu={e=>archiveMenu(e,active,archive)} onClick={()=>open(active)} title="باز کردن تصویر">
          <Preview large photo={active} offline={offline(active)}/></button>
          <span>{date(active)} · <bdi>{active.name}</bdi></span></>}
      </div>}
      {error && <button className="st-error" onClick={()=>reload(i=>i+1)}>{error} · تلاش دوباره</button>}
      {!error && count===0 && <div className="st-empty"><Images size={34}/>
        <h3>تصویری پیدا نشد</h3>{filtered && <button className="secondary" onClick={reset}>نمایش همه</button>}</div>}
      <div className="st-viewport" ref={viewport} onScroll={e=>setScroll(e.currentTarget.scrollTop)} tabIndex={0}
        aria-label="گالری تصاویر" onKeyDown={e=>{
          const delta = {ArrowLeft:1,ArrowRight:-1,ArrowUp:-columns,ArrowDown:columns}[e.key];
          if (delta) {e.preventDefault();goto(index+delta);}
        }}>
        <div style={{height:rows*step,position:'relative'}}>
          <div className="st-grid" style={{top:Math.floor(first/columns)*step,gridTemplateColumns:'repeat('+columns+',minmax(0,1fr))',
            gridAutoRows:step-12}}>
            {Array.from({length:Math.max(0,last-first)},(_,offset)=>{
              const at = first+offset+base;
              const p = get(at);
              if (!p) return <div className="st-skeleton" key={at}/>;
              return <button key={at} className="st-card" data-index={at} aria-pressed={at===index} title={p.name}
                onContextMenu={e=>archiveMenu(e,p,archive)}
                onClick={()=>{goto(at);if (window.innerWidth<=760 && !timeline) setPreview(true);}} onDoubleClick={()=>open(p)}>
                <span className="st-thumb">
                  <Preview photo={p} offline={offline(p)}/>
                  {p.reviewed ? <em><Check size={14}/> بازبینی شد</em> :
                    p.cloud_pct!=null && <em title={cloudLabel(p)}><Cloud size={13}/>{p.cloud_source==='RGB'?'≈ ':''}{num(Math.round(p.cloud_pct))}٪</em>}
                  {board.some(b=>b.id===p.id) && <Pin className="st-pin" size={20}/>}
                </span>
                <span className="st-card-meta">
                  {!timeline && <b dir="auto">{p.name}</b>}
                  <small>{date(p)}{!timeline && !!p.sensor && <bdi>{p.sensor}</bdi>}</small>
                </span>
              </button>;
            })}
          </div>
        </div>
      </div>
      {!!count && <div className="st-rail">
        {count>WINDOW && <button className="plain" title="بخش قبلی گالری" disabled={!base} onClick={()=>goto(base-1)}><ChevronsRight size={18}/></button>}
        <button className="plain" title="تصویر قبلی" disabled={!index} onClick={()=>goto(index-1)}><ChevronRight size={20}/></button>
        <input type="range" aria-label="جایگاه در گالری" value={index} min={0} max={count-1} onChange={e=>goto(+e.target.value)}/>
        <button className="plain" title="تصویر بعدی" disabled={index===count-1} onClick={()=>goto(index+1)}><ChevronLeft size={20}/></button>
        {count>WINDOW && <button className="plain" title="بخش بعدی گالری" disabled={base+WINDOW>=count} onClick={()=>goto(base+WINDOW)}><ChevronsLeft size={18}/></button>}
        <input className="st-jump" aria-label="پرش به شمارهٔ تصویر" inputMode="numeric" placeholder={num(index+1)}
          value={typed} onChange={e=>setTyped(e.target.value)} onBlur={jump} onKeyDown={e=>{if (e.key==='Enter') jump();}}/>
        <small>از {num(count)}</small>
      </div>}
    </div>
    <div className="st-inspector">
      <div className="st-heading"><h3>مشخصات تصویر</h3><div className="spacer"/>
        {active && valid(active) && <button className="plain" title="نمایش روی کره" onClick={()=>globe(active)}><Orbit size={19}/></button>}
        <button className="plain st-info" title="بستن مشخصات" onClick={()=>setPreview(false)}><X size={19}/></button>
      </div>
      {active ? <>
        {!timeline && <button className="st-still" title="نمایش جزئیات" onContextMenu={e=>archiveMenu(e,active,archive)} onClick={()=>open(active)}>
          <Preview photo={active} offline={offline(active)}/>
        </button>}
        <h3 dir="auto" title={active.path}>{active.name}</h3>
        <p>{active.mappable && [active.country,active.region].filter(Boolean).join(' · ') || 'منطقه نامشخص'}</p>
        <dl>
          <dt>تاریخ ثبت</dt><dd>{date(active)}{acquisition(active) && <small dir="ltr">{acquisition(active)}</small>}</dd>
          <dt>سنجنده</dt><dd><bdi>{active.sensor||'نامشخص'}</bdi></dd>
          <dt>اندازهٔ پیکسل</dt><dd>{active.resolution==null?'نامشخص':num(active.resolution)+' متر'}</dd>
          <dt>ابعاد</dt><dd dir="ltr">{active.width ? num(active.width)+' × '+num(active.height) : '—'}</dd>
          <dt>باند و نوع</dt><dd><bdi>{active.bands?num(active.bands)+' · '+active.dtype:'—'}</bdi></dd>
          <dt>مختصات</dt><dd><bdi>{active.mappable ? active.crs : 'بدون موقعیت معتبر'}</bdi></dd>
          <dt>حجم</dt><dd>{size(active.size)}</dd>
          <dt>پوشش ابر</dt><dd>{cloudLabel(active)}</dd>
          {!!active.copies && <><dt>نسخهٔ یکسان</dt><dd>{num(active.copies)} با این فایل</dd></>}
        </dl>
        {active.error && <p className="st-warning">{active.error}</p>}
        {!!active.copies && <p dir="ltr" style={{overflowWrap:'anywhere'}}>{active.path}</p>}
        <button className="primary full" onClick={()=>open(active)}><Frame size={17}/>باز کردن تصویر</button>
        {!demo && <>
          <div className="archive-actions">
            <button className="secondary" onClick={()=>archive({photo:active,action:'report'})}><FileText size={16}/>گزارش بررسی تصویر</button>
            <button className="secondary" onClick={()=>archive({photo:active,action:'hide'})}><EyeOff size={16}/>پنهان کردن</button>
          </div>
          {!pinned && <button className="secondary full" disabled={busy} onClick={()=>act({action:'pin',id:active.id})}>
            <Pin size={16}/>افزودن به میز کار</button>}
          {pinned && <p className="st-ok"><Check size={15}/> روی میز کار</p>}
          {valid(active) && <button className={'secondary full'+(paired?' selected':'')} aria-pressed={paired}
            onClick={()=>togglePair(active)}>{paired?'خروج از مقایسه':'انتخاب برای مقایسه'}</button>}
          <button className={'secondary full'+(active.reviewed?' selected':'')} disabled={busy}
            onClick={()=>act({action:'review',id:active.id,reviewed:!active.reviewed})}>
            <ListChecks size={16}/>{active.reviewed?'بازگردانی به صف':'ثبت بازبینی'}
          </button>
        </>}
      </>:<p>{count===0?'تصویری انتخاب نشده است.':'در حال دریافت مشخصات…'}</p>}
    </div>
  </div>;
}

function HashBar({data,act,busy}:{data?:Data;act:Act;busy:boolean}) {
  const job = data?.hashing;
  return <div className="st-hash">
    <div><b>بررسی فایل‌های یکسان</b>
      <p>خواندن محتوای فایل‌ها ممکن است زمان ببرد. هیچ فایلی حذف نمی‌شود.</p>
      {job && <small aria-live="polite">{num(job.checked)} بررسی شده · {num(job.errors)} خطا</small>}
    </div>
    <button className="secondary" disabled={busy||!job} onClick={()=>act({action:job?.running?'stop':'hash'})}>
      {job?.running?'توقف':'بررسی تکراری‌ها'}
    </button>
  </div>;
}

function Health({data,queue,sources,act,busy}:{data:Data;queue:(view:string)=>void;sources:()=>void;act:Act;busy:boolean}) {
  const c = data.counts;
  return <div className="st-page"><div className="st-report">
    <div className="st-heading"><h2>سلامت آرشیو</h2><div className="spacer"/>
      <button className="secondary" onClick={sources}><FolderOpen size={17}/>مدیریت پوشه‌ها</button></div>
    <div className="st-metrics">
      <div><Images/>تصاویر فعال<b>{num(c.total)}</b></div>
      <div><HardDrive/>حجم فایل‌ها<b>{c.size==null?'—':size(c.size)}</b></div>
      <div><Plus/>جدید در ۷ روز<b>{num(c.new)}</b></div>
      <div><ListChecks/>بازبینی شده<b>{num(c.reviewed)}</b></div>
    </div>
    <h3>منابع آرشیو</h3>
    {!data.sources.length && <p>پوشه‌ای به آرشیو متصل نشده است.</p>}
    {data.sources.map(s=><div className="st-source" key={s.id}>
      <div><bdi dir="ltr">{s.path}</bdi><p>{num(s.count)} تصویر · {size(s.size)}</p></div>
      {s.capacity && s.free!=null ? <label><small>{size(s.free)} آزاد از {size(s.capacity)}</small>
        <progress max={s.capacity} value={s.capacity-s.free}/></label>:<small>فضای ذخیره‌سازی نامشخص</small>}
      <strong className={s.offline?'st-warning':''}>{!s.enabled?'قطع شده':s.checking?'در حال بررسی':s.offline?'دسترسی موقتاً قطع است':'متصل'}</strong>
    </div>)}
    <h3>صف‌های بازبینی</h3>
    <div className="st-queues">{kinds.slice(1,-1).map(view=><button className="secondary" key={view}
      onClick={()=>queue(view)}>{reviewViews[view]} <b>{num(c[view])}</b></button>)}</div>
    <p>هر تصویر می‌تواند در چند صف باشد. ثبت بازبینی فقط وضعیت آن نسخهٔ فایل را تغییر می‌دهد.</p>
    <HashBar data={data} act={act} busy={busy}/>
  </div></div>;
}

function Board({board,act,busy,dirty,setDirty,gallery,map}:{
  board:PinItem[];act:Act;busy:boolean;dirty:boolean;setDirty:(v:boolean)=>void;gallery:()=>void;map:()=>void;
}) {
  const [draft,setDraft] = useState<PinItem>();
  const [label,setLabel] = useState('');
  const [saved,setSaved] = useState(false);
  const entry = board.find(p=>p.id===draft?.id) || board[0];
  const item = draft || entry;
  const available = item?.id===entry?.id && entry?.available;
  function select(p:PinItem) {
    if (dirty && !confirm('تغییرات ذخیره‌نشده کنار گذاشته شود؟')) return;
    setDraft(p);
    setDirty(false);
    setSaved(false);
    setLabel('');
  }
  function update(change:Partial<PinItem>) {
    setDraft({...item,...change});
    setDirty(true);
    setSaved(false);
  }
  if (!item) return <div className="st-empty"><PanelsTopLeft size={42}/><h2>میز کار خالی است</h2>
    <p>از مشخصات هر تصویر آن را به میز کار اضافه کنید تا یادداشت و گزارش بسازید.</p>
    <button className="primary" onClick={gallery}>انتخاب تصویر از گالری</button></div>;
  return <div className="st-board">
    <div className="st-pins"><div className="st-heading"><h3>میز کار · {num(board.length)}</h3>
      <div className="spacer"/><button className="plain" title="انتخاب تصویر" onClick={gallery}><Plus size={18}/></button></div>
      {board.map(p=><button key={p.id} className="st-pinned" disabled={busy} aria-pressed={p.id===item.id} onClick={()=>select(p)}>
        {p.available ? <Preview photo={p} offline={false}/> : <ImageOff size={22}/>}
        <span><bdi>{p.name}</bdi><small>{p.available?date(p):'در دسترس نیست'}</small></span>
      </button>)}
    </div>
    <div className="st-canvas">
      <div className="st-heading"><h3 dir="auto">{item.name}</h3>
        <div className="spacer"/><Landscape board={board}/><button className="secondary" onClick={map}><Layers3 size={16}/>لایه‌ها</button></div>
      <div className="st-stage">
        {available && item.width ? <div className="st-photo">
          <img src={'/api/preview?large=1&id='+item.id+'&v='+photoVersion(item)} alt={item.name}
            onClick={e=>{
              if (!label.trim() || item.marks.length>=32 || busy) return;
              const box = e.currentTarget.getBoundingClientRect();
              const unit = (value:number)=>Math.max(0,Math.min(1,value));
              update({marks:[...item.marks,{text:label.trim(),x:unit((e.clientX-box.left)/box.width),y:unit((e.clientY-box.top)/box.height)}]});
              setLabel('');
            }} style={{cursor:label.trim()?'crosshair':'default'}}/>
          {item.marks.map((m,i)=><span key={i} title={m.text} style={{left:m.x*100+'%',top:m.y*100+'%'}}>{num(i+1)}</span>)}
        </div>:<p>پیش‌نمایش تصویر در دسترس نیست.</p>}
      </div>
    </div>
    <div className="st-editor">
      <h3>یادداشت و نشانه‌ها</h3>
      <fieldset disabled={busy}>
        <label>یادداشت تصویر<textarea rows={5} maxLength={2000} value={item.note||''}
          onChange={e=>update({note:e.target.value})}/></label>
        <label>عنوان نشانه<input maxLength={120} value={label} disabled={!available||item.marks.length>=32}
          onChange={e=>setLabel(e.target.value)}/></label>
        <p>عنوان را وارد کنید و روی تصویر بزنید. نشانه‌ها فقط روی پیش‌نمایش و در گزارش دیده می‌شوند.</p>
        {item.marks.map((m,i)=><div className="st-mark" key={i}>
          <b>{num(i+1)}</b><span>{m.text}</span><button className="plain" title="حذف نشانه"
            onClick={()=>update({marks:item.marks.filter((_,j)=>i!==j)})}><X size={15}/></button>
        </div>)}
        <button className="primary full" disabled={!dirty}
          onClick={()=>act({action:'note',id:item.id,note:item.note||'',marks:item.marks},()=>{setDirty(false);setSaved(true);})}>
          {saved?'ذخیره شد':'ذخیرهٔ یادداشت و نشانه‌ها'}</button>
        <button className="secondary full" onClick={()=>{
          if (confirm('تصویر و یادداشت آن از میز کار کنار گذاشته شود؟ فایل اصلی باقی می‌ماند.'))
            void act({action:'unpin',id:item.id},()=>{setDraft(undefined);setLabel('');setDirty(false);setSaved(false);});
        }}>کنار گذاشتن از میز کار</button>
      </fieldset>
      {dirty ? <p>برای دریافت گزارش، ابتدا تغییرات را ذخیره کنید.</p>
        : <a className="secondary full" href="/api/report" download><Download size={17}/>دریافت گزارش تصویری</a>}
      <p>گزارش آفلاین HTML شامل تصاویر و یادداشت‌های ذخیره‌شدهٔ میز کار است.</p>
    </div>
  </div>;
}
