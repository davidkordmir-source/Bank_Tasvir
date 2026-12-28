import {useEffect, useRef, useState} from 'react';
import {Check, MapPin, RotateCcw} from 'lucide-react';
import {Dialog} from './Dialogs';
import {api, normalizeNumbers} from './model';
import './coordinates.css';

export type Coordinate = {
  lat:number;lon:number;format:'geo'|'utm'|'epsg';crs:string;decimal:string;dm:string;dms:string;utm:string|null;
};
type Format='auto'|Coordinate['format'];
const examples:[string,string][]=[
  ['اعشاری','35.5 N 51.25 E'],
  ['درجه و دقیقه','35°30.0′N 51°15.0′E'],
  ['درجه، دقیقه، ثانیه','35°30′00″N 51°15′00″E'],
  ['UTM','39N 500000 3900000'],
  ['EPSG','EPSG:32639 500000 3900000'],
];

export function Coordinates({close,go,previous}:{close:()=>void;go:(p:Coordinate)=>void;previous?:Coordinate}) {
  const [text,setText]=useState('');
  const [order,setOrder]=useState('auto');
  const [format,setFormat]=useState<Format>('auto');
  const [crs,setCrs]=useState('');
  const geographic=format==='geo'||format==='auto'||(format==='epsg'&&
    /^EPSG\s*[:：]\s*4326(?:$|[\s,،])/i.test(normalizeNumbers(crs.trim()||text.trim())));
  const [point,setPoint]=useState<Coordinate>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const request=useRef<AbortController|null>(null);
  const input=useRef<HTMLInputElement>(null);
  useEffect(()=>{
    input.current?.focus();
    return ()=>request.current?.abort();
  },[]);
  const reset=()=>{
    request.current?.abort();
    setBusy(false);setError('');setPoint(undefined);
  };
  const submit=async()=>{
    if (busy||!text.trim()) return;
    if (point) {go(point);return;}
    const c=new AbortController();
    request.current=c;
    setBusy(true);setError('');
    try {
      const result=await api<Coordinate>('coordinates',{text:text.trim(),order,format,crs:format==='epsg'?crs.trim():''},c.signal);
      if (!c.signal.aborted) setPoint(result);
    } catch (e) {if (!c.signal.aborted) setError((e as Error).message);}
    finally {if (!c.signal.aborted) setBusy(false);}
  };
  return <Dialog title="رفتن به مختصات" close={close}>
    <form className="coordinate-form" onSubmit={ev=>{ev.preventDefault();void submit();}} autoComplete="off">
      <label>مختصات ورودی
        <input ref={input} dir="ltr" maxLength={256} placeholder="35.5 N 51.25 E" value={text}
          spellCheck={false} autoCorrect="off" autoCapitalize="off" autoComplete="off" aria-invalid={!!error}
          onChange={ev=>{reset();setText(ev.target.value);}}/>
      </label>
      <div className="coordinate-fields">
        <label>قالب ورودی<select value={format} onChange={ev=>{reset();setFormat(ev.target.value as Format);setOrder('auto');}}>
          <option value="auto">تشخیص خودکار</option>
          <option value="geo">جغرافیایی WGS84</option>
          <option value="utm">UTM</option>
          <option value="epsg">کد EPSG</option>
        </select></label>
        {format==='epsg'&&<label>سامانهٔ مبدأ<input dir="ltr" maxLength={16} placeholder="EPSG:32639"
          value={crs} onChange={ev=>{reset();setCrs(ev.target.value);}}/></label>}
        {format==='utm'&&<span>شمارهٔ زون و نیمکره، سپس شرقی و شمالی به متر</span>}
        {geographic&&<label>ترتیب جغرافیایی<select value={order} onChange={ev=>{reset();setOrder(ev.target.value);}}>
            <option value="auto">از روی جهت‌ها</option>
            <option value="latlon">عرض، سپس طول</option>
            <option value="lonlat">طول، سپس عرض</option>
          </select></label>}
      </div>
      {geographic&&<p>اگر دو عدد بدون جهت وارد می‌کنید، ترتیب جغرافیایی را مشخص کنید. رقم فارسی و لاتین پذیرفته می‌شود.</p>}
      {format==='epsg'&&!geographic&&<p>مختصات را به ترتیب <bdi dir="ltr">X, Y</bdi> در سامانهٔ مبدأ وارد کنید.</p>}
      {!point&&<details>
        <summary>نمونه‌های ورودی</summary>
        {examples.map(([label,example])=><button type="button" key={label} onClick={()=>{
          reset();setFormat('auto');setOrder('auto');setCrs('');setText(example);input.current?.focus();
        }}><span>{label}</span><bdi dir="ltr">{example}</bdi></button>)}
      </details>}
      {error&&<p role="alert" className="error">{error}</p>}
      {point&&<div className="coordinate-result" role="status">
        <h3><Check size={16}/>مختصات تبدیل‌شده <bdi dir="ltr">{point.crs} → WGS84</bdi></h3>
        {[['اعشاری',point.decimal],['درجه و دقیقه',point.dm],['درجه، دقیقه، ثانیه',point.dms],['UTM',point.utm]].map(([label,v])=>
          <div key={label}><span>{label}</span><bdi dir="ltr">{v??'خارج از محدودهٔ UTM'}</bdi></div>)}
      </div>}
      <div className="coordinate-actions">
        <button type="submit" className="primary" disabled={busy||!text.trim()}>
          <MapPin size={17}/>{busy?'در حال بررسی…':point?'نمایش روی نقشه':'بررسی مختصات'}
        </button>
        <button className="secondary" type="button" onClick={()=>{reset();setText('');setCrs('');input.current?.focus();}}>
          <RotateCcw size={15}/>پاک کردن</button>
      </div>
      {previous&&<button type="button" className="coordinate-last" onClick={()=>{
        reset();setFormat('auto');setOrder('auto');setText(previous.decimal);setPoint(previous);
      }}>نشان موقت روی نقشه <bdi dir="ltr">{previous.decimal}</bdi></button>}
      <small>نشان موقت است و به کاتالوگ یا فایل‌های شما اضافه نمی‌شود.</small>
    </form>
  </Dialog>;
}
