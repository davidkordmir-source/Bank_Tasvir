import {MouseEvent, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {ArrowUpLeft, Download, Eye, EyeOff, FileText, X} from 'lucide-react';
import {api, Photo} from './model';
import {Dialog} from './Dialogs';

type Action = 'report'|'hide'|'restore';
type Point = {x:number;y:number};
export type ArchiveRequest = {photo:Photo; action:Action|Point};
export type ArchiveAction = (request:ArchiveRequest)=>void;
type Report = {
  id:number; name:string; stage:string; code:string; reason:string; advice:string;
  checked_at:string; modified_at:string; diagnostics:Record<string,unknown>;
};

export function archiveMenu(event:MouseEvent,photo:Photo,archive:ArchiveAction) {
  if (photo.sample !== null) return;
  event.preventDefault();
  const box = event.currentTarget.getBoundingClientRect();
  const point = event.clientX || event.clientY ? {x:event.clientX,y:event.clientY} :
    {x:box.right-12,y:box.top+12};
  archive({photo,action:point});
}

function FileMenu({photo,point,windows,choose,close}:{
  photo:Photo; point:Point; windows:boolean; choose:(action:Action)=>void; close:()=>void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  useLayoutEffect(()=>{
    const el = ref.current!;
    const place = ()=>{
      el.style.left = Math.max(8,Math.min(point.x-el.offsetWidth,innerWidth-el.offsetWidth-8))+'px';
      el.style.top = Math.max(8,Math.min(point.y,innerHeight-el.offsetHeight-8))+'px';
    };
    el.showModal();
    const observer = new ResizeObserver(place);
    observer.observe(el);
    window.addEventListener('resize',place);
    place();
    return ()=>{window.removeEventListener('resize',place);observer.disconnect();el.close();};
  },[point]);
  async function reveal() {
    setBusy(true);
    try {
      await api('reveal',{id:photo.id});
      if (ref.current?.open) close();
    } catch (e) {setError((e as Error).message);setBusy(false);}
  }
  return <dialog ref={ref} className="archive-menu" aria-label="گزینه‌های تصویر"
    onCancel={e=>{e.preventDefault();close();}} onClick={e=>{if(e.target===e.currentTarget) close();}}>
    <div>
      <header><b dir="auto" title={photo.name}>{photo.name}</b>
        <button className="plain" aria-label="بستن" onClick={close}><X size={16}/></button></header>
      {!photo.hidden && <button className="reveal-file" disabled={!windows || busy} onClick={reveal}>
        <ArrowUpLeft size={17}/>نمایش در پوشه{!windows && ' · فقط ویندوز'}</button>}
      <button disabled={busy} onClick={()=>choose('report')}><FileText size={17}/>گزارش بررسی تصویر</button>
      {photo.hidden
        ? <button onClick={()=>choose('restore')}><Eye size={17}/>بازگردانی به آرشیو</button>
        : <button disabled={busy} onClick={()=>choose('hide')}><EyeOff size={17}/>پنهان کردن از آرشیو</button>}
      {error && <p role="alert">{error}</p>}
    </div>
  </dialog>;
}

// Export only the diagnostics DTO. The gallery object contains private paths.
function download({id,name,stage,code,reason,advice,checked_at,modified_at,diagnostics}:Report,includeName:boolean) {
  const contents = JSON.stringify({id,...(includeName && {name}),stage,code,reason,advice,checked_at,modified_at,diagnostics},null,2);
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob([contents],{type:'application/json;charset=utf-8'}));
  link.href = url;
  link.download = 'BankTasvir-report-'+id+'.json';
  link.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export function ArchiveDialog({request,windows,close,changed}:{
  request:ArchiveRequest; windows:boolean; close:()=>void; changed:(id:number,hidden:boolean)=>void;
}) {
  const {photo} = request;
  const [action,choose] = useState(request.action);
  const [report,setReport] = useState<Report>();
  const [includeName,setIncludeName] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  useEffect(()=>{
    if (action!=='report') return;
    const c = new AbortController();
    api<Report>('archive',{action,id:photo.id},c.signal).then(setReport)
      .catch(e=>{if(!c.signal.aborted) setError(e.message);});
    return ()=>c.abort();
  },[action,photo.id]);
  if (typeof action==='object') return <FileMenu photo={photo} point={action} windows={windows} choose={choose} close={close}/>;
  const hide = action==='hide';
  async function confirm() {
    setBusy(true);
    try {
      await api('archive',{action,id:photo.id,...(hide && {confirmed:true})});
      changed(photo.id,hide);
    } catch(e) {setError((e as Error).message);setBusy(false);}
  }
  return <Dialog title={action==='report'?'گزارش بررسی تصویر':hide?'پنهان کردن از آرشیو':'بازگردانی به آرشیو'}
    close={()=>{if (!busy) close();}}>
    <h3 className="archive-name" dir="auto">{report?.name || photo.name}</h3>
    {error && <p className="error" role="alert">{error}</p>}
    {action==='report' ? report ? <div className="archive-report">
      <p>{report.reason}</p>
      <dl>
        <dt>مرحله</dt><dd>{report.stage}</dd>
        <dt>کد وضعیت</dt><dd dir="ltr">{report.code}</dd>
        <dt>زمان بررسی</dt><dd dir="ltr">{report.checked_at || '—'}</dd>
        <dt>تغییر فایل</dt><dd dir="ltr">{report.modified_at || '—'}</dd>
      </dl>
      {report.advice && <p className="archive-advice">{report.advice}</p>}
      <details><summary>جزئیات فنی</summary><pre dir="ltr">{JSON.stringify(report.diagnostics,null,2)}</pre></details>
      <label className="bounds-check"><input type="checkbox" checked={includeName}
        onChange={e=>setIncludeName(e.target.checked)}/>نام تصویر در خروجی درج شود</label>
      <p>گزارش بدون مسیر فایل ذخیره می‌شود. پیش از اشتراک‌گذاری، جزئیات فنی را بررسی کنید.</p>
      <button className="primary full" onClick={()=>download(report,includeName)}><Download size={17}/>ذخیرهٔ گزارش JSON</button>
    </div> : !error && <p role="status">در حال دریافت گزارش…</p> : <>
      <p className="file-path" dir="ltr">{photo.path}</p>
      {hide ? <>
        <p>این تصویر از نتایج و نقشه کنار می‌رود و پس از بررسی دوبارهٔ پوشه هم پنهان می‌ماند. برای بازگردانی، «پنهان‌شده‌ها» را باز کنید.</p>
        <p>فایل اصلی روی دیسک باقی می‌ماند. انتقال فایل به سطل بازیافت فقط در برنامهٔ دسکتاپ ویندوز امکان‌پذیر است.</p>
      </> : <p>این تصویر دوباره در آرشیو دیده می‌شود. فایل اصلی تغییر نمی‌کند.</p>}
      <div className="actions">
        <button className="secondary" disabled={busy} onClick={close}>انصراف</button>
        <button className="primary" disabled={busy} onClick={confirm}>
          {hide ? <><EyeOff size={17}/>فقط پنهان شود</> : <><Eye size={17}/>بازگردانی تصویر</>}</button>
      </div>
    </>}
  </Dialog>;
}
