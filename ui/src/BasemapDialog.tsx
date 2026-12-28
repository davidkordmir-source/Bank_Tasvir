import {useState} from 'react';
import {FolderOpen, FolderTree, Image, RotateCcw} from 'lucide-react';
import {Dialog} from './Dialogs';
import {api, Bounds, normalizeNumbers, num} from './model';

export type Basemap = {
  key:string; name:string; kind:string; bounds:Bounds;
  custom:boolean; error:string; available:boolean; attribution:string;
  scheme?:string; scheme_source?:string; layer?:string; crs?:string; coverage?:string;
  low?:number; high?:number; tile_size?:number; levels?:number[];
};

const fields = ['غرب', 'جنوب', 'شرق', 'شمال'];
function zoomLevels(base: Basemap) {
  const {levels=[],low=0,high=0}=base;
  if (base.coverage==='header') return 'زوم اعلام‌شده '+num(low)+' تا '+num(high);
  if (levels.length===1||levels.length!==high-low+1) return 'زوم '+levels.map(num).join('، ');
  return 'زوم '+num(low)+' تا '+num(high);
}
const fileName=(s:string)=>s.trim().replace(/^"|"$/g,'');

export function BasemapDialog({current,windows,close,apply}:{
  current?: Basemap; windows:boolean; close:()=>void; apply:(base:Basemap)=>void;
}) {
  const [path,setPath] = useState('');
  const [manual,setManual] = useState(false);
  const [bounds,setBounds] = useState(['','','','']);
  const [error,setError] = useState(current?.error || '');
  const [busy,setBusy] = useState(false);
  const [scheme,direction]=useState('auto');
  const [choices,layers]=useState<string[]>([]), [layer,pick]=useState('');
  const [licensed,confirm]=useState(false);
  const name=fileName(path);
  const gpkg=/\.gpkg$/i.test(name), ecw=/\.ecw$/i.test(name);
  const allowScheme=!/\.(?:gpkg|pmtiles|jpe?g|png|webp|tiff?|btf|tf8|geotiff|ecw|jp2|j2[ck]|jpc)$/i.test(name);
  const allowManual=!/\.(?:mbtiles|gpkg|pmtiles)$/i.test(name);
  const update=(s:string)=>{
    setPath(s);pick('');layers([]);setError('');confirm(false);direction('auto');
  };

  async function submit(action: 'choose'|'folder'|'set'|'reset') {
    setBusy(true);
    setError('');
    try {
      if (action === 'choose'||action==='folder') {
        const picked = await api<{path:string}>(action==='folder'?'choose':'basemap/choose',{});
        if (picked.path) update(picked.path);
        return;
      }
      const filename = action === 'reset' ? '' : name;
      if (action === 'set' && !filename) throw new Error('مسیر کامل فایل یا پوشه را وارد کنید.');
      const limits = action === 'set' && allowManual && manual ? bounds.map(v => Number(normalizeNumbers(v.trim()))) : undefined;
      if (limits) {
        const [w,s,e,n] = limits;
        if (bounds.some(v => !v.trim()) || !limits.every(Number.isFinite)
          || w < -180 || e > 180 || s < -90 || n > 90 || w >= e || s >= n)
          throw new Error('مختصات را به درجه وارد کنید. غرب باید از شرق و جنوب از شمال کوچک‌تر باشد.');
      }
      let selectedLayer=layer;
      if (action==='set'&&gpkg&&!layer) {
        const available=await api<{layers:string[]}>('basemap/layers',{path:filename});
        if (available.layers.length>1) {
          layers(available.layers);
          setError('چند لایهٔ تصویری پیدا شد. لایهٔ مورد نظر را انتخاب کنید.');
          return;
        }
        selectedLayer=available.layers[0];
      }
      const selected = await api<Basemap>('basemap', action==='reset'?{path:''}:{
        path:filename,bounds:limits,scheme:allowScheme?scheme:'auto',
        layer:gpkg?selectedLayer:undefined,ecw_confirmed:ecw&&licensed});
      if (!selected.available) throw new Error(selected.error || 'نقشهٔ پایه در دسترس نیست.');
      apply(selected);
      close();
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }

  return <Dialog title="نقشهٔ پایهٔ محلی" close={close}>
    {current && <div className="source-summary">
      <Image size={20}/><span>نقشهٔ فعلی<bdi dir="auto">{current.name}</bdi>
        {current.custom&&<bdi dir="ltr">{[current.kind,current.layer,current.scheme?.toUpperCase(),current.crs].filter(Boolean).join(' · ')}</bdi>}
        {current.scheme&&<>{zoomLevels(current)} · کاشی {num(current.tile_size!)} پیکسلی
          <bdi dir="ltr">{current.bounds.map(n=>Number(n.toPrecision(7))).join(', ')}</bdi>
          {['coarsest','world-fallback'].includes(current.coverage||'')&&'محدودهٔ نمایش اولیه تقریبی است.'}</>}
      </span>
    </div>}
    <form onSubmit={e=>{e.preventDefault(); void submit('set');}}>
      <label htmlFor="basemap-path">مسیر محلی فایل یا پوشهٔ کاشی</label>
      <input id="basemap-path" value={path} onChange={e=>update(e.target.value)} disabled={busy}
        dir="ltr" spellCheck={false} required placeholder={windows ? 'D:\\Maps\\satellite.tif' : '/maps/satellite.tif'}/>
      {windows && <div className="input-row map-file-actions">
        <button className="secondary" type="button" disabled={busy} onClick={()=>void submit('choose')}>
          <FolderOpen size={16}/> انتخاب فایل
        </button>
        <button className="secondary" type="button" disabled={busy} onClick={()=>void submit('folder')}>
          <FolderTree size={16}/> پوشهٔ کاشی
        </button>
      </div>}
      <p>فایل تصویری یا پوشهٔ اصلی شامل <bdi dir="ltr">z/x/y</bdi> را انتخاب کنید. نقشه در جای خود می‌ماند.</p>
      <div className="file-formats" dir="ltr">GeoTIFF · COG · JPEG · PNG · WebP · JPEG 2000 · MBTiles · GeoPackage · PMTiles v3 · XYZ · TMS</div>
      {allowScheme&&<>
        <label>ترتیب ردیف کاشی
          <select value={scheme} onChange={e=>{direction(e.target.value);setError('');}} disabled={busy}>
            <option value="auto">خودکار از فراداده یا استاندارد بسته</option>
            <option value="xyz">XYZ · ردیف صفر از شمال</option>
            <option value="tms">TMS · ردیف صفر از جنوب</option>
          </select>
        </label>
        <p>پوشهٔ کاشی با شبکهٔ وب مرکاتور <bdi>EPSG:3857</bdi> و کاشی ۲۵۶ یا ۵۱۲ پیکسلی. پیش‌فرض MBTiles از جنوب است.</p>
      </>}
      {choices.length>0&&<label>لایهٔ تصویری
        <select value={layer} required onChange={e=>{pick(e.target.value);setError('');}} disabled={busy}>
          <option value="" disabled>انتخاب کنید…</option>
          {choices.map(k=><option key={k} value={k}>{k}</option>)}
        </select>
      </label>}
      {ecw&&<label className="bounds-check"><input type="checkbox" checked={licensed} onChange={e=>confirm(e.target.checked)}/>
        مجوز خواندن با درایور محلی ECW را تأیید می‌کنم</label>}
      {allowManual&&<label className="bounds-check"><input type="checkbox" checked={manual} onChange={e=>setManual(e.target.checked)}/>
        محدودهٔ تصویر یا پوشه را دستی وارد می‌کنم</label>}
      {allowManual&&manual && <>
        <p>مرزهای تصویر را با طول و عرض جغرافیایی بر حسب درجهٔ اعشاری در WGS84 وارد کنید.</p>
        <div className="bounds-grid">
          {fields.map((label,i)=><label key={label}>{label}
            <input dir="ltr" required inputMode="decimal" value={bounds[i]} onChange={e=>{
              const next = [...bounds]; next[i] = e.target.value; setBounds(next);
            }}/>
          </label>)}
        </div>
      </>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions">
        <button className="primary" disabled={busy || !name}>{busy ? 'در حال بررسی…' : 'نمایش روی نقشه'}</button>
        {(current?.custom || current?.error) && <button className="secondary" type="button" disabled={busy}
          onClick={()=>void submit('reset')}><RotateCcw size={15}/> بازگشت به نقشهٔ ناسا</button>}
      </div>
    </form>
  </Dialog>;
}
