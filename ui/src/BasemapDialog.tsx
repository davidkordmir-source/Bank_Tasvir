import {useState} from 'react';
import {FolderOpen, Image, RotateCcw} from 'lucide-react';
import {Dialog} from './Dialogs';
import {api, Bounds, normalizeNumbers} from './model';

export type Basemap = {
  key:string; name:string; kind:string; bounds:Bounds;
  custom:boolean; error:string; available:boolean; attribution:string;
};

const fields = ['غرب', 'جنوب', 'شرق', 'شمال'];

export function BasemapDialog({current,windows,close,apply}:{
  current?: Basemap; windows:boolean; close:()=>void; apply:(base:Basemap)=>void;
}) {
  const [path,setPath] = useState('');
  const [manual,setManual] = useState(false);
  const [bounds,setBounds] = useState(['','','','']);
  const [error,setError] = useState(current?.error || '');
  const [busy,setBusy] = useState(false);

  async function submit(action: 'choose'|'set'|'reset') {
    setBusy(true);
    setError('');
    try {
      if (action === 'choose') {
        const picked = await api<{path:string}>('basemap/choose',{});
        if (picked.path) setPath(picked.path);
        return;
      }
      const filename = action === 'reset' ? '' : path.trim().replace(/^"|"$/g,'');
      if (action === 'set' && !filename) throw new Error('مسیر کامل فایل را وارد کنید.');
      const limits = action === 'set' && manual ? bounds.map(v => Number(normalizeNumbers(v.trim()))) : undefined;
      if (limits) {
        const [w,s,e,n] = limits;
        if (bounds.some(v => !v.trim()) || !limits.every(Number.isFinite)
          || w < -180 || e > 180 || s < -90 || n > 90 || w >= e || s >= n)
          throw new Error('مختصات را به درجه وارد کنید. غرب باید از شرق و جنوب از شمال کوچک‌تر باشد.');
      }
      const selected = await api<Basemap>('basemap', {path:filename, bounds:limits});
      if (!selected.available) throw new Error(selected.error || 'نقشهٔ پایه در دسترس نیست.');
      apply(selected);
      close();
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }

  return <Dialog title="نقشهٔ پایهٔ محلی" close={close}>
    {current && <div className="source-summary">
      <Image size={20}/><span>نقشهٔ فعلی<bdi dir="auto">{current.name}</bdi></span>
    </div>}
    <form onSubmit={e=>{e.preventDefault(); void submit('set');}}>
      <label htmlFor="basemap-path">مسیر فایل روی این دستگاه</label>
      <div className="input-row">
        <input id="basemap-path" value={path} onChange={e=>setPath(e.target.value)}
          dir="ltr" spellCheck={false} required placeholder={windows ? 'D:\\Maps\\satellite.tif' : '/maps/satellite.tif'}/>
        {windows && <button className="secondary" type="button" disabled={busy} onClick={()=>void submit('choose')}>
          <FolderOpen size={16}/> انتخاب
        </button>}
      </div>
      <p>تصویر زمین‌مرجع، فایل دارای مختصات جانبی یا نقشهٔ کاشی‌شدهٔ محلی را انتخاب کنید. فایل اصلی در جای خود می‌ماند.</p>
      <div className="file-formats" dir="ltr">GeoTIFF · COG · JPEG · PNG · WebP · JPEG 2000 · MBTiles</div>
      <label className="bounds-check"><input type="checkbox" checked={manual} onChange={e=>setManual(e.target.checked)}/>
        تصویر مختصات ندارد، محدوده را وارد می‌کنم</label>
      {manual && <>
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
        <button className="primary" disabled={busy || !path.trim()}>{busy ? 'در حال بررسی…' : 'نمایش روی نقشه'}</button>
        {(current?.custom || current?.error) && <button className="secondary" type="button" disabled={busy}
          onClick={()=>void submit('reset')}><RotateCcw size={15}/> بازگشت به نقشهٔ ناسا</button>}
      </div>
    </form>
  </Dialog>;
}
