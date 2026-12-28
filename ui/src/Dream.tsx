import {useEffect, useRef, useState} from 'react';
import {Dialog} from './Dialogs';
import {commands, conflict, defaults, icons, normalize, Preferences, shortcut, Theme, themes} from './dream';
import {num} from './model';

export function DreamIcon({name,size=19}:{name:string;size?:number}) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeLinecap="round" strokeLinejoin="round"><path d={icons[name]}/></svg>;
}

export function Commands({keys,run,close,available}:{
  keys:Record<string,string>;run:(id:string)=>void;close:()=>void;available:(id:string)=>boolean;
}) {
  const [query,setQuery]=useState('');
  const [index,setIndex]=useState(0);
  const input=useRef<HTMLInputElement>(null);
  const list=useRef<HTMLDivElement>(null);
  const term=normalize(query);
  const match=commands.filter(c=>c.id!=='palette' && (normalize(c.title).includes(term)||
      normalize(c.words+' '+keys[c.id]).includes(term)))
    .sort((a,b)=>Number(normalize(b.title).startsWith(term))-Number(normalize(a.title).startsWith(term)));
  const selected=match[index];
  useEffect(()=>{input.current?.focus();},[]);
  useEffect(()=>{
    list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest'});
  },[query,index]);
  function next(step:number) {
    if (match.length) setIndex((index+step+match.length)%match.length);
  }
  return <Dialog title="فرمان سریع" close={close}>
    <div className="dream-palette" onKeyDown={e=>{
      if (e.nativeEvent.isComposing) return;
      if (e.key==='ArrowDown'||e.key==='ArrowUp') {
        e.preventDefault();
        next(e.key==='ArrowDown'?1:-1);
        input.current?.focus();
      } else if (e.target===input.current && e.key==='Enter' && selected) {
        e.preventDefault();
        if (available(selected.id)) run(selected.id);
      }
    }}>
      <div className="dream-query">
        <DreamIcon name="AtlasFind"/>
        <input aria-label="جست‌وجوی فرمان" aria-controls="dream-commands" role="combobox" aria-expanded="true"
          aria-activedescendant={selected?'dream-'+selected.id:undefined}
          ref={input} value={query} maxLength={100} placeholder="ابزار، پروژه یا میان‌بر…"
          onChange={e=>{setQuery(e.target.value); setIndex(0);}}/>
      </div>
      <div ref={list} id="dream-commands" role="listbox" aria-label="فرمان‌ها">
        {match.map((c,i)=><button id={'dream-'+c.id} key={c.id} role="option" aria-selected={i===index}
          tabIndex={-1} disabled={!available(c.id)} onClick={()=>run(c.id)}>
          <DreamIcon name={c.icon}/>{c.title}<span className="spacer"/>
          {keys[c.id]&&<kbd dir="ltr">{keys[c.id]}</kbd>}
        </button>)}
        {!match.length&&<p role="status">فرمانی یافت نشد.</p>}
      </div>
      <footer>
        <small aria-live="polite">{selected && !available(selected.id)?'در این نما در دسترس نیست':
          num(match.length)+' فرمان   ·   ↑ ↓ گزینش   ·   Enter اجرا'}</small>
        <button className="secondary" onClick={()=>run('keys')}><DreamIcon name="AtlasKeys"/>میان‌برها</button>
      </footer>
    </div>
  </Dialog>;
}

export function Appearance({value,save,showKeys,close}:{
  value:Preferences;save:(v:Preferences)=>Promise<void>;showKeys:boolean;close:()=>void;
}) {
  const [keysPage,setPage]=useState(showKeys);
  const [draft,setDraft]=useState(value);
  const [error,setError]=useState('');
  const [saveError,setSaveError]=useState('');
  const [saving,setSaving]=useState(false);
  const [command,setCommand]=useState(commands[0].id);
  const [entry,setEntry]=useState(value.keys[command]??defaults[command]);
  const keyOf=(id:string)=>draft.keys[id]??defaults[id];
  const problem=conflict(draft.keys,command,entry);
  function choose(id:string) {
    setCommand(id);
    setEntry(keyOf(id));
    setError('');
  }
  function assign(text:string) {
    const keys={...draft.keys};
    if (text===defaults[command]) delete keys[command];
    else keys[command]=text;
    setEntry(text);
    setError('');
    setDraft({...draft,keys});
  }
  async function commit() {
    if (saving || problem || error) return;
    setSaveError('');
    setSaving(true);
    try {
      await save({...draft,keys:{...draft.keys,[command]:entry}});
      close();
    } catch(e) {
      setSaveError(e instanceof TypeError ? 'ارتباط با برنامه قطع شد. پس از اتصال، ذخیره را دوباره بزنید.' : (e as Error).message);
      setSaving(false);
    }
  }
  return <Dialog title="تنظیمات بانک تصویر" close={()=>{if(!saving) close();}}>
    <fieldset className="dream-settings" disabled={saving}>
      <nav aria-label="تنظیمات نمایش">
        <button aria-pressed={!keysPage} onClick={()=>setPage(false)}><DreamIcon name="AtlasStyle"/>ظاهر و حرکت</button>
        <button aria-pressed={keysPage} onClick={()=>setPage(true)}><DreamIcon name="AtlasKeys"/>میان‌برها</button>
      </nav>
      {!keysPage?<div className="dream-options">
        <span className="dream-title" dir="ltr">Atlas Dream</span>
        {(Object.keys(themes) as Theme[]).map(id=>{
          const t=themes[id];
          return <button key={id} className="theme-option" aria-pressed={draft.theme===id}
            onClick={()=>{setDraft({...draft,theme:id});setError('');}}>
            <span className="swatch" aria-hidden="true" style={{background:t.panel,borderColor:t.edge,borderRadius:t.radius/2}}>
              {[t.accent,t.blue,t.selected].map(color=><i style={{background:color,borderRadius:t.radius/4}} key={color}/>)}
            </span>
            <span>{t.title}<small>{t.caption}</small></span>
          </button>;
        })}
        <label><input type="checkbox" checked={draft.reduced}
          onChange={e=>{setDraft({...draft,reduced:e.target.checked});setError('');}}/>
          <span>کاهش حرکت<small>گذار فوری و حرکت مستقیم نقشه. تنظیم سیستم هم رعایت می‌شود.</small></span>
        </label>
        <label><input type="checkbox" checked={draft.economy}
          onChange={e=>{setDraft({...draft,economy:e.target.checked});setError('');}}/>
          <span>حالت کم‌مصرف<small>پنل‌های مات، بدون محوشدگی، سایه‌های تزئینی و انیمیشن.</small></span>
        </label>
      </div>:<div className="dream-keys">
        <label>فرمان
          <select aria-label="انتخاب فرمان" value={command} size={7} onChange={e=>choose(e.target.value)}>
            {commands.map(c=><option key={c.id} value={c.id}>
              {c.title}{keyOf(c.id)?'   ·   \u2066'+keyOf(c.id)+'\u2069':''}
            </option>)}
          </select>
        </label>
        <small>در کادر زیر Ctrl یا Alt را همراه حرف یا عدد بزنید. بعضی ترکیب‌ها در اختیار سیستم یا مرورگرند.</small>
        <div className="key-entry">
          <input aria-label="ترکیب جدید" value={entry} readOnly dir="ltr" placeholder="کلیدها را فشار دهید"
            onKeyDown={e=>{
              if (['Tab','Escape','Control','Alt','Shift','Meta','AltGraph'].includes(e.key)) return;
              e.preventDefault();
              const key=shortcut(e);
              if (['Backspace','Delete'].includes(e.key)) assign('');
              else if (!key) setError('ترکیب پشتیبانی نمی‌شود. از Ctrl یا Alt و یک حرف یا عدد استفاده کنید.');
              else if (conflict(draft.keys,command,key)) {setError('');setEntry(key);}
              else assign(key);
            }}/>
          <button className="secondary" onClick={()=>assign('')}>بدون میان‌بر</button>
        </div>
        <button className="secondary" onClick={()=>{
          setError('');setEntry(defaults[command]);setDraft({...draft,keys:{}});
        }}>بازنشانی همه به پیش‌فرض</button>
      </div>}
      {(problem||error||saveError)&&<p role="alert">{problem||error||saveError}</p>}
      <footer>
        <button className="primary" disabled={!!(problem||error)} onClick={commit}>ذخیرهٔ تنظیمات</button>
        <button className="secondary" onClick={close}>انصراف</button>
      </footer>
    </fieldset>
  </Dialog>;
}
