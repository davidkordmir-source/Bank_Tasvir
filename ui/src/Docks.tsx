import {CSSProperties, createContext, PointerEvent, ReactNode, useContext, useEffect, useRef, useState} from 'react';
import {ArrowLeftRight, Check, GripVertical, LayoutDashboard, PanelLeftOpen, PanelRightOpen, Pin, RotateCcw, Save, Trash2, X} from 'lucide-react';
import {Dialog} from './Dialogs';
import {api} from './model';

type Slot = 'left'|'right';
type Box = {floating:boolean;x:number;y:number;width:number;height:number};
type Layout = {swap:boolean;left:Box;right:Box};
type Preset = {name:string;config:string};
const initial:Layout = {swap:false,left:{floating:false,x:14,y:10,width:316,height:550},
  right:{floating:false,x:460,y:22,width:292,height:560}};
type Context = {layout:Layout;change:(next:Layout)=>void};
export const DockContext = createContext<Context>({layout:initial,change:()=>{}});
export function useLayout() {return useState<Layout>(initial);}
export const clamp = (n:number,lo:number,hi:number)=>Math.max(lo,Math.min(n,hi));
function parse(config:string):Layout {
  const x = JSON.parse(config);
  const box = (b:Box)=>{
    if (typeof b.floating!=='boolean'||![b.x,b.y,b.width,b.height].every(Number.isFinite)) throw Error('چیدمان نامعتبر است.');
    return {floating:b.floating,x:b.x,y:b.y,width:clamp(b.width,260,480),height:clamp(b.height,190,9999)};
  };
  return {swap:!!x.swap,left:box(x.left),right:box(x.right)};
}

export function Layouts({close}:{close:()=>void}) {
  const {layout,change} = useContext(DockContext);
  const [values,setValues] = useState<Preset[]>();
  const [name,setName] = useState('');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  useEffect(()=>{
    const controller = new AbortController();
    api<{layouts:Preset[]}>('layouts',undefined,controller.signal).then(result=>setValues(result.layouts))
      .catch(e=>{if (!controller.signal.aborted) setError(e.message);});
    return ()=>controller.abort();
  },[]);
  const save = async(layouts:Preset[])=>{
    if (busy) return;
    setBusy(true);setError('');
    try {
      await api('layouts',{layouts});
      setValues(layouts);setName('');
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  };
  return <Dialog title="چیدمان پنل‌ها" close={close}>
    <p>در صفحهٔ عریض، پنل را از نوار عنوان بکشید و کنار لبه رها کنید تا به آن سمت متصل شود. اندازه را از دستهٔ گوشه تغییر دهید. چیدمان ذخیره‌شده برای موزاییک و ماشین‌حساب مشترک است.</p>
    <div className="wb-row wb-wrap">
      <button className="secondary" onClick={()=>{change({...layout,swap:!layout.swap});close();}}>
        <ArrowLeftRight size={16}/>جابه‌جایی دو پنل</button>
      <button className="secondary" onClick={()=>{change(initial);close();}}><RotateCcw size={16}/>پیش‌فرض</button>
    </div>
    <form onSubmit={e=>{
      e.preventDefault();
      if (!values || !name.trim()) return;
      if (values.some(v=>v.name===name.trim())&&!confirm('چیدمان هم‌نام با وضعیت فعلی جایگزین شود؟')) return;
      void save([{name:name.trim(),config:JSON.stringify(layout)},...values.filter(v=>v.name!==name.trim())]);
    }}>
      <label>نام چیدمان<input maxLength={60} value={name} onChange={e=>setName(e.target.value)} placeholder="مثلاً میز تحلیل"/></label>
      <button className="primary full" disabled={!values||busy||!name.trim()}><Save size={16}/>ذخیرهٔ چیدمان فعلی</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {values?.map(p=><div key={p.name} className="wb-preset wb-row">
      <button className="plain" disabled={busy} title="حذف چیدمان" onClick={()=>{
        if (confirm('این چیدمان از فهرست حذف شود؟')) void save(values.filter(v=>v.name!==p.name));
      }}><Trash2 size={16}/></button>
      <button disabled={busy} onClick={()=>{
        try {change(parse(p.config));close();} catch {setError('چیدمان قابل خواندن نیست.');}
      }}><LayoutDashboard size={17}/><bdi>{p.name}</bdi><span className="spacer"/><Check size={16}/></button>
    </div>)}
  </Dialog>;
}

export function Docks({controls,inspector,children,names}:{
  controls:ReactNode; inspector:ReactNode; children:ReactNode; names:[string,string];
}) {
  const {layout,change} = useContext(DockContext);
  const ref = useRef<HTMLDivElement>(null);
  const drag = useRef<{id:number;slot:Slot;resize:boolean;x:number;y:number;box:Box} | null>(null);
  const [size,setSize] = useState([1200,680]);
  const [top,setTop] = useState<Slot>('right');
  const [drawer,setDrawer] = useState<Slot>();
  const [snap,setSnap] = useState<Slot>();
  useEffect(()=>{
    const element = ref.current!;
    const observer = new ResizeObserver(()=>{
      if (element.clientWidth) setSize([element.clientWidth,element.clientHeight]);
    });
    observer.observe(element);
    return ()=>observer.disconnect();
  },[]);
  const [width,height] = size;
  const mobile = width<990 || height<345;
  const constrain = (b:Box)=>{
    const w=clamp(b.width,260,b.floating ? Math.min(width-16,480):Math.min(460,(width-375)/2));
    const h=clamp(b.height,190,height-12);
    return {...b,width:w,height:h,x:clamp(b.x,6,width-w-6),y:clamp(b.y,6,height-h-6)};
  };
  const slotFor = (id:Slot):Slot=>layout.swap ? id==='left'?'right':'left' : id;
  const replace = (slot:Slot,value:Box,swap=layout.swap)=>change({...layout,[slot]:value,swap});
  function start(e:PointerEvent<HTMLButtonElement>,slot:Slot,resize:boolean) {
    if (e.button!==0||mobile) return;
    const target=e.currentTarget;
    const rect=target.closest('.wb-panel')!.getBoundingClientRect();
    const area=ref.current!.getBoundingClientRect();
    const b=constrain(layout[slot]);
    drag.current={id:e.pointerId,slot,resize,x:e.clientX,y:e.clientY,
      box:{...b,x:rect.left-area.left,y:rect.top-area.top,width:rect.width}};
    target.setPointerCapture(e.pointerId);
    setTop(slot);
  }
  function move(e:PointerEvent<HTMLButtonElement>) {
    const d=drag.current;
    if (!d||d.id!==e.pointerId) return;
    const dx=e.clientX-d.x,dy=e.clientY-d.y;
    if (d.resize) {
      const multiplier=slotFor(d.slot)==='right'&&!d.box.floating?-1:1;
      replace(d.slot,constrain({...d.box,width:d.box.width+dx*multiplier,height:d.box.height+dy}));
    } else {
      if (Math.abs(dx)+Math.abs(dy)<5&&!layout[d.slot].floating) return;
      const x=e.clientX-ref.current!.getBoundingClientRect().left;
      setSnap(x<46?'left':x>width-46?'right':undefined);
      replace(d.slot,constrain({...d.box,x:d.box.x+dx,y:d.box.y+dy,floating:true}));
    }
  }
  function stop(e:PointerEvent<HTMLButtonElement>) {
    const d=drag.current;
    if (!d||d.id!==e.pointerId) return;
    if (snap&&!d.resize&&e.type==='pointerup') replace(d.slot,{...layout[d.slot],floating:false},d.slot!==snap);
    setSnap(undefined);drag.current=null;
  }
  function panel(slot:Slot,title:string,content:ReactNode) {
    const b=constrain(layout[slot]), side=slotFor(slot);
    const floating=b.floating&&!mobile;
    const style:CSSProperties = mobile?{}:floating?
      {left:b.x,top:b.y,width:b.width,height:b.height,zIndex:slot===top?6:5}:{gridColumn:side==='right'?3:1};
    const toggle=()=>{
      setTop(slot);
      replace(slot,{...b,floating:!floating,x:side==='left'?16:width-b.width-16,y:16});
    };
    return <section className={'wb-panel '+side+(floating?' floating':'')+(mobile&&drawer===slot?' drawer':'')}
      style={style} onPointerDown={()=>setTop(slot)} aria-label={title} aria-hidden={mobile&&drawer!==slot}>
      <div className="wb-panelbar wb-row">
        <button className="wb-grip" title={title+' • کشیدن برای جابه‌جایی'} onPointerDown={e=>start(e,slot,false)}
          onPointerMove={move} onPointerCancel={stop} onPointerUp={stop} onDoubleClick={toggle}
          onKeyDown={e=>{if (e.key==='Enter'||e.key===' ') toggle();}}>
          <GripVertical size={17}/>{title}
        </button>
        <span className="spacer"/>
        {mobile ? <button className="plain" title="بستن پنل" onClick={()=>setDrawer(undefined)}><X size={16}/></button> :
          <>
            <button className="plain" title="انتقال به سمت دیگر" onClick={()=>replace(slot,{...b,floating:false},!layout.swap)}>
              <ArrowLeftRight size={15}/></button>
            <button className="plain" title={floating?'اتصال پنل':'شناور کردن پنل'} onClick={toggle}>
              {floating?<Pin size={15}/>:side==='right'?<PanelRightOpen size={16}/>:<PanelLeftOpen size={16}/>}
            </button>
          </>}
      </div>
      <div className="wb-panelbody">{content}</div>
      {!mobile && <button className="wb-resize" title="تغییر اندازهٔ پنل" onPointerDown={e=>start(e,slot,true)}
        onPointerMove={move} onPointerCancel={stop} onPointerUp={stop} onKeyDown={e=>{
          if (e.key==='ArrowRight'||e.key==='ArrowLeft') {
            e.preventDefault();replace(slot,constrain({...b,width:b.width+(e.key==='ArrowRight'?18:-18)}));
          }
        }}/>}
    </section>;
  }
  const span = (side:Slot)=>{
    const b=constrain(layout[slotFor(side)]);
    return mobile||b.floating?'0px':b.width+'px';
  };
  return <div ref={ref} className={'wb-deck'+(mobile?' compact':'')}
    style={{gridTemplateColumns:span('left')+' minmax(0,1fr) '+span('right')}}>
    <div className="wb-main">
      {mobile && <div className="wb-row wb-drawers">
        <button className="secondary" onClick={()=>setDrawer('right')}><PanelRightOpen size={16}/>{names[0]}</button>
        <span className="spacer"/>
        <button className="secondary" onClick={()=>setDrawer('left')}><PanelLeftOpen size={16}/>{names[1]}</button>
      </div>}
      {children}
    </div>
    {mobile&&drawer&&<button className="wb-dismiss" aria-label="بستن پنل" onClick={()=>setDrawer(undefined)}/>}
    {panel('right',names[0],controls)}
    {panel('left',names[1],inspector)}
    {snap&&<div className={'wb-snap '+snap}/>}
  </div>;
}
