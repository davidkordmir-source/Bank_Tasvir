import {useMemo, useState} from 'react';
import {Folder, FolderOpen} from 'lucide-react';
import type {Project} from './Analysis';
import {Dialog} from './Dialogs';
import {api, District, num, normalizeNumbers} from './model';

export type Names = {fields:{name:string;sample:string}[]; encoding:string};
export type Saved = {first:Project; count:number};
export type Categories = {items:District[]; saved:(result:Saved) => void};

function parents(items:District[]) {
  const paths = new Set<string>();
  for (const item of items) {
    const parts = item.path.split(' / ');
    while (parts.length) {
      paths.add(parts.join(' / '));
      parts.pop();
    }
  }
  return Array.from(paths).sort();
}

export function CreateDistricts({layer, categories, close}: {
  layer:Names & {key?:string; count:number}; categories:Categories; close:()=>void;
}) {
  const [form,setForm] = useState({parent:'',country:'',city:'',field:'',name:'',replace:false});
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const options = useMemo(() => parents(categories.items), [categories.items]);
  const column = (key:'country'|'city'|'field', label:string) =>
    <label>{label}
      <select value={form[key]} onChange={e=>setForm({...form,[key]:e.target.value})}>
        <option value="">{key === 'field' ? 'ورود نام دستی' : 'بدون فیلد'}</option>
        {layer.fields.map(f => <option key={f.name} value={f.name}>{f.name} — {f.sample}</option>)}
      </select>
    </label>;
  const path = [form.parent,...[form.country,form.city,form.field].map(value =>
    layer.fields.find(f=>f.name===value)?.sample), !form.field && form.name].filter(Boolean).join(' ← ');
  async function save() {
    setBusy(true);
    setError('');
    try {
      const result = await api<Saved>('districts',{key:layer.key,...form});
      categories.saved(result);
      close();
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <Dialog title="ساخت دسته از شیپ‌فایل" close={() => {if (!busy) close();}}>
    <p>از {num(layer.count)} چندضلعی، برای هر مسیر یکتا یک دسته در «آرشیو من» ساخته می‌شود.
      تصاویر با اشتراک مساحتی به‌طور خودکار در همهٔ دسته‌های مرتبط دیده می‌شوند. فایل‌ها جابه‌جا نمی‌شوند.</p>
    <form className="district-form" onSubmit={e => {e.preventDefault(); void save();}}>
      <label>پوشهٔ والد (اختیاری)
        <input list="folder-paths" placeholder="مثلاً عراق / بغداد" maxLength={600}
          value={form.parent} onChange={e=>setForm({...form,parent:e.target.value})}/>
        <datalist id="folder-paths">{options.map(path=><option value={path} key={path}/>)}</datalist>
      </label>
      {layer.fields.length ? <>
        <div className="fields">{column('country','فیلد کشور یا استان')}{column('city','فیلد شهر')}</div>
        {column('field','فیلد نام دسته')}
        <small>نمونهٔ ردیف اول جدول DBF با رمزگذاری <bdi>{layer.encoding}</bdi></small>
      </> : <p>ستون نام خوانا یافت نشد. نام را دستی وارد کنید یا فایل CPG با رمزگذاری صحیح همراه شیپ وارد کنید.</p>}
      {!form.field && <label>نام دستی دسته
        <input required maxLength={120} value={form.name} placeholder="نام شهر یا محله"
          onChange={e=>setForm({...form,name:e.target.value})}/>
      </label>}
      {path && <p className="district-path">{path.replace(/\s*\/\s*/g,' ← ')}</p>}
      <label className="replace"><input type="checkbox" checked={form.replace}
        onChange={e=>setForm({...form,replace:e.target.checked})}/> مرز دسته‌های هم‌مسیر را جایگزین کن</label>
      {error && <p role="alert">{error}</p>}
      <div className="actions">
        <button className="primary" disabled={busy}>{busy ? 'در حال تطبیق مرزها…' : 'ذخیره و دسته‌بندی تصاویر'}</button>
        <button type="button" className="secondary" disabled={busy} onClick={close}>انصراف</button>
      </div>
    </form>
  </Dialog>;
}

export function DistrictTree({items, current, choose}:{
  items:District[]; current?:string; choose:(id:number)=>void;
}) {
  const [query,setQuery] = useState('');
  const groups = useMemo(() => {
    const folders = new Map<string,District[]>();
    for (const item of items) {
      if (!item.path.includes(query.trim())) continue;
      const folder = item.path.split(' / ').slice(0,-1).join(' ← ');
      if (!folders.has(folder)) folders.set(folder,[]);
      folders.get(folder)!.push(item);
    }
    return Array.from(folders);
  }, [items,query]);
  if (!items.length) return null;
  return <section className="districts">
    <div className="tree-title"><h2>محدوده‌های من</h2><span>{num(items.length)} دسته</span></div>
    {items.length > 8 && <input type="search" aria-label="جست‌وجوی دسته" placeholder="نام محله یا مسیر"
      value={query} onChange={e=>setQuery(e.target.value)}/>}
    <div className="district-list">
      {!groups.length && <p>دسته‌ای پیدا نشد.</p>}
      {groups.map(([path,children])=><div key={path} className="country">
        {path && <div className="parent"><FolderOpen size={15}/>{path}</div>}
        {children.map(item=><button key={item.id} title={item.path} className={item.path===current?'active':''}
          onClick={()=>choose(item.id)}><Folder size={15}/><span>{item.path.split(' / ').at(-1)}</span>
          <small>{num(item.count)}</small></button>)}
      </div>)}
    </div>
  </section>;
}

export function NamedRegionDialog({items,project,bbox,close,done}:{
  items:District[]; project?:Project; bbox:string; close:()=>void; done:(p?:Project)=>void;
}) {
  const parts = project?.path?.split(' / ') ?? [];
  const [name,setName] = useState(parts.at(-1) ?? '');
  const [parent,setParent] = useState(parts.slice(0,-1).join(' / '));
  const [replace,setReplace] = useState('');
  const [ticket,setTicket] = useState('');
  const [error,setError] = useState('');
  const folders = useMemo(()=>parents(items),[items]);
  const target = replace ? items.find(item=>item.key===replace) : project?.path ? project : undefined;
  async function save(remove=false) {
    if (ticket) return;
    const action = remove ? 'delete' : replace ? 'reshape' : target ? 'rename' : 'create';
    if (remove && !confirm('فقط دستهٔ «'+target?.path+'» حذف شود؟ تصاویر و دیگر دسته‌ها باقی می‌مانند.')) return;
    if (replace && !confirm('مرز «'+target?.path+'» تغییر کند؟ عضویت تصاویر دوباره محاسبه می‌شود.')) return;
    const id = crypto.randomUUID();
    setTicket(id);
    setError('');
    try {
      const result = await api<Project|{deleted:number}>('regions',{ticket:id,action,name,parent,
        target:target?.key,oldPath:target?.path,project:project?.key ?? '',bbox});
      done('deleted' in result ? undefined : result);
      close();
    } catch (e) {setError((e as Error).message);}
    finally {setTicket('');}
  }
  return <Dialog title={project?.path ? 'ویرایش محدوده' : 'ذخیرهٔ محدوده'} close={()=>{if(!ticket) close();}}>
    <p>تصویری که بخشی از مساحت این محدوده را می‌پوشاند، خودکار عضو می‌شود. تماس با مرز کافی نیست. فایل‌ها در پوشهٔ اصلی می‌مانند.</p>
    <form className="district-form" onSubmit={e=>{e.preventDefault(); void save();}}>
      {!project?.path && !!items.length && <label>کاربرد مرز انتخابی
        <select value={replace} onChange={e=>setReplace(e.target.value)} disabled={!!ticket}>
          <option value="">ساخت محدودهٔ تازه</option>
          {items.map(item=><option key={item.key} value={item.key}>جایگزینی مرز · {item.path}</option>)}
        </select>
      </label>}
      {!replace && <>
        <label>نام محدوده<input required autoFocus maxLength={120} placeholder="مثلاً روستای سقالکسار"
          value={name} disabled={!!ticket} onChange={e=>setName(e.target.value)}/></label>
        <label>مسیر والد (اختیاری)<input maxLength={600} placeholder="مثلاً ایران / گیلان / رشت" list="parents"
          value={parent} disabled={!!ticket} onChange={e=>setParent(e.target.value)}/>
          <datalist id="parents">{folders.map(path=><option key={path} value={path}/>)}</datalist>
        </label>
        {!!name && <p className="district-path">{[...parent.split('/'),name].map(v=>v.trim()).filter(Boolean).join(' ← ')}</p>}
      </>}
      {project?.path && <small>برای تغییر مرز، کادر تازه‌ای بکشید یا چندضلعی وارد کنید. هنگام ذخیره «جایگزینی مرز» را انتخاب کنید.</small>}
      {error && <p role="alert">{error}</p>}
      <div className="actions">
        <button className="primary" disabled={!!ticket}>{ticket ? 'در حال ذخیره…' :
          replace ? 'جایگزینی مرز' : project?.path ? 'ذخیرهٔ تغییرات' : 'ذخیره و نمایش'}</button>
        {ticket ? <button type="button" className="secondary" onClick={()=>
          api('regions/cancel',{ticket}).catch(e=>setError(e.message))}>توقف</button>
          : <button type="button" className="secondary" onClick={close}>انصراف</button>}
        {project?.path && <button type="button" className="plain remove-region" disabled={!!ticket}
          onClick={()=>void save(true)}>حذف محدوده</button>}
      </div>
    </form>
  </Dialog>;
}

export function QualityDialog({threshold,close,done}:{threshold:number;close:()=>void;done:()=>void}) {
  const [value,setValue] = useState(String(threshold));
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      await api('quality',{threshold:Number(normalizeNumbers(value.trim()))});
      done();
      close();
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <Dialog title="تنظیم آستانهٔ ابر" close={()=>{if(!busy) close();}}>
    <p>درصد ابر برای کل تصویر است. دو گروه ابری، تصاویر مساوی یا بالاتر از آستانه را نشان می‌دهند.</p>
    <form className="district-form" onSubmit={e=>{e.preventDefault(); void save();}}>
      <label>حداقل پوشش ابر (۱ تا ۱۰۰ درصد)
        <input dir="ltr" inputMode="numeric" required maxLength={3} value={value} onChange={e=>setValue(e.target.value)}/>
      </label>
      <p><b>دادهٔ فایل</b> از درصد ثبت‌شده یا نمونهٔ پرچم ابر Landsat QA_PIXEL به دست می‌آید.</p>
      <p><b>احتمال ابر</b> برآورد کم‌اطمینان RGB است. برف، شن روشن و مه می‌توانند نتیجه را تغییر دهند. مقدار نامشخص به معنی آسمان صاف نیست.</p>
      {error && <p role="alert">{error}</p>}
      <div className="actions"><button className="primary" disabled={busy}>اعمال در آرشیو</button>
        <button type="button" className="secondary" disabled={busy} onClick={close}>انصراف</button></div>
    </form>
  </Dialog>;
}
