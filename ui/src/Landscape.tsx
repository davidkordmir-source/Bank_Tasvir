import {useState} from 'react';
import {Leaf} from 'lucide-react';
import {Dialog} from './Dialogs';
import {api, num, Photo} from './model';

type Result = {labels:string[], shares:number[][], dates:string[], samples:number, valid:number,
  changed:number|null, warnings:string[], transitions:{from:string;to:string;percent:number}[]};
const colors = ['#4fa5d8','#54b896','#d6a666','#97a2b4'];

export function Landscape({board}:{board:(Photo & {available:boolean})[]}) {
  const [open,setOpen] = useState(false);
  const [a,setA] = useState('');
  const [b,setB] = useState('');
  const [busy,setBusy] = useState(false);
  const [result,setResult] = useState<Result>();
  const [error,setError] = useState('');
  const scenes = board.filter(p=>p.available && !p.manual && !p.error && !!p.crs);
  async function run() {
    setResult(undefined); setError(''); setBusy(true);
    try {
      setResult(await api<Result>('landscape',{ids:b?[Number(a),Number(b)]:[Number(a)]}));
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  const select = (value:string,change:(v:string)=>void,optional:boolean)=>
    <label style={{display:'grid',gap:6,marginBlock:12}}>{optional?'برداشت دوم':'برداشت اول'}
      <select style={{maxWidth:'100%'}} disabled={busy} value={value} onChange={e=>{
        change(e.target.value);setResult(undefined);setError('');
      }}>
        <option value="">{optional?'فقط طبقه‌بندی':'تصویر روی میز را انتخاب کنید'}</option>
        {scenes.map(s=><option key={s.id} value={s.id}>{s.acquired||'بدون تاریخ'} · {s.name}</option>)}
      </select></label>;
  return <>
    <button className="secondary" title="پوشش زمین" onClick={()=>setOpen(true)}><Leaf size={16}/>پوشش زمین</button>
    {open && <Dialog title="پوشش زمین و تفاوت فصلی" close={()=>setOpen(false)}>
      <p>بازتاب سطحی چندطیفی و ماسک کیفیت در یک GeoTIFF لازم است. دو تصویر باید شبکه و سنجندهٔ یکسان داشته باشند.</p>
      {select(a,setA,false)}{select(b,setB,true)}
      <button disabled={busy||!a||a===b} onClick={run}>{busy?'در حال نمونه‌برداری…':'تحلیل پهنه'}</button>
      {error && <p role="alert">{error}</p>}
      {result && <section aria-label="سهم پوشش زمین">
        <p>{num(result.valid)} از {num(result.samples)} نمونهٔ معتبر مشترک</p>
        {result.shares.map((values,i)=><div key={i}>
          <strong>{result.dates[i]}</strong>
          <div style={{display:'flex',height:13,borderRadius:6,overflow:'hidden',marginBlock:8}}>
            {values.map((v,k)=><span key={k} style={{width:v+'%',background:colors[k]}}/>)}
          </div>
          {values.map((v,k)=><span key={k} style={{display:'inline-block',marginInlineEnd:15}}>
            <span style={{color:colors[k]}}>●</span> {result.labels[k]} {num(v)}٪</span>)}
        </div>)}
        {result.changed!=null && <p>تفاوت بین رده‌های معین در {num(result.changed)}٪ از نمونه‌های معتبر مشترک</p>}
        {result.transitions.map(t=><div key={t.from+t.to}>{t.from} به {t.to} · {num(t.percent)}٪</div>)}
        {result.warnings.map(w=><p key={w}>{w}</p>)}
      </section>}
    </Dialog>}
  </>;
}
