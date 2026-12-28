import {useEffect, useRef, useState} from 'react';
import {DatabaseBackup, FolderOpen, ListPlus, Pause, Play, RotateCcw, Square, Trash2} from 'lucide-react';
import {api, num, size} from './model';

const phases={queued:'در انتظار',running:'در حال اجرا',paused:'متوقف',cancelled:'لغو شد',done:'پایان',failed:'ناموفق'};
type Job={id:number;phase:keyof typeof phases;formula:string;format:'tif'|'json';total:number;done:number;
  failed:number;progress:number;current:string;error:string;output:string};
type Jobs={directory:string;jobs:Job[];error:string};
const scanning={idle:'آماده',listing:'در حال شناسایی فایل‌ها',indexing:'در حال نمایه‌سازی',paused:'قطع شده',
  offline:'خارج از دسترس',done:'تکمیل شد',interrupted:'در انتظار ادامه'};
type Scan={id:number;path:string;phase:keyof typeof scanning;total:number;completed:number;skipped:number;resumed:boolean;enabled:boolean};
type Backup={id:string;name:string;date:string;size:number};
type State={directory:string;backups:Backup[];pending:string|null;invalid:number;scans:Scan[];
  job:{phase:string;action:string;message:string;progress:number}};

function usePoll<T>(path:string,active:boolean,payload?:object) {
  const [data,setData]=useState<T>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [revision,reload]=useState(0);
  const lock=useRef(false);
  const sequence=useRef(0);
  useEffect(()=>{
    if (!active||busy) return;
    const c=new AbortController();
    const version=sequence.current;
    let timer:number;
    const poll=async()=>{
      try {
        const value=await api<T>(path,payload,c.signal);
        if (!c.signal.aborted&&version===sequence.current) {setData(value);setError('');}
      } catch (e) {if (!c.signal.aborted) setError((e as Error).message);}
      if (!c.signal.aborted) timer=window.setTimeout(poll,1600);
    };
    void poll();
    return ()=>{clearTimeout(timer);c.abort();};
  },[active,busy,revision,path]);
  const send=async(body:object,endpoint=path)=>{
    if (lock.current) throw Error('یک درخواست در حال اجرا است.');
    lock.current=true;
    sequence.current++;setBusy(true);
    try {
      const result=await api<T>(endpoint,body);
      if (payload) setData(result);
      reload(n=>n+1);
    } finally {lock.current=false;setBusy(false);}
  };
  return {data,error,send,busy};
}
const pending=(j:Job)=>['queued','running','paused'].includes(j.phase);
export function useQueue(active:boolean) {
  const state=usePoll<Jobs>('batch',active,{action:'status'});
  return {...state,live:state.data?.jobs.filter(pending).length??0};
}

export function Queue({queue,create}:{queue:ReturnType<typeof useQueue>;create:()=>void}) {
  const {data,busy,send,live}=queue;
  const [failure,setFailure]=useState('');
  const run=async(action:string,id?:number)=>{
    if (action==='cancel'&&!confirm('ادامهٔ این پردازش لغو شود؟ خروجی‌های کامل‌شده باقی می‌مانند.')) return;
    setFailure('');
    try {await send({action,id});} catch(e) {setFailure((e as Error).message);}
  };
  const error=failure||queue.error||data?.error;
  return <div className="wb-scroll"><div className="wb-content">
    <div className="wb-row wb-wrap">
      <h2>صف پردازش محلی</h2><span className="spacer"/>
      {data?.jobs.some(j=>!pending(j))&&<button className="secondary" disabled={busy} onClick={()=>run('clear')}>
        <Trash2 size={16}/>پاک‌کردن سوابق پایان‌یافته</button>}
      <button className="primary" onClick={create}><ListPlus size={17}/>پردازش جدید</button>
    </div>
    <p>{num(live)} کار ناتمام. پاک‌کردن سوابق اثری روی فایل‌ها ندارد. پس از وقفه، پردازش از فایل ناتمام ادامه پیدا می‌کند.</p>
    <div className="wb-path" dir="ltr">{data?.directory}</div>
    {error&&<p role="alert" className="wb-error">{error}</p>}
    {data?.jobs.length===0&&<div className="wb-card wb-empty"><h3>صف خالی است</h3>
      <p>در ماشین‌حساب، یک تصویر، صفحهٔ آرشیو، میز کار یا مجموعهٔ هوشمند را وارد صف کنید.</p></div>}
    {data?.jobs.map(j=><section className="wb-card wb-job" key={j.id} data-phase={j.phase}>
      <div className="wb-row wb-wrap">
        <h3>کار {num(j.id)}</h3><span className="wb-chip">{phases[j.phase]}</span>
        <span>{j.format==='tif'?'GeoTIFF':'JSON'}</span><code dir="ltr">{j.formula}</code><span className="spacer"/>
        {pending(j)&&<>
          {j.phase==='paused'?<button className="secondary" disabled={busy} onClick={()=>run('resume',j.id)}><Play size={16}/>ادامه</button>
          :<button className="secondary" disabled={busy} onClick={()=>run('pause',j.id)}><Pause size={16}/>مکث</button>}
          <button className="plain" disabled={busy} onClick={()=>run('cancel',j.id)}><Square size={15}/>لغو کار</button>
        </>}
      </div>
      <progress max={100} value={j.progress} aria-label="پیشرفت پردازش"/>
      <div className="wb-row wb-wrap">
        <strong>{num(j.progress)}٪</strong><span>موفق {num(j.done)} از {num(j.total)}</span>
        <span className={j.failed?'wb-warning':''}>ناموفق {num(j.failed)}</span>
        {j.current&&<bdi className="wb-elide">{j.current}</bdi>}
      </div>
      <div dir="ltr" className="wb-path">{j.output}</div>
      {j.error&&<p className="wb-warning">{j.error}</p>}
    </section>)}
  </div></div>;
}

export function Maintenance({sources,refresh}:{sources:()=>void;refresh:()=>void}) {
  const {data,busy,send,error}=usePoll<State>('maintenance',true);
  const [name,setName]=useState(''),[failure,setFailure]=useState('');
  const job=data?.job;
  const working=busy||job?.phase==='running';
  const request=async(body:object,source=false)=>{
    setFailure('');
    try {
      await send(body,source?'sources':'maintenance');
      if (source) refresh();
      if ('action' in body && body.action==='backup') setName('');
    } catch (e) {setFailure((e as Error).message);}
  };
  const restore=(b:Backup)=>{
    if (confirm('بازیابی «'+(b.name||b.date)+'» را تأیید می‌کنید؟ در اجرای بعدی برنامه، پس از تهیهٔ پشتیبان ایمنی، کاتالوگ فعلی جایگزین و پوشه‌ها قطع می‌شوند. تصاویر اصلی تغییری نمی‌کنند.'))
      void request({action:'restore',id:b.id,confirm:true});
  };
  return <div className="wb-scroll"><div className="wb-content">
    <div className="wb-row wb-wrap"><h2>پشتیبان و بازیابی کاتالوگ</h2><span className="spacer"/>
      <button className="secondary" onClick={sources}><FolderOpen size={16}/>مدیریت پوشه‌ها</button></div>
    <p>پشتیبان محلی شامل نمایه، منطقه‌ها، یادداشت‌ها و چیدمان‌هاست. تصاویر اصلی، نقشهٔ پایه و صف پردازش جدا هستند. برای بازیابی، فایل .btcatalog را در مسیر زیر قرار دهید.</p>
    {(failure||error)&&<p role="alert" className="wb-error">{failure||error}</p>}
    <section className="wb-card">
      <form className="wb-row wb-wrap" onSubmit={ev=>{ev.preventDefault();if (!working) void request({action:'backup',name:name.trim()});}}>
        <input aria-label="نام پشتیبان" placeholder="نام پشتیبان (اختیاری)" value={name} onChange={ev=>setName(ev.target.value)} maxLength={100}/>
        <button className="primary" disabled={working||!data}><DatabaseBackup size={17}/>ساخت پشتیبان</button>
      </form>
      <div dir="ltr" className="wb-path">{data?.directory}</div>
      {job&&job.phase!=='idle'&&<div role="status" className="wb-row wb-wrap">
        <span className={job.phase==='error'?'wb-warning':''}>{job.message}</span>
        {job.phase==='running'&&<><strong>{num(job.progress)}٪</strong><span className="spacer"/>
          <button className="secondary" disabled={busy} onClick={()=>request({action:'cancel'})}>توقف</button>
          <progress max={100} value={job.progress} aria-label="پیشرفت پشتیبان"/></>}
      </div>}
      {data?.pending&&<div className="wb-row wb-wrap wb-pending">
        <div><h3>بازیابی در راه‌اندازی بعدی</h3>
          <bdi>{data.backups.find(b=>b.id===data.pending)?.name||data.pending}</bdi>
          <p>برنامه و سرویس محلی را ببندید و دوباره اجرا کنید. بارگذاری مجدد صفحه کافی نیست.</p></div>
        <span className="spacer"/><button className="secondary" disabled={working} onClick={()=>request({action:'undo'})}>لغو بازیابی</button>
      </div>}
      {!!data?.invalid&&<p className="wb-warning">{num(data.invalid)} پشتیبان نامعتبر کنار گذاشته شد.</p>}
      {data?.backups.map(b=><div className="wb-row wb-wrap wb-backup" key={b.id}>
        <bdi>{b.name||'بدون نام'}</bdi><span className="spacer"/>
        <span dir="ltr">{b.date.replace('T',' ')}</span><span>{size(b.size)}</span>
        <button className="secondary" disabled={working||!!data.pending} onClick={()=>restore(b)}><RotateCcw size={15}/>بازیابی</button>
      </div>)}
      {data?.backups.length===0&&<p>هنوز پشتیبانی ذخیره نشده است.</p>}
    </section>
    <h2>پوشه‌ها و ادامهٔ نمایه‌سازی</h2>
    <p>نمایه‌سازی وقفه‌دار از آخرین مرحلهٔ ثبت‌شده ادامه می‌یابد. قطع پوشه، تصاویر آن را تا اتصال دوباره از نتایج پنهان می‌کند.</p>
    {data?.scans.map(r=><section className="wb-card wb-scan" key={r.id} data-phase={r.phase}>
      <div className="wb-row wb-wrap">
        <span className="wb-chip">{scanning[r.phase]}</span>
        {r.resumed&&<strong>ادامه از وقفه</strong>}
        <span className="spacer"/>
        <button className="secondary" disabled={working} onClick={()=>{
          if (!r.enabled||confirm('پوشه قطع و تصاویر آن تا اتصال مجدد پنهان شوند؟'))
            void request({id:r.id,enabled:!r.enabled},true);
        }}>{r.enabled?'قطع پوشه':'اتصال دوباره'}</button>
      </div>
      <div className="wb-path" dir="ltr">{r.path}</div>
      {r.phase!=='listing'&&<><progress max={Math.max(r.total,1)} value={r.completed} aria-label="پیشرفت نمایه‌سازی"/>
        <p>{num(r.completed)} از {num(r.total)} فایل · {num(r.skipped)} مورد رد شده</p></>}
    </section>)}
    {data?.scans.length===0&&<p>هنوز پوشه‌ای متصل نیست.</p>}
  </div></div>;
}
