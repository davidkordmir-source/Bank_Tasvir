import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import design from '../../bank/data/atlas-dream.json';
import {api} from './model';

export const themes = design.themes;
export const icons: Record<string,string> = design.icons;
export type Theme = keyof typeof themes;
export type Preferences = {
  version:number; theme:Theme; reduced:boolean; economy:boolean; keys:Record<string,string>
};
export const commands = design.commands.filter(c=>c.web!==null);
export const defaults:Record<string,string> = Object.fromEntries(commands.map(c=>[c.id,c.web]));
export type Command = typeof commands[number];
export type Shortcut = Pick<KeyboardEvent,'code'|'key'|'altKey'|'ctrlKey'|'shiftKey'|'metaKey'>;
const reserved = new Set([...design.reserved,...design.webReserved]);
const baseline:Preferences = {version:design.version,theme:'graphite',reduced:false,economy:false,keys:{}};

export function normalize(text:string) {
  return text.normalize('NFKC').toLowerCase().replace(/ك/g,'ک').replace(/[يى]/g,'ی')
    .replace(/[آأإ]/g,'ا').replace(/ۀ/g,'ه').replace(/[^\p{L}\p{N}]/gu,'');
}

export function shortcut(e:Shortcut) {
  if (e.metaKey) return '';
  // Physical letter keys keep bindings usable with the Persian keyboard layout.
  const key = e.code.replace(/^Key([A-Z])$/,'$1').replace(/^Digit(\d)$/,'$1');
  const input = ({Equal:'+',NumpadAdd:'+',Minus:'-',NumpadSubtract:'-',Enter:'Return',
    NumpadEnter:'Return',Slash:'/'} as Record<string,string>)[key] ?? key;
  if (!e.altKey && !e.ctrlKey && !e.shiftKey && (e.key==='/' || input==='/')) return '/';
  if (/^F(?:[1-9]|1[0-2])$/.test(key) && !e.altKey && !e.ctrlKey && !e.shiftKey) return key;
  if (!/^(?:[A-Z0-9]|Return|Space|[+-])$/.test(input) || !(e.altKey||e.ctrlKey)) return '';
  return (e.ctrlKey?'Ctrl+':'')+(e.altKey?'Alt+':'')+(e.shiftKey?'Shift+':'')+input;
}

export function conflict(keys:Record<string,string>, id:string, value:string) {
  if (!value) return '';
  if (reserved.has(value) || (value==='/' && id!=='search'))
    return 'این ترکیب برای مرورگر، سیستم یا ویرایش متن رزرو شده است.';
  const owner=commands.find(c=>c.id!==id && (keys[c.id]??c.web)===value);
  return owner ? 'تداخل میان‌بر با «'+owner.title+'»' : '';
}

export function reducedMotion() {
  return document.documentElement.dataset.motion==='reduce' || matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function apply(value:Preferences) {
  const root=document.documentElement;
  const theme=themes[value.theme];
  if (root.dataset.dream!==value.theme) {
    // Change text and its surface in the same frame, including on light/dark switches.
    root.dataset.recolour='on';
    requestAnimationFrame(()=>requestAnimationFrame(()=>{delete root.dataset.recolour;}));
  }
  const style:Record<string,string>={
    bg:theme.surface,panel:theme.panel,control:theme.card,ink:theme.ink,soft:theme.muted,muted:theme.muted,
    line:theme.line, mint:theme.accent, 'on-accent':theme.on_accent, tint:theme.selected,hover:theme.hover,
    blue:theme.blue,glass:value.economy?theme.panel:theme.glass,edge:theme.edge,gradient:theme.gradient,
    radius:theme.radius+'px',inset:theme.inset+'px',ratio:String(theme.ratio),weight:String(theme.weight)
  };
  Object.entries(style).forEach(([name,color])=>root.style.setProperty('--'+name,color));
  root.dataset.dream=value.theme;
  root.dataset.economy=value.economy?'on':'off';
  root.dataset.motion=value.reduced||value.economy||matchMedia('(prefers-reduced-motion: reduce)').matches?'reduce':'full';
  window.dispatchEvent(new Event('atlas:motion'));
}

export function useAppearance(report:(e:Error)=>void) {
  const [value,setValue]=useState(baseline);
  const [loaded,setLoaded]=useState(false);
  const [failed,setFailed]=useState(false);
  const [attempt,retry]=useState(0);
  const busy=useRef(false);
  const keys=useMemo(()=>({...defaults,...value.keys}),[value.keys]);
  useLayoutEffect(()=>{
    const media=matchMedia('(prefers-reduced-motion: reduce)');
    const update=()=>apply(value);
    update();
    media.addEventListener('change',update);
    return ()=>media.removeEventListener('change',update);
  },[value]);
  useEffect(()=>{
    const controller=new AbortController();
    let timer:number|undefined;
    setFailed(false);
    // Retry an initial read after a lost connection. Writes always require a user action.
    function read(again=true) {
      api<Preferences>('appearance',{action:'get'},controller.signal).then(config=>{
        if (controller.signal.aborted) return;
        setValue(config);
        setLoaded(true);
      }).catch(()=>{
        if (controller.signal.aborted) return;
        if (again) timer=window.setTimeout(()=>read(false),1000);
        else {
          setFailed(true);
          report(new Error('تنظیمات خوانده نشد. برای تلاش دوباره «ظاهر و حرکت» را بزنید.'));
        }
      });
    }
    read();
    return ()=>{window.clearTimeout(timer);controller.abort();};
  },[attempt]);
  async function save(next:Preferences) {
    if (!loaded || busy.current) throw new Error('خواندن یا ذخیرهٔ تنظیمات هنوز کامل نشده است.');
    busy.current=true;
    try {
      const confirmed=await api<Preferences>('appearance',{action:'save',value:next});
      setValue(confirmed);
    } finally {busy.current=false;}
  }
  return {value,keys,loaded,failed,reload:()=>retry(n=>n+1),save};
}

// Fullscreen belongs to this view only. A browser without Fullscreen API keeps
// the same layout in its viewport, with an explicit way out in both cases.
export function useFocusMode() {
  const [focused,setFocused]=useState(false);
  const own=useRef(false);
  const root=document.documentElement;
  useEffect(()=>{
    function changed() {
      if (own.current && document.fullscreenElement!==root) {
        own.current=false;
        setFocused(false);
      }
    }
    document.addEventListener('fullscreenchange',changed);
    return ()=>document.removeEventListener('fullscreenchange',changed);
  },[]);
  function leave() {
    setFocused(false);
    if (own.current && document.fullscreenElement===root) void document.exitFullscreen().catch(()=>{});
    own.current=false;
  }
  function toggle() {
    if (focused) {leave();return;}
    setFocused(true);
    if (!document.fullscreenElement && document.fullscreenEnabled) {
      own.current=true;
      void root.requestFullscreen().then(()=>{
        if (!own.current && document.fullscreenElement===root) void document.exitFullscreen().catch(()=>{});
      }).catch(()=>{own.current=false;});
    }
  }
  return {focused,toggle,leave};
}
