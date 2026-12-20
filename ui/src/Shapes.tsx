import {useEffect, useState} from 'react';
import {FilePlus2, Focus, Scan, Trash2, X} from 'lucide-react';
import L from 'leaflet';
import {api, num} from './model';
import {Categories, CreateDistricts, Names} from './Districts';
import type {Project} from './Analysis';

type Layer = Names & {key?: string; geometry: GeoJSON.Geometry; count:number; crs:string};
type Overlay = Layer & {name:string; visible:boolean; layer:L.GeoJSON; color:string};
const colors = ['#ffab40','#ed74ff','#81ffe4','#fff06d','#9bb8ff','#ff7793'];

function encode(file: File) {
  return new Promise<{name:string;data:string}>((resolve,reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('خواندن فایل ممکن نشد.'));
    reader.onload = () => resolve({name:file.name, data:String(reader.result).split(',')[1]});
    reader.readAsDataURL(file);
  });
}

export function Shapes({map, useArea, picking, categories}: {
  categories:Categories;
  map: React.RefObject<L.Map|null>; useArea: (project:Project) => void; picking:boolean;
}) {
  const [saving,setSaving] = useState<Overlay>();
  const [open,setOpen] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [overlays,setOverlays] = useState<Overlay[]>([]);
  useEffect(() => {
    if (!open || !map.current) return;
    const current = map.current;
    const hide = () => setOpen(false);
    current.on('click',hide);
    return () => {current.off('click',hide);};
  }, [map,open]);

  function zoom(layer:L.GeoJSON) {
    map.current?.fitBounds(layer.getBounds(),{padding:[50,50],maxZoom:14,animate:false});
  }

  async function load(files:File[]) {
    if (!files.length) return;
    setBusy(true);
    setError('');
    try {
      if (files.length > 5 || files.reduce((n,f) => n+f.size,0) > 8*1024*1024)
        throw new Error('حداکثر پنج فایل با حجم کل ۸ مگابایت انتخاب کنید.');
      const data = await api<Layer>('shape', await Promise.all(files.map(encode)));
      const color = colors.find(c => !overlays.some(o => o.color === c))!;
      const style = {color,weight:3,fillOpacity:.2,interactive:false};
      const layer = L.geoJSON(data.geometry, {interactive:false,style,
        pointToLayer:(_,p) => L.circleMarker(p,{...style,radius:5,fillOpacity:.96,color:'#0f2538',fillColor:color,weight:2})});
      const name = (files.find(f => /\.shp$/i.test(f.name)) || files[0]).name;
      if (!map.current || !layer.getBounds().isValid()) throw new Error('محدودهٔ لایه معتبر نیست.');
      layer.addTo(map.current);
      setOverlays(current => [...current,{...data,layer,color,name,visible:true}]);
      zoom(layer);
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }

  function toggle(item:Overlay) {
    if (item.visible) item.layer.remove();
    else item.layer.addTo(map.current!);
    setOverlays(old => old.map(o => o === item ? {...o,visible:!o.visible} : o));
  }

  return <div className="shape-control">
    <button className="shape-button" disabled={picking} aria-expanded={open} onClick={() => setOpen(!open)}>
      <FilePlus2 size={16}/> افزودن شیپ‌فایل {overlays.length ? ' ('+num(overlays.length)+')' : ''}
    </button>
    {open && <div className="shape-panel" role="region" aria-label="لایه‌های شیپ‌فایل">
      <div className="shape-heading"><b>لایه‌های محلی</b>
        <button aria-label="بستن لایه‌ها" onClick={() => setOpen(false)}><X size={17}/></button></div>
      <p>یک ZIP یا فایل‌های هم‌نام <bdi dir="ltr">.shp .shx .dbf .prj</bdi> را هم‌زمان انتخاب کنید. <bdi>.cpg</bdi> اختیاری است. حداکثر ۸ مگابایت.</p>
      {overlays.length < colors.length ?
        <label className="shape-input">
          {busy ? 'خواندن لایه…' : 'انتخاب فایل‌ها یا ZIP'}
          <input aria-label="فایل‌های شیپ" type="file" multiple accept=".zip,.shp,.shx,.dbf,.prj,.cpg" disabled={busy}
            onChange={e => {void load(Array.from(e.target.files || [])); e.target.value='';}}/>
        </label> : <p>برای افزودن لایهٔ جدید یکی از شش لایه را حذف کنید.</p>}
      {error && <p role="alert">{error}</p>}
      {overlays.map(o => <div key={o.color} className="shape-row">
        <label><input type="checkbox" checked={o.visible} onChange={() => toggle(o)}/>
          <bdi style={{color:o.color}}>{o.name}</bdi></label>
        <small>{num(o.count)} عارضه • <bdi>{o.crs}</bdi></small>
        <div>
          <button title="زوم به گسترهٔ لایه" onClick={() => {zoom(o.layer);setOpen(false);}}><Focus size={15}/> گستره</button>
          {o.key && <button onClick={() => {useArea({key:o.key!,geometry:o.geometry});setOpen(false);}}>
            <Scan size={15}/> محدودهٔ تحلیل</button>}
          <button title="حذف لایه از نقشه" onClick={() => {
            o.layer.remove(); setOverlays(current => current.filter(item => item !== o));
          }}><Trash2 size={15}/></button>
        </div>
        {o.key && <button className="create-districts" onClick={()=>setSaving(o)}>ساخت دسته از شیپ‌فایل</button>}
      </div>)}
    </div>}
    {saving && <CreateDistricts layer={saving} categories={categories} close={()=>{setSaving(undefined);setOpen(false);}}/>}
  </div>;
}
