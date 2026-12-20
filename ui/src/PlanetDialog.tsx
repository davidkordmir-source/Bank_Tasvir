import {useState} from 'react';
import {FolderOpen} from 'lucide-react';
import {Dialog} from './Dialogs';
import {api, num, size} from './model';
import type {Planet} from './planet';

export function PlanetDialog({current,problem,windows,close}:{
  current?:Planet; problem:string; windows:boolean; close:()=>void;
}) {
  const [path,setPath]=useState(current?.path || '');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState(problem);
  async function select(pick:boolean, clear=false) {
    setError('');setBusy(true);
    try {
      if(pick) {
        const file=await api<{path:string}>('planet/choose',{});
        if(file.path) setPath(file.path);
      } else {
        await api('planet',{path:clear?'':path.trim().replace(/^"|"$/g,'')});
        window.dispatchEvent(new Event('planet-change'));
        close();
      }
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <Dialog title="جزئیات شهری جهان" close={close}>
    {current ? <div className="planet-info">
      <b>{current.full?'نقشهٔ جهان فعال است':'پوشش محدود • برش محلی'}</b>
      <p>Protomaps {current.version} • {size(current.size)} • زوم منبع {num(current.min)} تا {num(current.max)}</p>
      <bdi dir="ltr">{current.path}</bdi>
    </div> : <p>جزئیات شهری جهانی فعال نیست. در حالت سبک فقط بسته‌های محلی نصب‌شده را می‌بینید.</p>}
    <p>برای خیابان‌ها، ساختمان‌ها و نام‌ها، یک آرشیو برداری <bdi>Protomaps Basemap v4</bdi> را روی یک درایو محلی مانند NTFS نگه دارید. وضوح و کامل بودن داده در هر منطقه فرق می‌کند.</p>
    <details className="planet-download" open={!current}>
      <summary>دریافت اختیاری فایل جهانی</summary>
      <p>نسخهٔ ۱۱ اوت ۲۰۲۶ حدود ۱۲۸ گیگابایت دودویی است. دست‌کم ۱۳۰ گیگابایت دودویی فضای آزاد در مقصد در نظر بگیرید. فایل را بدون استخراج نگه دارید.</p>
      <a target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer"
        href="https://maps.protomaps.com/builds">باز کردن فهرست رسمی دانلودها در اینترنت ↗</a>
      <p>فایل <bdi>20260811.pmtiles</bdi> یا یک نسخهٔ کامل سری ۴ با زوم ۰ تا ۱۵ را دریافت کنید. حجم نسخه‌های جدیدتر را پیش از دانلود بررسی کنید.</p>
    </details>
    <form onSubmit={e=>{e.preventDefault();void select(false);}}>
      <label htmlFor="planet-file">فایل موجود روی این دستگاه</label>
      <div className="input-row">
        <input id="planet-file" value={path} onChange={e=>setPath(e.target.value)} dir="ltr"
          placeholder={'D:\\Maps\\20260811.pmtiles'}/>
        {windows && <button className="secondary" type="button" disabled={busy} onClick={()=>void select(true)}>
          <FolderOpen size={17}/>انتخاب</button>}
      </div>
      <p>فقط مسیر روی همین دستگاه ذخیره می‌شود. برنامه فایل را کپی نمی‌کند و مختصات را به اینترنت نمی‌فرستد. پس از فعال‌سازی روی محدوده زوم کنید.</p>
      {error && <p role="alert" className="error">{error}</p>}
      <div className="actions">
        <button className="primary" disabled={busy||!path.trim()}>{busy?'در حال بررسی…':'فعال‌سازی نقشه'}</button>
        {(current||problem) && <button type="button" className="secondary" disabled={busy}
          onClick={()=>void select(false,true)}>بازگشت به حالت سبک</button>}
      </div>
    </form>
    <small dir="ltr">Protomaps · © OpenStreetMap contributors · Natural Earth</small>
  </Dialog>;
}
