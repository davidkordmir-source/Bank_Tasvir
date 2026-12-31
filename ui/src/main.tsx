import brand from '../../bank/data/brand.svg?url';
import {useEffect, useMemo, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {
  ArrowDownToLine, ArrowDownWideNarrow, ChevronDown, ChevronLeft, ChevronRight, CircleHelp,
  Cloud, CloudSun, Eye, EyeOff, ImageOff, PenLine, Scan as Draw, Settings2, Database, FolderPlus, Globe2, HardDrive, Images, LayoutGrid, List, MapPin, MapPinOff,
  Menu, PanelRightClose, RefreshCw, Search, SlidersHorizontal, Star, X, LocateFixed, CalendarDays, ShieldCheck,
} from 'lucide-react';
import {AnalysisBar, CardAnalysis, CompareDialog, GapDialog, Project} from './Analysis';
import {ChangeDialog, Place, PlanDialog, TimeDialog} from './Observations';
import {DistrictTree, Saved, NamedRegionDialog, QualityDialog} from './Districts';
import {AtlasMap} from './Map';
import {SplitHandle} from './SplitHandle';
import {DetailDialog, Favorite, FilterDialog, Help, ImportDialog, Preview} from './Dialogs';
import {api, Bounds, cloudLabel, Counts, Country, faDate, Filters, groupCountries, initial, normalizeNumbers, num, Photo, photoVersion, Results, Scan, size, sorts, Summary, views} from './model';
import '@fontsource-variable/vazirmatn';
import './style.css';
import {Studio} from './Studio';
import {ArchiveDialog, archiveMenu, ArchiveRequest} from './Archive';
import {GlobeDialog} from './Globe';
import {Workbench} from './Workbench';
import {Coordinate, Coordinates} from './Coordinates';
import {parameterWheel} from './parameterWheel';
import {commands, shortcut, useAppearance, useFocusMode} from './dream';
import {Appearance, Commands, DreamIcon} from './Dream';
import './dream.css';

const flags = import.meta.glob('../../node_modules/flag-icons/flags/4x3/*.svg', {eager:true, import:'default', query:'?url'});

function CountryTree({countries, filters, choose}: {countries: Country[]; filters: Filters; choose: (patch: Partial<Filters>) => void}) {
  const [expanded, setExpanded] = useState('');
  return <div className="country-tree">
    {countries.map(country => {
      const current = country.name === filters.country;
      const isOpen = expanded === country.name;
      const flag = flags['../../node_modules/flag-icons/flags/4x3/' + country.iso + '.svg'] as string;
      return <div className="country" key={country.name}>
        <button className={current ? 'active' : ''} onClick={() => {
          setExpanded(isOpen && current ? '' : country.name);
          choose({country:country.name, region:'', view:'all'});
        }} aria-expanded={isOpen}>
          {flag ? <img className="flag" alt="" src={flag}/> : <Globe2 size={17}/>}
          <span>{country.name}</span><small>{num(country.count)}</small>
          {isOpen ? <ChevronDown size={14}/> : <ChevronLeft size={14}/>}
        </button>
        {isOpen && <div className="subregions">{country.regions.map(r =>
          <button key={r.region} className={current && filters.region === r.region ? 'active' : ''}
            onClick={() => choose({country: country.name, region:r.region, view:'all'})}>
            <span>{r.region || country.name}</span><small>{num(r.count)}</small>
          </button>)}</div>}
      </div>;
    })}
    {!countries.length && <p className="hint">کشورها پس از ثبت تصاویر دارای مختصات اینجا نمایش داده می‌شوند.</p>}
  </div>;
}

function hasArea(bounds: string) {
  const [w,s,e,n] = bounds.split(',').map(Number);
  return !!bounds && w !== e && n > s;
}

function App() {
  const [summary, setSummary] = useState<Summary>();
  const [result, setResult] = useState<Results>();
  const [scan, setScan] = useState<Scan>();
  const [demo, setDemo] = useState<boolean>();
  const [filters, setFilters] = useState(initial);
  const [search, setSearch] = useState('');
  const [drawRequest,setDrawRequest] = useState(0);
  const [localCounts,setLocalCounts] = useState<Counts>();
  const [project, setProject] = useState<Project>();
  const [pair, setPair] = useState<Photo[]>([]);
  const area = !!project || hasArea(filters.bbox);
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<keyof typeof sorts>('recent');
  const [revision, setRevision] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const [hiddenMap, setHiddenMap] = useState(false);
  const [highlighted,setHighlighted] = useState<number>();
  const [mobileMenu, setMobileMenu] = useState(false);
  const [collapsed,setCollapsed] = useState(false);
  const [list, setList] = useState(false);
  const [dialog, setDialog] = useState<'palette'|'appearance'|'keys'|'processing'|'projects'|'coordinates'|'workbench'|'studio'|'globe'|'region'|'quality'|'import'|'filter'|'help'|'gaps'|'compare'|'plan'|'change'|'time'|''>('');
  const [detail, setDetail] = useState<Photo | null>(null);
  const [focus, setFocus] = useState<Photo | null>(null);
  const [pin,setPin] = useState<Coordinate>();
  const [destination, setDestination] = useState<Bounds | null>(null);
  const [timePick,setTimePick]=useState(false);
  const [place,setPlace]=useState<Place>();
  const [archive,setArchive] = useState<ArchiveRequest>();
  const hiddenReview = filters.view === 'hidden';
  const [exportOpen, setExportOpen] = useState(false);
  const [notice, setNotice] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const gallery = useRef<HTMLDivElement>(null);
  const refresh = () => setRevision(value => value+1);
  const countries = useMemo(() => groupCountries(summary), [summary]);
  const query = new URLSearchParams({...filters, project:project?.key ?? '', demo:demo ? '1' : '0', revision:String(revision)}).toString();
  const running = scan?.phase === 'running';
  const offline = (photo: Photo) => !!summary?.roots.some(root => root.id === photo.root_id && scan?.offline.includes(root.path));
  const pairVersion = pair.map(photoVersion).join(',');

  function update(patch: Partial<Filters>) {
    if (patch.view && patch.view !== filters.view) setResult(undefined);
    if (patch.view === 'hidden') {
      setTimePick(false);
      setExpanded(false);
      setHighlighted(undefined);
      setExportOpen(false);
    }
    setFilters(current => ({...current, ...patch}));
    setPage(1);
    setFocus(null);
    if (patch.q !== undefined) setSearch(patch.q);
    if (patch.bbox !== undefined) {
      if (patch.bbox !== filters.bbox) setResult(undefined);
      setProject(undefined);
      if (hasArea(patch.bbox)) setSort('best');
      else if (sort === 'best') setSort('recent');
      if (patch.bbox) setExpanded(false);
    }
    if (patch.country !== undefined) {
      const areas = summary?.regions.filter(r => r.country === patch.country &&
        (!patch.region || r.region === patch.region)) ?? [];
      setDestination(areas.length ? [
        Math.min(...areas.map(r => r.w)), Math.min(...areas.map(r => r.s)),
        Math.max(...areas.map(r => r.e)), Math.max(...areas.map(r => r.n)),
      ] : null);
    }
  }
  function loadProject(p: Project) {
    update({bbox:'',view:'all'});
    setProject(p);
    setHiddenMap(false);
    setExpanded(false);
    setSort('best');
  }
  function openDistrict(p:Project) {
    if (demo) changeArchive(false);
    update(initial);
    setResult(undefined);
    loadProject(p);
    setMobileMenu(false);
    refresh();
  }
  function saved({first,count}:Saved) {
    openDistrict(first);
    setNotice(num(count) + ' دسته ذخیره شد. تصاویر با تقاطع هندسی در هر دسته دیده می‌شوند.');
  }
  function changeArchive(value: boolean) {
    localStorage.setItem('bank-archive', value ? 'demo' : 'local');
    setDemo(value);
    setPin(undefined);
    setTimePick(false);
    setPair([]);
    setSort('recent');
    update(initial);
    setMobileMenu(false);
    setResult(undefined);
    setExpanded(false);
    setHiddenMap(false);
    refresh();
  }
  function showError(e: Error) {
    if (e.name !== 'AbortError') setNotice(e.message);
  }

  const appearance=useAppearance(showError);
  const immersive=useFocusMode();
  const keys=appearance.keys;
  const [cinema,setCinema]=useState(false);
  const [origin,setOrigin]=useState<DOMRect>();
  const scene=expanded?'map':hiddenMap||hiddenReview?'archive':'shared';
  const compact=()=>matchMedia('(max-width:900px)').matches;
  const hint=(title:string,id:string)=>title+(keys[id]?'  •  '+keys[id]:'');
  const available=(id:string)=>!(hiddenReview && ['map','globe','back','focus'].includes(id)) &&
    !(id==='goto' && (timePick||document.querySelector('.atlas.drawing'))) &&
    !(id==='add' && !scan) &&
    (!['appearance','keys','motion','performance'].includes(id)||appearance.loaded);
  function run(id:string) {
    if (!available(id)) return;
    if (immersive.focused && !['focus','palette','motion','performance','appearance','keys','help'].includes(id))
      immersive.leave();
    if (id!=='panel') setMobileMenu(false);
    setExportOpen(false);
    setDialog('');
    switch (id) {
      case 'map': setHiddenMap(false); setExpanded(true); break;
      case 'archive': setExpanded(false); setHiddenMap(true); break;
      case 'back': setExpanded(false); setHiddenMap(false); break;
      case 'focus': immersive.toggle(); break;
      case 'panel':
        if (scene==='map') setExpanded(false);
        if (compact()) setMobileMenu(v=>!v);
        else setCollapsed(scene==='map'?false:!collapsed);
        break;
      case 'gallery':
        setExpanded(false); setHiddenMap(true); setList(false);
        setCinema(!(cinema && scene==='archive' && !list)); break;
      case 'search':
        if (scene==='map') setExpanded(false);
        requestAnimationFrame(()=>input.current?.focus()); break;
      case 'add': setDialog('import'); break;
      case 'goto': setDialog('coordinates'); break;
      case 'history': setDialog('processing'); break;
      case 'motion': case 'performance': {
        const name=id==='motion'?'reduced':'economy';
        const enabled=!appearance.value[name];
        void appearance.save({...appearance.value,[name]:enabled}).then(()=>
          setNotice((id==='motion'?'کاهش حرکت':'حالت کم‌مصرف')+(enabled?' فعال شد':' غیرفعال شد'))
        ).catch(showError);
        break;
      }
      case 'palette': case 'appearance': case 'keys': case 'projects': case 'workbench': case 'studio':
      case 'globe': case 'filter': case 'help': setDialog(id);
    }
  }

  useEffect(()=>{
    function key(e:KeyboardEvent) {
      if (e.isComposing || e.defaultPrevented || document.querySelector('dialog[open]')) return;
      if (e.key==='Escape') {
        if (immersive.focused) immersive.leave();
        else if (mobileMenu) setMobileMenu(false);
        else if (exportOpen) setExportOpen(false);
        else if (!document.querySelector('.atlas.drawing')) {setExpanded(false);setHiddenMap(false);}
        return;
      }
      const code=shortcut(e);
      if (!code || e.getModifierState('AltGraph')) return;
      // Do not take printable keys or editing shortcuts from a text field.
      if (e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable=true]') &&
          code!==keys.palette && code!==keys.help) return;
      const command=commands.find(c=>keys[c.id]===code);
      if (command && available(command.id)) {
        e.preventDefault();
        if (!e.repeat) run(command.id);
      }
    }
    document.addEventListener('keydown',key);
    return ()=>document.removeEventListener('keydown',key);
  });

  useEffect(() => {
    if (!notice) return;
    const id = setTimeout(() => setNotice(''), 6500);
    return () => clearTimeout(id);
  }, [notice]);

  useEffect(() => {
    const id = setTimeout(() => {
      const q = normalizeNumbers(search.trim());
      setFilters(f => f.q === q ? f : {...f, q});
      setPage(1);
    }, 280);
    return () => clearTimeout(id);
  }, [search]);

  useEffect(() => {
    if (demo === undefined) return;
    const controller = new AbortController();
    api<Summary>('summary?demo=' + Number(demo), undefined, controller.signal).then(setSummary).catch(showError);
    return () => controller.abort();
  }, [demo,revision]);

  useEffect(() => {
    setLocalCounts(undefined);
    if (!project?.path || demo) return;
    const controller = new AbortController();
    api<Counts>('quality?project='+encodeURIComponent(project.key),undefined,controller.signal)
      .then(setLocalCounts).catch(showError);
    return () => controller.abort();
  },[demo,project?.key,revision]);

  useEffect(() => {
    if (demo === undefined) return;
    const controller = new AbortController();
    api<Results>('images?' + query + '&page=' + page + '&sort=' + sort, undefined, controller.signal)
      .then(data => {
        if (controller.signal.aborted) return;
        setResult(data);
        if (data.page !== page) setPage(data.page);
      }).catch(e => {if (!controller.signal.aborted) {setResult(undefined); showError(e);}});
    return () => controller.abort();
  }, [demo,query,page,sort]);

  useEffect(() => {gallery.current?.scrollTo(0,0);}, [filters,page,sort,demo]);
  useEffect(() => {
    // Keep a single request in flight, even when the server is slow or restarting.
    const controller = new AbortController();
    const {signal} = controller;
    let recovering = false;
    let timer = window.setTimeout(poll, scan ? 1000 : 0);
    async function poll() {
      try {
        const state = await api<Scan>('status', undefined, signal);
        if (signal.aborted) return;
        if (!scan) {
          const stats = await api<Summary>('summary', undefined, signal);
          const mode = localStorage.getItem('bank-archive');
          setDemo(mode ? mode === 'demo' : stats.roots.length === 0 && !stats.districts.length);
          setScan(state);
          return;
        }
        const finished = running && state.phase !== 'running';
        const changed = recovering || scan.revision !== state.revision || scan.offline.join('\0') !== state.offline.join('\0');
        if (finished || changed) refresh();
        if (finished) setNotice(state.phase === 'done'
          ? num(state.scanned) + ' فایل بررسی شد • ' + num(state.errors) + ' نیازمند بررسی' + (state.warning ? ' • برخی مسیرها در دسترس نبودند' : '')
          : state.warning || 'بررسی متوقف شد. همگام‌سازی خودکار ادامه دارد.');
        if (running || changed || String(state.checking)!==String(scan.checking) || scan.phase !== state.phase || scan.started !== state.started) {
          setScan(state);
          return;
        }
      } catch (e) {
        recovering = true;
        if (!scan || running) showError(e as Error);
      }
      if (!signal.aborted) timer = window.setTimeout(poll, 1000);
    }
    return () => {controller.abort(); clearTimeout(timer);};
  }, [scan]);

  useEffect(() => {
    // Selected images can be outside the current page or filters.
    const selected = [detail, focus, ...pair].filter((p): p is Photo => !!p && p.sample === null);
    const controller = new AbortController();
    for (const id of new Set(selected.map(p => p.id))) {
      api<Photo>('item?id=' + id, undefined, controller.signal).then(sync).catch(error => {
        if (error.status === 400 || error.status === 404) sync(null);
        else showError(error);
      });
      function sync(photo: Photo | null) {
        if (controller.signal.aborted) return;
        if (detail?.id === id) {
          setDetail(current => current === detail ? photo : current);
        }
        if (focus?.id === id && (!photo?.mappable || photoVersion(photo) !== photoVersion(focus)))
          setFocus(current => current === focus ? photo?.mappable ? photo : null : current);
        if (pair.some(p => p.id === id)) {
          const valid = photo?.mappable && photo.crs;
          setPair(current => current.flatMap(p => p.id !== id ? [p] : valid ? [photo] : []));
          if (!valid) setDialog(d => d === 'compare' || d === 'change' ? '' : d);
        }
      }
    }
    return () => controller.abort();
  }, [revision]);

  async function start(path: string) {
    const state = await api<Scan>('scan', {path});
    setScan({...state, windows: !!scan?.windows, phase:'running'});
    setDialog('');
    changeArchive(false);
  }
  function archiveChanged(id:number,hidden:boolean) {
    setArchive(undefined);
    setResult(undefined);
    setDetail(p=>p?.id===id?null:p);
    setFocus(p=>p?.id===id?null:p);
    setHighlighted(undefined);
    setPair(items=>items.filter(p=>p.id!==id));
    setNotice(hidden?'تصویر پنهان شد. در «پنهان‌شده‌ها» می‌توانید آن را بازگردانید.':'تصویر به آرشیو برگشت.');
    refresh();
  }
  function toggle(photo: Photo) {
    api<Photo>('favorite', {id: photo.id, favorite: !photo.favorite}).then(updated => {
      setDetail(prev => prev?.id === updated.id ? updated : prev);
      refresh();
    }).catch(showError);
  }
  const hasFilters = !!(filters.from || filters.to || filters.root_id || filters.bands);
  const active = area || hasFilters || filters.bbox || filters.q || filters.country || filters.view !== 'all';
  const title = project?.path?.split(' / ').at(-1) || filters.region || filters.country || (filters.q ? 'نتایج جست‌وجو' : views[filters.view]);
  return <div data-scene={scene} data-focus={immersive.focused?'on':'off'}
    data-cinema={cinema&&!list&&!hiddenReview?'on':'off'} className={'app' + (mobileMenu ? ' menu-open' : '') + (collapsed ? ' collapsed' : '')}>
    {immersive.focused&&<button className="focus-exit" onClick={immersive.leave} title="خروج از تمرکز">
      <DreamIcon name="AtlasBack"/>بازگشت<kbd>Esc</kbd>
    </button>}
    <header className="top">
      <div className="brand">
        <button className="plain mobile-toggle" title="منو" aria-expanded={mobileMenu} aria-controls="library"
          onClick={() => setMobileMenu(!mobileMenu)}>{mobileMenu ? <X/> : <Menu/>}</button>
        <img className="logo" alt="" src={brand}/>
        <div className="wordmark"><h1>بانک تصویر</h1><span dir="ltr">Atlas Dream</span></div>
      </div>
      <div className="tools">
        <button className="plain nav-toggle" title={collapsed?'نمایش کتابخانه':'جمع کردن کتابخانه'}
          aria-controls="library" aria-expanded={!collapsed} onClick={()=>run('panel')}><PanelRightClose size={19}/></button>
        <div className="search">
          <Search size={19}/>
          <input ref={input} aria-label="جست‌وجو" placeholder="جست‌وجوی تصویر، کشور یا منطقه…" value={search}
            onChange={e => setSearch(e.target.value)}/>
          {search ? <button className="plain" aria-label="پاک کردن جست‌وجو" onClick={() => setSearch('')}><X size={15}/></button> : keys.search&&<kbd dir="ltr">{keys.search}</kbd>}
        </div>
        <div className="spacer"/>
        <button className="dream-action command-link" title={hint('فرمان سریع','palette')} aria-label="فرمان سریع"
          aria-keyshortcuts={keys.palette||undefined} onClick={()=>run('palette')}>
          <DreamIcon name="AtlasCommand"/><span>فرمان سریع</span>{keys.palette&&<kbd dir="ltr">{keys.palette}</kbd>}
        </button>
        <nav className="dream-route" aria-label="فضای کار">
          {scene!=='shared'&&!hiddenReview&&<button className="back-link" title={hint('بازگشت به نمای مشترک','back')}
            aria-label="بازگشت به نمای مشترک" onClick={()=>run('back')}><DreamIcon name="AtlasBack"/><span>بازگشت</span></button>}
          <button className="map-link" title={hint('نمای نقشه','map')} disabled={hiddenReview} aria-label="نمای نقشه"
            aria-pressed={scene==='map'} onClick={()=>run(scene==='map'?'back':'map')}>
            <DreamIcon name="AtlasMap"/><span>نقشه</span>
          </button>
          <button className="archive-link" title={hint('آرشیو تصاویر','archive')} aria-label="آرشیو تصاویر" aria-pressed={scene==='archive'}
            onClick={()=>run(scene==='archive'&&!hiddenReview?'back':'archive')}>
            <DreamIcon name="AtlasArchive"/><span>آرشیو</span>
          </button>
          <button className="secondary projects-link" title={hint('مدیر پروژه‌ها و شناسنامهٔ پردازش','projects')}
            aria-label="مدیر پروژه‌ها" onClick={()=>run('projects')}>
            <DreamIcon name="AtlasProjects"/><span>پروژه‌ها</span>
          </button>
        </nav>
        <button className="dream-action style-link"
          title={appearance.failed?'تلاش دوباره برای خواندن تنظیمات':hint('ظاهر و حرکت','appearance')}
          aria-label="ظاهر و حرکت" disabled={!appearance.loaded&&!appearance.failed}
          onClick={()=>appearance.failed?appearance.reload():run('appearance')}><DreamIcon name="AtlasStyle"/></button>
        <button className="dream-action focus-link" title={hint('حالت تمرکز','focus')} aria-label="حالت تمرکز"
          disabled={hiddenReview} onClick={()=>run('focus')}><DreamIcon name="AtlasFocus"/></button>
        <button className="secondary wb-link" title="کارگاه پردازش" aria-label="کارگاه پردازش" onClick={()=>setDialog('workbench')}>
          <DreamIcon name="AtlasWorkbench"/><span>کارگاه پردازش</span>
        </button>
        <button className="secondary studio-link" title="گالری و میز کار" onClick={()=>setDialog('studio')}>
          <DreamIcon name="AtlasGallery"/><span>گالری و میز کار</span>
        </button>
        <button className="secondary globe-link" disabled={hiddenReview} title="کرهٔ سه‌بعدی" onClick={()=>setDialog('globe')}>
          <DreamIcon name="AtlasGlobe"/><span>کرهٔ سه‌بعدی</span>
        </button>
        {!demo && summary?.roots.some(r=>r.enabled)
          ? <button className="offline" onClick={() => setDialog('import')}>
            {scan?.offline.length ? <><MapPinOff size={15}/> دسترسی ناقص به پوشه‌ها</> : <><i/> همگام‌سازی خودکار</>}
          </button>
          : <div className="offline"><ShieldCheck size={16}/> حالت آفلاین</div>}
        <div className="export-options" onBlur={e => {if (!e.currentTarget.contains(e.relatedTarget)) setExportOpen(false);}}>
          <button className="secondary export" disabled={hiddenReview} title="خروجی نتایج" onClick={() => setExportOpen(!exportOpen)}><ArrowDownToLine size={17}/><span>خروجی</span></button>
          {exportOpen && <div className="menu">
            <a download href={'/api/export?' + query} onClick={() => setExportOpen(false)}>فهرست CSV</a>
            <a download href={'/api/export?format=geojson&' + query} onClick={() => setExportOpen(false)}>پوشش GeoJSON</a>
          </div>}
        </div>
        <button className="primary add" title="افزودن پوشه" onClick={() => setDialog('import')}><FolderPlus size={18}/><span>افزودن پوشه</span></button>
      </div>
    </header>
    {mobileMenu && <div className="backdrop" onClick={() => setMobileMenu(false)}/>}
    <aside id="library" aria-label="کتابخانه">
      <section className={'library'+(demo ? '' : ' compact')}>
        <h2>کتابخانه{!demo && <button className="threshold" title="تنظیم آستانهٔ ابر"
          onClick={()=>setDialog('quality')}><Settings2 size={15}/>ابر از {num(summary?.threshold ?? 20)}٪</button>}</h2>
        {(Object.keys(views) as Filters['view'][]).map(view => {
          if (demo && !['all','favorites','missing'].includes(view)) return null;
          const Icon = {all: Images, favorites: Star, missing: MapPinOff, cloudy:Cloud,
            estimated:CloudSun, unknown:CircleHelp, failed:ImageOff, hidden:EyeOff}[view];
          const count = view === 'all' ? summary?.total : summary?.[view];
          const selected = !project?.path && !filters.country && filters.view === view;
          return <button key={view} data-view={view} className={selected ? 'active' : ''} aria-current={selected ? 'page' : undefined}
            onClick={() => {update({...initial,view}); setMobileMenu(false);}}>
            <Icon size={18}/><span>{views[view]}</span><small>{num(count ?? 0)}</small>
          </button>;
        })}
      </section>
      {!demo && <button className="draw-region" disabled={timePick || hiddenReview}
        onClick={()=>{setHiddenMap(false); setMobileMenu(false); setDrawRequest(n=>n+1);}}>
        <Draw size={17}/> محدودهٔ تازه روی نقشه</button>}
      {!demo && <DistrictTree items={summary?.districts ?? []} current={project?.path}
        choose={id=>api<Project>('district?id='+id).then(openDistrict).catch(showError)}/>}
      <div className="tree-title"><h2>مناطق جغرافیایی</h2><span>{num(countries.length)} کشور</span></div>
      <CountryTree countries={countries} filters={filters} choose={patch => {
        update(project?.path ? {...patch,bbox:''} : patch); if (patch.region !== undefined) setMobileMenu(false);
      }}/>
      <div className="side-bottom">
        <button className="archive-mode" title={demo ? 'رفتن به آرشیو من' : 'دیدن نمونه‌های آزمایشی'}
          onClick={() => changeArchive(!demo)}>
          {demo ? <Database size={19}/> : <HardDrive size={19}/>}
          <span>{demo ? 'آرشیو نمونه' : 'آرشیو من'}<small>{demo ? 'رفتن به آرشیو من' : size(summary?.size ?? 0) + ' • دیدن نمونه‌ها'}</small></span>
          <ChevronLeft size={16}/>
        </button>
        <button className="help" onClick={() => setDialog('help')}><CircleHelp size={17}/> راهنمای برنامه {keys.help&&<kbd dir="ltr">{keys.help}</kbd>}</button>
      </div>
    </aside>
    <main className={expanded ? 'expanded' : hiddenMap || hiddenReview ? 'no-map' : ''}>
      {demo !== undefined && <AtlasMap drawRequest={drawRequest} windows={!!scan?.windows} categories={{items:summary?.districts ?? [],saved}}
        query={hiddenReview ? 'view=missing&demo=0' : query} onProject={loadProject} bbox={filters.bbox} project={project?.geometry} focus={focus} expanded={expanded}
        shortcut={keys.goto} pin={pin} clearPin={()=>setPin(undefined)} coordinates={()=>setDialog('coordinates')}
        destination={destination} highlighted={highlighted} onHighlight={setHighlighted} picking={timePick} timePick={timePick} onPick={(latlng,radius) => {
          setTimePick(false);
          if(latlng && radius) {
            setPlace({lat:latlng.lat,lon:latlng.lng,radius});
            setDialog('time');
          }
        }}
        onExpand={() => setExpanded(!expanded)} onArea={bbox => update({bbox})}
        onOpen={id => api<Photo>('item?id=' + id).then(setDetail).catch(showError)} onError={setNotice}/>}
      <SplitHandle/>
      <div className="browse" id="image-catalog">
        {running && <button className="scan-state" onClick={() => setDialog('import')}><RefreshCw className="spin" size={15}/>
          در حال بررسی پوشه‌ • {num(scan.scanned)} تصویر <span>جزئیات و توقف</span></button>}
        <div className={demo && !active ? 'toolbar compact' : 'toolbar'}>
          <div className="collection-title">
            <h2 title={title}>{title}</h2><span aria-live="polite">{num(result?.count ?? 0)} تصویر</span>
            {active && <button className="clear" title="حذف محدودیت‌ها" onClick={() => update(initial)}><X size={14}/>{area ? 'محدوده' : 'پاک کردن'}</button>}
          </div>
          {!hiddenReview && <AnalysisBar area={area} demo={!!demo} pair={pair} clear={() => setPair([])} show={name=>{
              if(name==='time'){setHiddenMap(false);setTimePick(true);}
              else setDialog(name);
            }}
            error={setNotice} load={loadProject}/>}
          <div className="spacer"/>
          {!hiddenReview && <button className="plain map-toggle" onClick={() => setHiddenMap(!hiddenMap)} title={hiddenMap ? 'نمایش نقشه' : 'پنهان کردن نقشه'}>
            <PanelRightClose className={hiddenMap ? 'closed' : ''} size={17}/></button>}
          <button className={'secondary filters' + (hasFilters ? ' selected' : '')} title="فیلتر" onClick={() => setDialog('filter')}><SlidersHorizontal size={16}/><span>فیلتر</span></button>
          <div className="secondary sort"><ArrowDownWideNarrow size={16}/><span>{sorts[sort]}</span><ChevronDown size={14}/>
            <select aria-label="مرتب‌سازی" value={sort} onChange={e => {setSort(e.target.value as keyof typeof sorts); setPage(1);}}>
              {Object.entries(sorts).map(([key,title]) => (key !== 'best' || area) && (key !== 'size' || !demo) ? <option value={key} key={key}>{title}</option> : null)}
            </select>
          </div>
          <div className="layout">
            {!hiddenReview&&<button title={hint('گالری سینمایی','gallery')} aria-label="گالری سینمایی"
              aria-pressed={!list&&cinema} className={!list&&cinema?'selected':''}
              onClick={()=>run('gallery')}><DreamIcon name="AtlasGallery" size={18}/></button>}
            <button title="نمای شبکه‌ای" aria-pressed={!list&&!cinema} className={!list&&!cinema ? 'selected' : ''}
              onClick={()=>{setList(false);setCinema(false);}}><LayoutGrid size={17}/></button>
            <button title="نمای فهرست" aria-pressed={list} className={list ? 'selected' : ''} onClick={() => setList(true)}><List size={19}/></button>
          </div>
        </div>
        <div ref={gallery} className="gallery">
          {hiddenReview && <p className="archive-hint"><EyeOff size={17}/>این فهرست فقط تصاویر پنهانِ پوشه‌های متصل را نشان می‌دهد. برای دیدن گزارش روی نام تصویر بزنید.</p>}
          {filters.view==='missing' && !demo && <p className="archive-hint"><MapPinOff size={17}/>این تصاویر موقعیت معتبر ندارند و روی نقشه یا کره دیده نمی‌شوند. برای بررسی علت، گزارش تصویر را باز کنید.</p>}
          {area && !demo && <div className="district-banner">
            <div><b>{project?.path?.split(' / ').join(' ← ') || 'محدودهٔ انتخابی'}</b>
              {project?.path ? 'عضویت براساس اشتراک مساحتی است.' : 'برای دسترسی دوباره به تصاویر این محدوده، آن را نام‌گذاری کنید.'}</div>
            {project?.path && <select aria-label="فیلتر در محدوده" value={filters.view}
              onChange={e=>update({view:e.target.value as Filters['view']})}>
              {(['all','favorites','cloudy','estimated','unknown'] as const).map(v=>
                <option key={v} value={v}>{views[v]} {localCounts ? ' · '+num(localCounts[v==='all'?'total':v]) : ''}</option>)}
            </select>}
            <button className="secondary edit-region" onClick={()=>setDialog('region')}>
              <PenLine size={15}/>{project?.path ? 'ویرایش محدوده' : 'ذخیرهٔ محدوده'}</button>
          </div>}
          {area && <p className="ranking">
            {sort === 'best' && 'اولویت با پوشش بیشتر، سپس پیکسل کوچک‌تر و در پایان تاریخ جدیدتر است. '}
            رتبه‌بندی و نقشهٔ کمبود براساس پوشش هندسی‌اند. زمان تغییر فایل در رتبه‌بندی لحاظ نمی‌شود.
            {!demo && ' روی هر کارت، سهم پیکسل‌های معتبر از کل محدوده را جداگانه بسنجید. اعتبار پیکسل به معنی نبود ابر نیست.'}
          </p>}
          {result?.count === 0 && <div className="empty">
            <Images size={31}/>
            <h3>{active ? 'تصویری با این مشخصات پیدا نشد' : running ? 'در حال خواندن فایل‌ها…'
              : summary?.roots.length ? 'تصاویر تازهٔ پوشه‌ها اینجا نمایش داده می‌شوند' : 'پوشهٔ تصاویر خود را اضافه کنید'}</h3>
            {active ? <button className="secondary" onClick={() => update(initial)}>نمایش همه تصاویر</button>
              : !running && <button className="primary" onClick={() => setDialog('import')}><FolderPlus size={17}/> افزودن پوشه</button>}
          </div>}
          <div className={list ? 'cards list' : 'cards'}>
            {result?.items.map((photo,index) => hiddenReview ?
              <article key={photo.id} className="hidden-photo" onContextMenu={e=>archiveMenu(e,photo,setArchive)}>
                <button className="card" title="گزارش بررسی تصویر" onClick={()=>setArchive({photo,action:'report'})}>
                  <div className="caption">
                    <strong dir="auto">{photo.name}</strong>
                    <span dir="ltr" title={photo.path}>{photo.path}</span>
                  </div>
                </button>
                <button className="compare-toggle restore-file" onClick={()=>setArchive({photo,action:'restore'})}>
                  <Eye size={16}/>بازگردانی به آرشیو</button>
              </article> : <article key={photo.id} className={photo.id === highlighted ? 'linked' : ''}
              onContextMenu={e=>archiveMenu(e,photo,setArchive)}
              onMouseEnter={()=>setHighlighted(photo.mappable ? photo.id : undefined)} onMouseLeave={()=>setHighlighted(undefined)}
              onFocus={()=>setHighlighted(photo.mappable ? photo.id : undefined)} onBlur={()=>setHighlighted(undefined)}>
              <button className="card" onClick={e=>{
                setOrigin(e.currentTarget.querySelector('.thumb')?.getBoundingClientRect());setDetail(photo);
              }}>
                <div className="thumb"><Preview offline={offline(photo)} photo={photo}/>
                  {!demo && !list && photo.cloud_pct != null && <span className="cloud-chip" title={cloudLabel(photo)}>
                    <Cloud size={13}/>{num(+photo.cloud_pct.toFixed(1))}٪ {photo.cloud_source==='RGB' ? 'برآورد' :
                      photo.cloud_source==='QA_PIXEL' ? 'QA' : 'فایل'}</span>}
                </div>
                <div className="caption">
                  {cinema&&!list&&<b className="frame-index" aria-hidden="true">{num(index+1)}</b>}
                  <strong dir="auto" title={photo.name}>{photo.name}</strong>
                  <span><MapPin size={14}/>{photo.mappable && photo.country || 'بدون موقعیت'}{photo.mappable && photo.region && '، ' + photo.region}{photo.mappable && photo.nearby && ' · نزدیک ' + photo.nearby}</span>
                </div>
                <time dateTime={photo.date}><CalendarDays size={13}/>{faDate(photo.date)}</time>
              </button>
              <CardAnalysis key={[project?.key,filters.bbox,photoVersion(photo)].join(':')} photo={photo} area={area} pair={pair}
                selection={{project:project?.key ?? '', bbox:filters.bbox}} toggle={p =>
                setPair(prev => prev.some(item => item.id === p.id) ? prev.filter(item => item.id !== p.id) : [...prev,p])}/>
              {photo.mappable && <button className="card-locate" title="یافتن روی نقشه"
                onClick={()=>{setHiddenMap(false); setFocus({...photo});}}><LocateFixed size={16}/></button>}
              <Favorite photo={photo} toggle={toggle}/>
            </article>)}
          </div>
          {result && result.pages > 1 && <div className="pagination">
            <button aria-label="صفحه قبل" className="secondary" disabled={result.page === 1} onClick={() => setPage(result.page-1)}><ChevronRight size={17}/></button>
            صفحه {num(result.page)} از {num(result.pages)}
            <button aria-label="صفحه بعد" className="secondary" disabled={result.page === result.pages} onClick={() => setPage(result.page+1)}><ChevronLeft size={17}/></button>
          </div>}
        </div>
      </div>
    </main>
    {dialog==='palette'&&<Commands keys={keys} run={run} available={available} close={()=>setDialog('')}/>}
    {(dialog==='appearance'||dialog==='keys')&&<Appearance value={appearance.value} save={appearance.save}
      showKeys={dialog==='keys'} close={()=>setDialog('')}/>}
    {dialog === 'coordinates' && <Coordinates previous={pin} close={()=>setDialog('')} go={p=>{
      if (hiddenReview) update(initial);
      setHiddenMap(false);setMobileMenu(false);setPin({...p});setDialog('');
    }}/>}
    {(dialog === 'workbench'||dialog === 'projects'||dialog === 'processing') &&
      <Workbench initial={dialog==='workbench'?'mosaic':dialog} summary={summary} revision={revision}
      photos={demo || hiddenReview ? [] : result?.items ?? []} focus={demo || hiddenReview ? undefined : focus ?? undefined}
      project={project?.key.startsWith('district:') ? project.key : undefined} area={filters.bbox}
      close={()=>setDialog('')} open={setDetail} sources={()=>setDialog('import')} refresh={refresh}/>}
    {dialog === 'globe' && !hiddenReview && <GlobeDialog photos={result?.items.filter(p=>p.mappable) ?? []} close={()=>setDialog('')}
      open={photo=>{setDialog('');setDetail(photo);}}/>}
    {dialog === 'studio' && <Studio archive={setArchive} reviewHidden={()=>{setDialog('');update({...initial,view:'hidden'});}}
      summary={summary} demo={!!demo} filters={hiddenReview ? initial : filters} project={project} revision={revision}
      offline={offline} open={setDetail} close={()=>setDialog('')} sources={()=>setDialog('import')}/>}
    {dialog === 'region' && <NamedRegionDialog items={summary?.districts ?? []} project={project} bbox={filters.bbox}
      close={()=>setDialog('')} done={p=>{
        if (p) openDistrict(p);
        else {update(initial); refresh(); setNotice('محدوده حذف شد. همهٔ تصاویر در آرشیو باقی ماندند.');}
      }}/>}
    {dialog === 'quality' && <QualityDialog threshold={summary?.threshold ?? 20}
      close={()=>setDialog('')} done={()=>{refresh();setMobileMenu(false);}}/>}
    {dialog === 'import' && scan && <ImportDialog scan={scan} changed={added=>{
      if (added) {setDialog(''); changeArchive(false);}
      if (filters.root_id) update({root_id:''});
      refresh();
    }} roots={summary?.roots ?? []} start={start}
      cancel={() => api('cancel',{}).catch(showError)} close={() => setDialog('')}/>}
    {dialog === 'filter' && <FilterDialog filters={filters} demo={!!demo} roots={summary?.roots ?? []}
      apply={({from,to,bands,root_id}) => update({from,to,bands,root_id})} close={() => setDialog('')}/>}
    {dialog==='time' && place && <TimeDialog place={place} close={()=>setDialog('')}/>}
    {dialog==='change' && <ChangeDialog key={pairVersion} pair={pair} compare={()=>setDialog('compare')} close={()=>setDialog('')}/>}
    {dialog==='plan' && <PlanDialog query={query} close={()=>setDialog('')}/>}
    {dialog === 'gaps'  && <GapDialog query={query} close={() => setDialog('')}/>}
    {dialog === 'compare' && <CompareDialog key={pairVersion} pair={pair} close={() => setDialog('')}/>}
    {dialog === 'help' && <Help keys={keys} close={() => setDialog('')}/>}
    {detail && <DetailDialog key={detail.id} origin={origin} photo={detail} offline={offline(detail)} windows={!!scan?.windows} toggle={toggle}
      archive={setArchive} close={() => {setDetail(null);setOrigin(undefined);}}
      locate={photo => {
        if (hiddenReview) update(initial);
        setDialog('');setOrigin(undefined);setFocus({...photo});setHiddenMap(false);setDetail(null);
      }}/>}
    {archive && <ArchiveDialog request={archive} windows={!!scan?.windows} close={()=>setArchive(undefined)}
      changed={archiveChanged}/>}
    {notice && <button className="notice" role="status" onClick={() => setNotice('')}>{notice}<X size={15}/></button>}
  </div>;
}

// React delegates wheel events passively. Use one cancellable listener for
// all forms, including dialogs opened later, and leave the canvases alone.
const root=document.getElementById('root')!;
root.addEventListener('wheel',parameterWheel,{capture:true,passive:false});
createRoot(root).render(<App/>);
