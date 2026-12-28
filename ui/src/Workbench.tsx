import {useEffect, useRef, useState} from 'react';
import {Calculator as FormulaIcon, DatabaseBackup, Maximize2, LayoutDashboard, ListChecks, MountainSnow, PanelsTopLeft, Scan, X} from 'lucide-react';
import {api, Photo, Summary} from './model';
import {DockContext, Layouts, useLayout} from './Docks';
import {VirtualMosaic} from './VirtualMosaic';
import {Calculator} from './Calculator';
import {Resolution} from './Resolution';
import {Orthophoto} from './Orthophoto';
import {Maintenance, Queue, useQueue} from './Operations';
import './workbench.css';

const tabs = [
  ['mosaic','موزاییک مجازی',Scan],['ortho','تولید ارتوفوتو',MountainSnow],['resolution','افزایش وضوح',Maximize2],['calculator','ماشین‌حساب',FormulaIcon],
  ['batch','صف پردازش',ListChecks],['maintenance','پشتیبان و نمایه',DatabaseBackup],
] as const;
type Page = typeof tabs[number][0];
type Catalog = {collections:{id:number;name:string}[]; board:(Photo & {available:boolean})[]};
type Props = {
  summary?:Summary; revision:number; photos:Photo[]; focus?:Photo; project?:string; area:string;
  close:()=>void; open:(p:Photo)=>void; sources:()=>void; refresh:()=>void;
};

export function Workbench({summary,revision,photos,focus,project,area,close,open,sources,refresh}:Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [layout,change] = useLayout();
  const [layouts,setLayouts] = useState(false);
  const [page,setPage] = useState<Page>('mosaic');
  const [catalog,setCatalog] = useState<Catalog>();
  const [picked,setPicked] = useState<Photo>();
  const [error,setError] = useState('');
  const queue = useQueue(page==='batch');
  const [hasOrtho,setHasOrtho] = useState(false);
  const [hasResolution,setHasResolution] = useState(false);
  const [hasCalc,setHasCalc] = useState(false);
  const show = (tab:Page)=>{
    if (tab==='ortho') setHasOrtho(true);
    if (tab==='resolution') setHasResolution(true);
    if (tab==='calculator') setHasCalc(true);
    setPage(tab);setError('');
  };
  useEffect(()=>{
    const dialog = ref.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  useEffect(()=>{
    const controller = new AbortController();
    api<Catalog>('studio?brief=1',undefined,controller.signal).then(setCatalog)
      .catch(e=>{if (!controller.signal.aborted) setError(e.message);});
    return ()=>controller.abort();
  },[revision]);
  const choose = async(id:number,calc:boolean)=>{
    setError('');
    try {
      const row = await api<Photo>('item?id='+id);
      if (!ref.current?.open) return;
      if (calc) {setPicked(row);show('calculator');}
      else open(row);
    } catch (e) {setError((e as Error).message);}
  };
  const board = catalog?.board.filter(p=>p.available && !p.error) ?? [];
  const pageItems = photos.filter(p=>!p.error);
  const real = [...new Map([picked,focus,...pageItems,...board].filter((p):p is Photo=>!!p&&!p.error)
    .map(p=>[p.id,p])).values()];
  return <DockContext value={{layout,change}}>
    <dialog ref={ref} className="wb" aria-label="کارگاه پردازش" onCancel={e=>{if (e.target===e.currentTarget) close();}}>
      <div className="wb-bar wb-row">
        <h2 className="wb-row"><PanelsTopLeft size={23}/>کارگاه پردازش</h2>
        <div className="wb-tabs wb-row" role="group" aria-label="ابزارها">
          {tabs.map(([key,label,Icon])=><button key={key} aria-pressed={page===key} onClick={()=>show(key)}>
            <Icon size={17}/>{label}{key==='batch'&&page==='batch'&&queue.live>0&&<b>{queue.live}</b>}</button>)}
        </div>
        <span className="spacer"/>
        {(page==='mosaic'||page==='calculator') && <button className="secondary wb-layout" onClick={()=>setLayouts(true)}
          title="چیدمان پنل‌ها" aria-label="چیدمان پنل‌ها"><LayoutDashboard size={17}/><span>چیدمان</span></button>}
        <button className="plain" title="بستن کارگاه" aria-label="بستن کارگاه" onClick={close}><X size={21}/></button>
      </div>
      {error && <div role="alert" className="wb-error">{error}</div>}
      <div className="wb-page" hidden={page!=='mosaic'}>
        <VirtualMosaic active={page==='mosaic'} summary={summary} revision={revision} photos={real} area={area}
          project={project} choose={choose} sources={sources}/>
      </div>
      {hasOrtho && <div className="wb-page" hidden={page!=='ortho'}>
        <Orthophoto active={page==='ortho'} photos={[...photos,...real,...(catalog?.board.filter(p=>p.available) ?? [])]}
          sources={sources}/>
      </div>}
      {hasResolution && <div className="wb-page" hidden={page!=='resolution'}>
        <Resolution active={page==='resolution'} photos={[...photos,...real,...(catalog?.board.filter(p=>p.available) ?? [])]}
          sources={sources}/>
      </div>}
      {hasCalc && <div className="wb-page" hidden={page!=='calculator'}>
        <Calculator active={page==='calculator'} photos={real} picked={picked} pageItems={pageItems} revision={revision}
          board={board} collections={catalog?.collections ?? []} open={open} sources={sources}
          busy={queue.busy} enqueue={async args=>{await queue.send(args);show('batch');}}/>
      </div>}
      {page==='batch'&&<Queue queue={queue} create={()=>show('calculator')}/>}
      {page==='maintenance'&&<Maintenance sources={sources} refresh={refresh}/>}
      {layouts && <Layouts close={()=>setLayouts(false)}/>}
    </dialog>
  </DockContext>;
}
