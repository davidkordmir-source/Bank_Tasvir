import {RefObject, useEffect, useLayoutEffect, useRef, useState} from 'react';
import {ArrowDown, ArrowUp, Check, ChevronLeft, ChevronRight, Download, FileUp, FileCheck2, FolderOpen,
  History, Images, Layers3, Link2, Plus, RefreshCw, RotateCcw, Save, Search, X} from 'lucide-react';
import {api, num, Photo, size} from './model';
import {Cartography, Layer, MapSettings, ProjectMap} from './Cartography';
import type {ResolutionRecipe} from './Resolution';
import type {OrthoRecipe} from './Orthophoto';
import type {BatchRecipe} from './Calculator';
import './projects.css';

export type Recipe={tool:'resolution';settings:ResolutionRecipe}|{tool:'ortho';settings:OrthoRecipe}|
  {tool:'batch';settings:BatchRecipe};
type MapRecipe=MapSettings & {layers:Omit<Layer,'id'|'label'|'group'>[]};
type Item={key?:string;stamp?:string;name:string;image:number|null;mappable:boolean;size:number;note:string;
  marks:{x:number;y:number;text:string}[];layer:Omit<Layer,'id'>|null;state?:string;status?:string;sha256?:string;
  relative?:string;current_name?:string};
type FileRef={name:string;sha256:string|null;relative?:string};
type Output={key?:string;run?:string;title:string;version:string;files:FileRef[];finished:string;inputs?:(string|null)[];description?:string};
type Draft={id?:string;revision?:number;title:string;note:string;items:Item[];outputs:Output[];settings:MapSettings};
type Summary={id:string;title:string;modified:string;images:number;outputs:number;revision:number};
type Run={id:string;title:string;version:string;phase:string;status:string;label:string;finished:string};
type Detail=Run & {text:string;inputs:FileRef[];outputs:FileRef[];description:string;reusable:boolean;parents:{id:string;label:string}[]};
type HistoryData={runs:Run[];before?:number};
type Review={ticket:string;preview?:Draft;matches?:{key:string;previous:string;image:number;name:string;sha256:string}[]};
type Choices={items:Item[];board:Item[];collections:{name:string;id:number}[];pages:number;page:number};
type Props={page:string;show:(page:'projects'|'processing')=>void;dirty:RefObject<boolean>;
  reuse:(value:Recipe)=>void;open:(photo:Photo)=>void};
const blank=():Draft=>({title:'',note:'',settings:{width:1600,format:'tif',crs:'EPSG:4326',bounds:null},items:[],outputs:[]});
const stamp=(time:string)=>new Date(time).toLocaleString('fa-IR',{dateStyle:'medium',timeStyle:'short'});
const layer=(item:Item)=>({label:item.name.slice(0,100),group:'',opacity:1,hidden:false,bands:[],brightness:0,contrast:100});
const projects=<T,>(action:string,fields:object={})=>api<T>('projects',{action,...fields});
const history=<T,>(action:string,fields:object={})=>api<T>('processing',{action,...fields});

function ReviewDialog({review,busy,approve,close}:{review:Review;busy:boolean;approve:()=>void;close:()=>void}) {
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const el=ref.current!;el.showModal();return ()=>el.close();},[]);
  const p=review.preview;
  return <dialog ref={ref} className="pj-review" aria-label="پیش‌نمایش پروژه" onCancel={e=>{e.preventDefault();if(!busy)close();}}>
    <h2>{p?'پیش‌نمایش وارد کردن':'بررسی اتصال دوباره'}</h2>
    <div>
      {p?<><h3>{p.title}</h3>
        <p>{num(p.items.length)} تصویر · {num(p.items.filter(i=>i.layer).length)} لایه · {num(p.outputs.length)} خروجی</p>
        <p className="pj-preserve">{p.note}</p>
        {p.items.map(i=><div key={i.key}><bdi>{i.name}</bdi> · {size(i.size)} {i.layer&&' · لایه'}
          <p>{i.note}</p><code dir="ltr">{i.sha256}</code></div>)}
        {p.outputs.map(o=><p key={o.key}>{o.files.map(f=>f.name).join('، ')}</p>)}
        <p>یک پروژهٔ جدا ساخته می‌شود. هیچ فایلی باز یا جایگزین نمی‌شود. پس از وارد کردن، اتصال تصاویر را جداگانه تأیید کنید.</p>
      </>:<>
        <p>هش کامل تصویر و فایل‌های جانبی یکسان بود. پس از تأیید دوباره بررسی می‌شود.</p>
        {review.matches?.map(m=><div key={m.key}><bdi>{m.previous}</bdi> ← <bdi>{m.name}</bdi> · شناسه {num(m.image)}
          <code dir="ltr">{m.sha256}</code></div>)}
      </>}
    </div>
    <footer className="wb-row"><button className="secondary" disabled={busy} onClick={close}>انصراف</button>
      <button className="primary" disabled={busy} onClick={approve}><Check size={16}/>{p?'تأیید و وارد کردن':'تأیید اتصال'}</button></footer>
  </dialog>;
}

export function Projects({page,show,dirty,reuse,open}:Props) {
  const [list,setList]=useState<Summary[]>([]), [draft,setDraft]=useState<Draft>(blank);
  const [choices,setChoices]=useState<Choices>(), [term,setTerm]=useState(''), [collection,setCollection]=useState('');
  const [active,setActive]=useState(0), [picked,setPicked]=useState<number>();
  const [receipt,setReceipt]=useState<Detail>(), [logs,setLogs]=useState<HistoryData>({runs:[]});
  const [imageFilter,setFilter]=useState<number>(), [review,setReview]=useState<Review>();
  const [busy,setBusy]=useState(false), [error,setError]=useState(''), [notice,setNotice]=useState('');
  const [map,setMap]=useState<{photos:Photo[];project:ProjectMap}>();
  const [include,setInclude]=useState(false);
  const input=useRef<HTMLInputElement>(null), pending=useRef(false);
  // Only a read requested by navigation can be deferred. Never replay a
  // save, export, confirmation or processing action when another tab opens.
  const nextView=useRef<(() => Promise<void>) | undefined>(undefined);
  const selected=draft.items[active], saved=!!draft.id&&!dirty.current;
  const ready=draft.items.filter(i=>i.layer);
  const identity={id:draft.id,revision:draft.revision};
  const edit=(change:Partial<Draft>)=>{
    dirty.current=true;setNotice('');setError('');setDraft({...draft,...change});
  };
  const unsaved=()=>dirty.current&&!confirm('تغییرات ذخیره‌نشدهٔ پروژه کنار گذاشته شود؟');
  const replace=(data:Draft,message:string)=>{
    dirty.current=false;setDraft(data);setActive(0);setPicked(choices?.items[0]?.image??undefined);setInclude(false);setNotice(message);setError('');
  };
  const run=async(task:()=>Promise<void>)=>{
    if(pending.current)return;
    pending.current=true;setBusy(true);setError('');setNotice('');
    try {await task();} catch(e) {setReview(undefined);setError((e as Error).message);}
    finally {
      pending.current=false;
      const load=nextView.current;
      nextView.current=undefined;
      if(load) void run(load); else setBusy(false);
    }
  };
  const refreshList=async()=>setList((await projects<{projects:Summary[]}>('list')).projects);
  const search=async(n=1,set=collection)=>{
    const data=await projects<Choices>('choices',{q:set?'':term,page:n,collection:Number(set)||undefined});
    setChoices(data);setPicked(data.items[0]?.image??undefined);
  };
  const inspect=async(id:string,verify=false)=>setReceipt(await history<Detail>('detail',{id,verify}));
  const loadRuns=async(before?:number)=>{
    const data=await history<HistoryData>('list',{image:imageFilter,before});
    setLogs(data);
    if(data.runs.length) await inspect(data.runs[0].id); else setReceipt(undefined);
  };
  useLayoutEffect(()=>{
    const load=page==='projects' ? async()=>{await refreshList();if(!choices)await search();} :
        page==='processing' ? ()=>loadRuns() : undefined;
    if (pending.current) nextView.current=load;
    else if (load) void run(load);
    return ()=>{nextView.current=undefined;};
  },[page,imageFilter]);
  const openProject=(id:string)=>{if(!unsaved()) void run(async()=>{
    replace(await projects<Draft>('open',{id}),'پروژه باز شد.');
  });};
  const add=(rows:Item[])=>{
    const incoming=rows.filter(i=>i.image&&!draft.items.some(s=>s.image===i.image));
    if(!incoming.length){setNotice('این انتخاب خالی است یا قبلاً افزوده شده.');return;}
    if(draft.items.length+incoming.length>256){setError('حداکثر ۲۵۶ تصویر در هر پروژه مجاز است.');return;}
    edit({items:[...draft.items,...incoming]});setActive(draft.items.length);
  };
  const change=(patch:Partial<Item>)=>edit({items:draft.items.map((it,j)=>j===active?{...it,...patch}:it)});
  const move=(step:number)=>{
    const items=[...draft.items];items.splice(active,1);
    if(step)items.splice(active+step,0,selected);
    setActive(Math.max(0,Math.min(active+step,items.length-1)));edit({items});
  };
  const save=()=>run(async()=>{
    const items=draft.items.map(({key,image,stamp,note,marks,layer})=>({...key?{key}:{image,stamp},note,marks,layer}));
    const outputs=draft.outputs.map(({key,run})=>key?{key}:{run});
    const result=await projects<Draft>('save',{...draft,items,outputs});
    replace(result,'پروژه ذخیره شد.');await refreshList();
  });
  const transfer=()=>run(async()=>{
    if(!confirm(include?'فقط تصاویر منتخب، ماسک‌ها و خروجی‌های تصویری موجود در پوشه‌ای تازه کپی شوند؟ فایل‌ها، یادداشت‌ها و فراداده ممکن است خصوصی باشند.':
      'پروندهٔ سبک شامل نام‌ها، یادداشت‌ها، تنظیمات و هش‌هاست. پیش از اشتراک‌گذاری بررسی کنید. ادامه می‌دهید؟'))return;
    if(include){
      const data=await projects<{folder:string;copied:number;references:number}>('transfer',{...identity,include:true,confirmed:true});
      setNotice('در پوشهٔ داده‌های بانک تصویر ذخیره شد • '+data.folder+' • '+num(data.copied)+' فایل اصلی و محصول • '+num(data.references)+' ارجاع بدون کپی');
    }else{
      const data=await projects<{content:string}>('manifest',identity);
      const a=document.createElement('a');
      a.href=URL.createObjectURL(new Blob([data.content],{type:'application/octet-stream'}));
      a.download='project-'+crypto.randomUUID()+'.btproject';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }
  });
  const upload=(file?:File)=>{if(file&&!unsaved())void run(async()=>{
    if(file.size>2*1024**2||!file.name.toLowerCase().endsWith('.btproject'))throw Error('یک پروندهٔ btproject تا دو مگابایت انتخاب کنید.');
    const content=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
    setReview(await projects<Review>('preview',{content}));
  });};
  const suggest=(manual:boolean)=>run(async()=>setReview(await projects<Review>('suggest',{
    ...identity,...manual?{key:selected.key,image:picked}:{}})));
  const approve=()=>run(async()=>{
    const imported=!!review?.preview;
    const data=await projects<Draft>(imported?'import':'relink',{ticket:review!.ticket,confirmed:true});
    setReview(undefined);replace(data,imported?'پروژهٔ مستقل وارد شد. برای اتصال، پوشهٔ تصاویر را در آرشیو ثبت و تطبیق را بررسی کنید.':'اتصال تأیید شد.');
    await refreshList();
  });
  const attach=()=>{
    if(!receipt||draft.outputs.some(o=>o.run===receipt.id))return;
    edit({outputs:[...draft.outputs,{title:receipt.title,version:receipt.version,finished:receipt.finished,
      run:receipt.id,files:receipt.outputs,inputs:receipt.inputs.map(i=>i.sha256),description:receipt.description}]});show('projects');
  };
  const restore=()=>run(async()=>{
    if(!receipt||!confirm('تنظیمات در فرم ابزار قرار بگیرد؟ فرم قبلی آن ابزار بازنشانی می‌شود. ورودی‌ها و مجوزها را دوباره انتخاب کنید. هیچ خروجی خودکار ساخته نمی‌شود.'))return;
    const r=await history<Recipe|{tool:'map';settings:MapRecipe}>('recipe',{id:receipt.id,confirmed:true});
    if(r.tool==='map'){
      if(!ready.length||ready.length!==r.settings.layers.length)throw Error('ابتدا به تعداد لایه‌های این شناسنامه، در پروژه لایه انتخاب کنید.');
      const {width,format,crs,layers}=r.settings;
      let i=0;
      edit({settings:{...draft.settings,width,format,crs},
        items:draft.items.map(item=>item.layer?{...item,layer:{...item.layer,...layers[i++]}}:item)});
      show('projects');return;
    }
    if(r.tool!=='batch'&&(await api<{phase:string}>(r.tool,{action:'status'})).phase==='running')
      throw Error('ابتدا منتظر پایان کار جاری این ابزار بمانید.');
    reuse(r);
  });
  const guard=(entries:Item[])=>projects('inspect',{...identity,items:entries.map(({key,image,stamp})=>({key,image,stamp}))});
  const showLayers=()=>run(async()=>{
    if(ready.some(i=>!i.image||!i.mappable))throw Error('ابتدا اتصال لایه‌های گمشده را بررسی کنید.');
    await guard(ready);
    const photos=await Promise.all(ready.map(i=>api<Photo>('item?id='+i.image)));
    if(photos.some(p=>!p.mappable))throw Error('یک لایهٔ فعال و مختصات‌دار انتخاب کنید.');
    const layers=ready.map(i=>({...i.layer!,id:i.image!}));
    setMap({photos,project:{layers,settings:draft.settings,apply:(changed,settings)=>{
      const ordered=changed.map(({id,...style})=>({...draft.items.find(i=>i.image===id)!,layer:style}));
      edit({settings,items:[...ordered,...draft.items.filter(i=>!ordered.some(o=>o.image===i.image)).map(i=>({...i,layer:null}))]});
      setMap(undefined);
    }}});
  });
  return <div className="pj">
    {(busy||notice||error)&&<div className={'pj-note'+(error?' wb-error':'')} role={error?'alert':'status'}>
      {busy?'در حال بررسی فایل‌های محلی…':error||notice}</div>}
    <fieldset disabled={busy} className="pj-body">
      {page==='projects'?<>
        <section className="pj-nav">
          <div className="wb-row"><FolderOpen size={22}/><h2>مدیر پروژه‌ها</h2></div>
          <div className="wb-row wb-wrap">
            <button className="secondary" onClick={()=>{if(!unsaved())replace(blank(),'');}}><Plus size={16}/>جدید</button>
            <button className="secondary" onClick={()=>input.current?.click()}><FileUp size={16}/>وارد کردن</button>
            <input type="file" accept=".btproject" ref={input} hidden aria-label="پروندهٔ پروژه" onChange={e=>{
              upload(e.target.files?.[0]);e.target.value='';
            }}/>
          </div>
          <p>پروژه‌های این رایانه</p>
          {!list.length&&<p>با یک عنوان و چند تصویر شروع کنید. میز کار و مجموعه‌های هوشمند تغییری نمی‌کنند.</p>}
          {list.map(p=><button key={p.id} className="pj-entry" aria-pressed={p.id===draft.id} onClick={()=>openProject(p.id)}>
            <b>{p.title}</b><small>{num(p.images)} تصویر · {num(p.outputs)} خروجی · ویرایش {num(p.revision)}</small>
            <small>{stamp(p.modified)}</small></button>)}
        </section>
        <section className="pj-editor">
          <div className="wb-row pj-head"><h2>{draft.id?'پروندهٔ پروژه':'پروژهٔ جدید'}</h2><span className="spacer"/>
            {dirty.current&&<small>ذخیره نشده</small>}
            <button className="primary" disabled={!draft.title.trim()||saved} onClick={save}><Save size={16}/>ذخیرهٔ پروژه</button></div>
          <label>عنوان پروژه<input maxLength={120} value={draft.title} placeholder="عنوان کوتاه" onChange={e=>edit({title:e.target.value})}/></label>
          <label>یادداشت پروژه<textarea rows={2} maxLength={6000} value={draft.note} onChange={e=>edit({note:e.target.value})}/></label>
          <div className="wb-row wb-wrap"><h3>تصاویر منتخب · {num(draft.items.length)}</h3><span className="spacer"/>
            <button className="secondary" disabled={!ready.length} onClick={showLayers}><Layers3 size={16}/>ویرایش لایه‌ها ({num(ready.length)})</button></div>
          <div className="pj-images">
            {!draft.items.length&&<p>از پنل آرشیو، تصاویر یا میز کار را اضافه کنید.</p>}
            {draft.items.map((i,n)=><button className="pj-image" key={i.key??'new'+i.image} aria-pressed={n===active} onClick={()=>setActive(n)}>
              {i.image?<img src={'/api/preview?id='+i.image} loading="lazy" alt=""/>:<Images size={30}/>}
              <span><bdi>{i.current_name||i.name}</bdi>
                <small className={!i.image?'wb-warning':''}>{i.status||'منتخب'} · {size(i.size)} {i.layer&&'· لایه'}</small></span>
            </button>)}
          </div>
          {selected&&<div className="pj-card">
            <div className="wb-row wb-wrap"><button className="secondary" disabled={!selected.image}
              onClick={()=>run(async()=>{await guard([selected]);open(await api<Photo>('item?id='+selected.image));})}>نمایش تصویر</button>
              <button className="plain" aria-label="انتقال به بالا" disabled={!active} onClick={()=>move(-1)}><ArrowUp size={16}/></button>
              <button className="plain" aria-label="انتقال به پایین" disabled={active===draft.items.length-1} onClick={()=>move(1)}><ArrowDown size={16}/></button>
              <button className="plain" onClick={()=>move(0)}><X size={15}/>کنار گذاشتن از پروژه</button></div>
            <label className="pj-check"><input type="checkbox" checked={!!selected.layer} disabled={!selected.layer&&(!selected.mappable||ready.length>=8)}
              onChange={e=>change({layer:e.target.checked?layer(selected):null})}/>لایهٔ نقشه</label>
            <label>یادداشت تصویر<textarea rows={2} maxLength={2000} value={selected.note} onChange={e=>change({note:e.target.value})}/></label>
            {selected.marks.map((m,i)=><small key={i}>{num(i+1)} · {m.text} ({num(m.x*100)}٪، {num(m.y*100)}٪)</small>)}
            {selected.sha256&&<details><summary>شناسه و مسیر نسبی</summary><code dir="ltr">{selected.relative}</code>
              <code dir="ltr">{selected.sha256}</code></details>}
          </div>}
          <div className="wb-row wb-wrap"><h3>خروجی‌های مرتبط</h3><span className="spacer"/>
            <button className="secondary" onClick={()=>{setFilter(undefined);show('processing');}}><History size={16}/>انتخاب از شناسنامه</button></div>
          {draft.outputs.map((item,i)=><details className="pj-card" key={item.key??item.run}>
            <summary>{item.title} · {item.files[0]?.name} · {stamp(item.finished)}</summary>
            <p>بانک تصویر · <bdi>{item.version}</bdi></p>
            {!item.run&&<p className="wb-warning">اطلاعات از پروندهٔ واردشده است و در این رایانه تأیید نشده است.</p>}
            {item.description&&<p className="pj-preserve">تنظیمات درخواست{'\n'}{item.description}</p>}
            {!!item.inputs?.length&&<><b>شناسهٔ ورودی‌ها</b>{item.inputs.map((sha,n)=><code dir="ltr" key={n}>{sha??'نامعلوم'}</code>)}</>}
            <b>محصول‌ها و گزارش‌ها</b>
            {item.files.map(f=><div key={f.name}><bdi>{f.relative||f.name}</bdi><code dir="ltr">{f.sha256??'نامعلوم'}</code></div>)}
            <button className="secondary" onClick={()=>edit({outputs:draft.outputs.filter((_,j)=>i!==j)})}>کنار گذاشتن از پروژه</button>
          </details>)}
        </section>
        <section className="pj-tools">
          <div className="wb-row"><Images size={20}/><h3>انتخاب از آرشیو</h3></div>
          <form className="wb-row" onSubmit={e=>{e.preventDefault();setCollection('');void run(()=>search(1,''));}}>
            <input value={term} maxLength={120} aria-label="جست‌وجو در آرشیو پروژه" placeholder="نام تصویر…" onChange={e=>setTerm(e.target.value)}/>
            <button className="secondary" aria-label="جست‌وجوی پروژه"><Search size={16}/></button></form>
          <select aria-label="انتخاب مجموعهٔ هوشمند" value={collection} onChange={e=>{
            const value=e.target.value;setCollection(value);void run(()=>search(1,value));
          }}><option value="">آرشیو فعال</option>{choices?.collections.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <select size={5} aria-label="انتخاب تصویر آرشیو" value={picked??''} onChange={e=>setPicked(Number(e.target.value))}>
            {choices?.items.map(i=><option key={i.image} value={i.image!}>{i.name} · {num(i.image!)}</option>)}</select>
          {choices&&choices.pages>1&&<div className="wb-row"><button className="plain" title="صفحهٔ قبل" disabled={choices.page===1}
            onClick={()=>run(()=>search(choices.page-1))}><ChevronRight size={16}/></button>
            {num(choices.page)} / {num(choices.pages)}<button className="plain" title="صفحهٔ بعد" disabled={choices.page===choices.pages}
              onClick={()=>run(()=>search(choices.page+1))}><ChevronLeft size={16}/></button></div>}
          <div className="wb-row wb-wrap"><button className="secondary" disabled={!picked} onClick={()=>add(choices!.items.filter(i=>i.image===picked))}>
            <Plus size={15}/>افزودن تصویر</button><button className="secondary" disabled={!choices?.items.length} onClick={()=>add(choices!.items)}>این صفحه</button></div>
          <button className="secondary full" disabled={!choices?.board.length} onClick={()=>add(choices!.board)}>افزودن میز کار با یادداشت‌ها</button>
          <h3>اتصال منابع</h3>
          <button className="secondary full" disabled={!saved} onClick={()=>run(async()=>{
            const data=await projects<Draft>('open',{...identity,verify:true});
            replace(data,'بررسی شد • '+num(data.items.filter(i=>!i.image).length)+' منبع نیازمند اتصال');
          })}><FileCheck2 size={16}/>بررسی هش منابع</button>
          <button className="secondary full" disabled={!saved} onClick={()=>suggest(false)}><Link2 size={16}/>یافتن منابع جابه‌جا شده</button>
          <button className="secondary full" disabled={!saved||!selected?.key||!picked} onClick={()=>suggest(true)}>تطبیق دو تصویر انتخاب‌شده</button>
          <h3>انتقال پروژه</h3>
          <label className="pj-check"><input type="checkbox" checked={include} onChange={e=>setInclude(e.target.checked)}/>همراه فایل‌های منتخب</label>
          <p>{include?'پوشهٔ تازه در BankTasvir/Projects ساخته می‌شود. گزارش‌های خصوصی و خروجی‌های خارج از برنامه فقط ارجاع دارند.':'فقط مشخصات، یادداشت‌ها و هش‌ها دانلود می‌شوند.'}</p>
          <button className="secondary full" disabled={!saved} onClick={transfer}><Download size={16}/>{include?'ساخت پوشهٔ انتقال':'دریافت پروندهٔ سبک'}</button>
        </section>
      </>:<>
        <section className="pj-nav">
          <div className="wb-row"><History size={20}/><h2>شناسنامه پردازش تصاویر</h2></div>
          <div className="wb-row wb-wrap">
            <button className="secondary" onClick={()=>run(()=>loadRuns())}><RefreshCw size={15}/>تازه‌سازی</button>
            <button className="secondary" disabled={!selected?.image&&!imageFilter} onClick={()=>setFilter(imageFilter?undefined:selected?.image??undefined)}>
              {imageFilter?'همهٔ تصاویر':'تصویر منتخب پروژه'}</button></div>
          {!logs.runs.length&&<p>هنوز سابقه‌ای از تولید خروجی در این فهرست ثبت نشده است.</p>}
          {logs.runs.map(r=><button className="pj-entry" key={r.id} aria-pressed={r.id===receipt?.id} onClick={()=>run(()=>inspect(r.id))}>
            <b>{r.title} · {r.status}</b><bdi>{r.label}</bdi><small>{stamp(r.finished)}</small></button>)}
          {logs.before&&<button className="secondary" onClick={()=>run(()=>loadRuns(logs.before))}>قدیمی‌تر</button>}
        </section>
        <section className="pj-editor pj-receipt">
          {receipt?<><div className="wb-row wb-wrap pj-head"><h2>{receipt.title} · {receipt.status}</h2><span className="spacer"/>
            <button className="secondary" onClick={()=>run(()=>inspect(receipt.id,true))}><FileCheck2 size={16}/>بررسی خروجی‌ها</button></div>
            <div className="wb-row wb-wrap">
              <button className="primary" disabled={!receipt.reusable} onClick={restore}><RotateCcw size={16}/>تکرار تنظیمات</button>
              <button className="secondary" disabled={!receipt.outputs.length||draft.outputs.some(o=>o.run===receipt.id)} onClick={attach}>
                <Plus size={16}/>افزودن خروجی به پروژه</button>
              {receipt.parents.map(parent=><button key={parent.id} className="secondary" onClick={()=>run(()=>inspect(parent.id))}>منشأ هم‌هش · {parent.label}</button>)}
            </div>
            <pre dir="rtl" className="pj-report">{receipt.text.split('\n\n').map((block,n)=>{
              const [head,...lines]=block.split('\n');
              return <span key={n}><strong>{head}</strong>{lines.map((line,i)=><span key={i} dir={line.startsWith('SHA-256  ')?'ltr':'rtl'}>{line}</span>)}</span>;
            })}</pre></>:<p>با تولید خروجی در کارگاه، مشخصات ورودی و محصول در اینجا ثبت می‌شود. پیش‌نمایش‌ها کار جدیدی در تاریخچه نمی‌سازند.</p>}
        </section>
      </>}
    </fieldset>
    {review&&<ReviewDialog review={review} busy={busy} close={()=>setReview(undefined)} approve={approve}/>}
    {map&&<Cartography {...map} close={()=>setMap(undefined)}/>}
  </div>;
}
