import {useEffect, useRef, useState} from 'react';
import L from 'leaflet';
import {Clock3, Layers, Blend, ChevronsLeftRight, FileUp, MapPinned, SplitSquareHorizontal, X} from 'lucide-react';
import {api, Bounds, faDate, num, Measurement, Photo} from './model';
import {Dialog} from './Dialogs';
import {addStreets} from './streets';
import {relief} from './atlas';

export type Project = {key: string; path?:string; geometry: GeoJSON.Geometry};
const percent = (n: number) => n > 0 && n < .01 ? 'کمتر از ۰٫۰۱٪'
  : n < 99.99999999 && n > 99.99 ? 'بیش از ۹۹٫۹۹٪' : num(n) + '٪';

function dateLabel(photo: Photo) {
  if (photo.acquired) return 'ثبت • ' + faDate(photo.acquired);
  if (!photo.date) return 'تاریخ نامعلوم';
  const source = photo.sample !== null ? 'نمونه' : photo.date_source === 'tiff' ? 'برچسب TIFF'
    : photo.date_source === 'mtime' ? 'تغییر فایل' : 'منبع نامعلوم';
  return source + ' • ' + faDate(photo.date);
}

type Selection = {project:string; bbox:string};
type Request = {ticket:string; controller:AbortController};

function cancelMeasurement(job:Request) {
  job.controller.abort();
  void api('coverage/cancel', {ticket:job.ticket}).catch(() => {});
}

function Coverage({photo, selection}: {photo:Photo; selection:Selection}) {
  const current = useRef<Request | null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [fresh,setResult] = useState<Measurement>();
  const cached = photo.measurement?.project === selection.project ? photo.measurement : undefined;
  const result = fresh ?? (!busy && !error ? cached : undefined);
  useEffect(() => () => {
    if (current.current) cancelMeasurement(current.current);
  }, []);

  async function measure() {
    if (current.current) {
      cancelMeasurement(current.current);
      current.current = null;
      setBusy(false);
      return;
    }
    const job = {ticket:crypto.randomUUID(),controller:new AbortController()};
    current.current = job;
    setBusy(true);
    setError('');
    setResult(undefined);
    try {
      const value = await api<Measurement>('coverage', {
        id:photo.id, ticket:job.ticket, ...selection,
      }, job.controller.signal);
      if (!job.controller.signal.aborted) setResult(value);
    } catch (e) {
      if (!job.controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (current.current === job) {
        current.current = null;
        setBusy(false);
      }
    }
  }

  if (photo.coverage == null) return <b>پوشش نامعلوم • نقطهٔ دستی</b>;
  const criteria = result && [result.nodata && 'NoData', result.mask && 'ماسک اعتبار',
    result.alpha && 'آلفای مثبت'].filter(Boolean).join('، ');
  return <div className="pixel-coverage">
    <div className="coverage-pair" aria-live="polite">
      <b>هندسی <strong>{percent(result?.geometric ?? photo.coverage)}</strong></b>
      <b>پیکسل معتبر <strong>{result ? '≈ ' + percent(result.valid) : busy ? '…' : error ? 'نامعلوم' : '—'}</strong></b>
    </div>
    {!photo.has_outline && <small>مرز هندسی با کادر تقریبی</small>}
    {photo.sample !== null ? <small>نمونهٔ نمایشی، بدون رستر واقعی</small> :
      <button className="measure" onClick={measure}>{busy ? 'لغو سنجش' : result ? 'سنجش دوباره' : 'سنجش پوشش واقعی'}</button>}
    {busy && <small role="status">در حال خواندن نمونه‌های تصویر…</small>}
    {error && <small role="alert">{error}</small>}
    {result && <>
      {result === cached && <small>آخرین سنجش ثبت‌شدهٔ همین محدوده • {new Date(result.measured*1000).toLocaleString('fa-IR')}</small>}
      <small>برآورد از کل محدوده با {num(result.samples)} نقطهٔ نمونه</small>
      <small>{criteria || 'طبق دادهٔ ثبت‌شده، بدون ماسک یا NoData'}</small>
      <details>
        <summary>روش و محدودیت سنجش</summary>
        شبکهٔ هم‌مساحت کروی روی بخش مشترک با حداکثر ۶۵٬۵۳۶ نمونه. بیرون تصویر در کل مساحت حساب می‌شود و سهم معتبر ندارد.
        همهٔ باندهای نمایشی ({result.bands.map(num).join('، ')}) باید مقدار متناهی و متفاوت با NoData داشته باشند.
        اگر ماسک داخلی یا جانبی (.msk) ثبت شده باشد باید غیرصفر باشد. آلفای مثبت سهم کامل دارد.
        جزئیات ریز ممکن است در نمونه‌ها دیده نشوند. این سنجش ابر را تشخیص نمی‌دهد.
      </details>
    </>}
  </div>;
}

export function CardAnalysis({photo, area, pair, toggle, selection}: {
  photo: Photo; area: boolean; pair: Photo[]; toggle: (photo: Photo) => void; selection:Selection;
}) {
  const selected = pair.some(p => p.id === photo.id);
  const canCompare = photo.lon !== null && !photo.manual && !photo.error && !!photo.crs;
  return <>
    {area && <div className="metrics">
      <Coverage photo={photo} selection={selection}/>
      <span>{photo.resolution ? num(photo.resolution) + ' متر بر پیکسل' : 'وضوح نامعلوم'}</span>
      <span>{dateLabel(photo)}</span>
    </div>}
    {photo.sample === null && <button className="compare-toggle"
      aria-pressed={selected} disabled={!canCompare || (!selected && pair.length === 2)}
      onClick={() => toggle(photo)}>
      <SplitSquareHorizontal size={15}/>
      {!canCompare ? 'بدون مرجع مکانی' : selected ? 'حذف از مقایسه' : 'انتخاب برای مقایسه'}
    </button>}
  </>;
}

export function AnalysisBar({area, demo, pair, clear, load, show, error}: {
  area: boolean; demo: boolean; pair: Photo[]; clear: () => void;
  load: (p: Project) => void; show: (name: 'gaps'|'compare'|'time'|'plan'|'change') => void; error: (msg: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  async function importArea(file?: File) {
    if (!file) return;
    setBusy(true);
    try {
      if (file.size > 1024 * 1024) throw new Error('حداکثر حجم GeoJSON یک مگابایت است.');
      const data = JSON.parse(await file.text());
      if (!data || typeof data !== 'object') throw new Error('ساختار GeoJSON نامعتبر است.');
      const project = await api<Project>('project', data);
      load(project);
    } catch (e) {
      error(e instanceof SyntaxError ? 'پروندهٔ GeoJSON خوانا نیست.' : (e as Error).message);
    } finally {setBusy(false);}
  }
  return <div className="analysis-bar">
    <input ref={input} hidden type="file" accept=".json,.geojson" aria-label="محدودهٔ پروژه GeoJSON"
      onChange={e => {importArea(e.target.files?.[0]); e.target.value = '';}}/>
    <button onClick={() => input.current?.click()} disabled={busy} title="GeoJSON • Polygon / MultiPolygon • WGS84">
      <FileUp size={16}/> ورود محدودهٔ پروژه</button>
    <button disabled={!area} onClick={() => show('gaps')} title="محدوده را روی نقشه بکشید یا GeoJSON وارد کنید">
      <MapPinned size={16}/> نقشهٔ کمبود آرشیو</button>
    {!demo && <button disabled={pair.length !== 2} onClick={() => show('compare')}>
      <SplitSquareHorizontal size={16}/> قبل و بعد ({num(pair.length)} از ۲)</button>}
    {!demo && <>
      <button onClick={()=>show('time')}><Clock3 size={16}/> ماشین زمان محله</button>
      <button disabled={pair.length!==2} onClick={()=>show('change')} title="دو تصویر برای مقایسه انتخاب کنید"><Blend size={16}/> نقشهٔ تغییرات</button>
      <button disabled={!area} onClick={()=>show('plan')} title="کادر یا چندضلعی انتخاب کنید"><Layers size={16}/> پوشش بیشتر با عکس کمتر</button>
    </>}
    {!!pair.length && <button onClick={clear} title="پاک کردن انتخاب مقایسه"><X size={16}/> پاک کردن</button>}
  </div>;
}

type Frame = {bounds: Bounds; images: {png: string; valid: boolean}[]};
const home = {zoom: 1, x: .5, y: .5};
const unit = (v: number) => Math.min(1, Math.max(0, v));

export function CompareDialog({pair, close}: {pair: Photo[]; close: () => void}) {
  const [swapped, setSwapped] = useState(false);
  const [view, setView] = useState(home);
  const [frame, setFrame] = useState<Frame>();
  const [error, setError] = useState('');
  const [split, setSplit] = useState(50);
  const ordered = [...pair].sort((a,b) => (a.acquired || a.date || '').localeCompare(b.acquired || b.date || ''));
  if (swapped) ordered.reverse();
  const [before, after] = ordered;
  useEffect(() => {
    const controller = new AbortController();
    setFrame(undefined);
    setError('');
    api<Frame>('compare', {before: before.id, after: after.id, ...view}, controller.signal)
      .then(setFrame).catch(e => {if (!controller.signal.aborted) setError(e.message);});
    return () => controller.abort();
  }, [before.id, after.id, view]);
  function move(dx: number, dy: number) {
    const step = .35 / (view.zoom-1);
    setView({...view, x: unit(view.x+dx*step), y: unit(view.y+dy*step)});
  }
  return <Dialog title="قبل و بعد" wide close={close}>
    <div dir="ltr" className="scene-labels">{ordered.map((p,i) => <div key={p.id} dir="rtl">
      <b>{i === 0 ? 'قبل' : 'بعد'} • <bdi>{p.name}</bdi></b>
      <div>{dateLabel(p)} • <bdi>{p.crs}</bdi></div>
    </div>)}</div>
    {error ? <p className="error" role="alert">{error}</p> : !frame ? <p role="status">آماده‌سازی نمای مشترک…</p> : <>
      <div className="swipe" dir="ltr">
        {frame.images.map((image, i) => <img key={ordered[i].id} draggable={false}
          src={'data:image/png;base64,' + image.png} alt={ordered[i].name}
          style={{clipPath: i === 0 ? 'inset(0 ' + (100-split) + '% 0 0)' : 'inset(0 0 0 ' + split + '%)'}}/>)}
        <span className="divider" style={{left:split+'%'}}><ChevronsLeftRight/></span>
        <input type="range" aria-label="جداکنندهٔ قبل و بعد" min={0} max={100} value={split}
          onChange={e => setSplit(Number(e.target.value))}/>
      </div>
      {frame.images.some(i => !i.valid) && <p role="alert" className="error">حداقل یک نما در این مقیاس پیکسل معتبر ندارد.</p>}
      <div className="view-actions">
        <button className="secondary" onClick={() => setSwapped(!swapped)}>جابه‌جایی</button>
        <button className="secondary" disabled={view.zoom >= 128} onClick={() => setView({...view,zoom:view.zoom*2})}>بزرگ‌نمایی +</button>
        <button className="secondary" disabled={view.zoom <= 1} onClick={() => setView({...view,zoom:view.zoom/2})}>کوچک‌نمایی −</button>
        <button className="secondary" onClick={() => setView(home)}>نمای مشترک ×{num(view.zoom)}</button>
        {view.zoom > 1 && <div dir="ltr">{(['←','↑','↓','→']).map((arrow,i) =>
          <button className="secondary" key={arrow} onClick={() => move([-1,0,0,1][i],[0,-1,1,0][i])}>{arrow}</button>)}</div>}
      </div>
      <div className="extent" dir="ltr">WGS84 • {frame.bounds.map(v => v.toFixed(6)).join(', ')}</div>
    </>}
    <p>جداکننده را بکشید یا با کلیدهای جهت جابه‌جا کنید. ناحیهٔ شطرنجی فاقد دادهٔ قابل نمایش است. تاریخ فایل یا برچسب لزوماً زمان تصویربرداری نیست. روشنایی هر پیش‌نمایش جداگانه تنظیم می‌شود.</p>
  </Dialog>;
}

const legend = {
  empty: ['بدون تصویر', '#fa6075'], old: ['فقط قدیمی', '#f8b53b'],
  coarse: ['فقط کم‌وضوح', '#59b7ff'], both: ['هم قدیمی و هم کم‌وضوح', '#bc85ff'],
  good: ['دارای تصویر مناسب', '#32d49d'], mixed: ['تازگی و وضوح در دو تصویر جدا', '#ece875'],
  unknown: ['اطلاعات ناکافی', '#acb6c6'],
};
type Gaps = {boxes: number; sections: {kind: keyof typeof legend; percent: number; geometry: GeoJSON.Geometry|null}[]};

function GapMap({result}: {result: Gaps}) {
  const node = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const map = L.map(node.current!, {crs: L.CRS.EPSG4326, zoomSnap: 0, maxZoom: 21, attributionControl:false});
    relief().setOpacity(.6).addTo(map);
    const removeStreets = addStreets(map,()=>{},()=>{});
    const bounds = L.latLngBounds([]);
    for (const {kind, geometry, percent: share} of result.sections) {
      if (!geometry) continue;
      const layer = L.geoJSON(geometry, {style:{color:legend[kind][1], weight:1, fillOpacity:.8}})
        .bindTooltip(legend[kind][0] + ' • ' + percent(share)).addTo(map);
      bounds.extend(layer.getBounds());
    }
    map.fitBounds(bounds, {padding:[22,22]});
    const observer = new ResizeObserver(() => map.invalidateSize());
    observer.observe(node.current!);
    return () => {observer.disconnect(); removeStreets(); map.remove();};
  }, [result]);
  return <>
    <div className="gap-map" dir="ltr" ref={node} aria-label="پوشش هندسی محدوده"/>
    <small dir="ltr">© OpenStreetMap contributors · ODbL · openstreetmap.org/copyright</small>
    <div className="legend">{result.sections.map(({kind,percent: share}) =>
      <span key={kind}><i style={{background:legend[kind][1]}}/>{legend[kind][0]} <b>{percent(share)}</b></span>)}</div>
    {!!result.boxes && <p>برای {num(result.boxes)} تصویر از کادر تقریبی استفاده شد.</p>}
  </>;
}

export function GapDialog({query, close}: {query: string; close: () => void}) {
  const [since, setSince] = useState('2024-01-01');
  const [metres, setMetres] = useState('10');
  const [result, setResult] = useState<Gaps>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setResult(undefined);
    setError('');
    const timer = setTimeout(() => {
      if (!since || !(+metres > 0)) return setError('تاریخ و اندازهٔ پیکسل مثبت لازم است.');
      api<Gaps>('gaps?' + query + '&' + new URLSearchParams({since,metres}), undefined, controller.signal)
        .then(setResult).catch(e => {if (!controller.signal.aborted) setError(e.message);});
    }, 300);
    return () => {clearTimeout(timer); controller.abort();};
  }, [query,since,metres]);
  return <Dialog title="نقشهٔ کمبود آرشیو" wide close={close}>
    <div className="fields">
      <label>تازه از تاریخ میلادی<input type="date" value={since} onChange={e => setSince(e.target.value)}/></label>
      <label>حداکثر متر بر پیکسل<input type="number" min="0" step="any" dir="ltr" value={metres} onChange={e => setMetres(e.target.value)}/></label>
    </div>
    <p>پوشش هندسی نتایج با فیلترهای فعلی، بدون سنجش اعتبار پیکسل‌ها. تصاویر بدون موقعیت و نقاط دستی در محاسبه نیستند. زمان تغییر فایل ملاک تازگی نیست.</p>
    {error ? <p role="alert" className="error">{error}</p> : result ? <GapMap result={result}/> : <p role="status">محاسبهٔ پوشش…</p>}
  </Dialog>;
}
