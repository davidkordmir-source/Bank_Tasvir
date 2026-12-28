import {useEffect, useRef, useState} from 'react';
import {Folders, History, Calculator as FormulaIcon, DatabaseBackup, Maximize2, LayoutDashboard, ListChecks, MountainSnow, PanelsTopLeft, Scan, X} from 'lucide-react';
import {api, Photo, Summary} from './model';
import {DockContext, Layouts, useLayout} from './Docks';
import {VirtualMosaic} from './VirtualMosaic';
import {Calculator} from './Calculator';
import {Resolution} from './Resolution';
import {Orthophoto} from './Orthophoto';
import {Maintenance, Queue, useQueue} from './Operations';
import './workbench.css';
import {Projects, Recipe} from './Projects';

const tabs = [
  ['mosaic','موزاییک مجازی',Scan],['ortho','تولید ارتوفوتو',MountainSnow],['resolution','افزایش وضوح',Maximize2],['calculator','ماشین‌حساب',FormulaIcon],
  ['projects','مدیر پروژه‌ها',Folders],['processing','شناسنامه پردازش تصاویر',History],
  ['batch','صف پردازش',ListChecks],['maintenance','پشتیبان و نمایه',DatabaseBackup],
] as const;
type Page = typeof tabs[number][0];
type Catalog = {collections:{id:number;name:string}[]; board:(Photo & {available:boolean})[]};
type Props = {
  initial?:Page;
  summary?:Summary; revision:number; photos:Photo[]; focus?:Photo; project?:string; area:string;
  close:()=>void; open:(p:Photo)=>void; sources:()=>void; refresh:()=>void;
};

export function Workbench({initial='mosaic',summary,revision,photos,focus,project,area,close,open,sources,refresh}:Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [layout,change] = useLayout();
  const [layouts,setLayouts] = useState(false);
  const [page,setPage] = useState<Page>(initial);
  const [hasProjects,setHasProjects] = useState(initial==='projects'||initial==='processing');
  const [recipes,setRecipes]=useState<Partial<Record<Recipe['tool'],Recipe & {key:number}>>>({});
  const unsaved=useRef(false);
  const exit=()=>{if(!unsaved.current||confirm('تغییرات ذخیره‌نشدهٔ پروژه کنار گذاشته شود؟')) close();};
  const [catalog,setCatalog] = useState<Catalog>();
  const [picked,setPicked] = useState<Photo>();
  const [error,setError] = useState('');
  const queue = useQueue(page==='batch');
  const [hasOrtho,setHasOrtho] = useState(false);
  const [hasResolution,setHasResolution] = useState(false);
  const [hasCalc,setHasCalc] = useState(false);
  const show = (tab:Page)=>{
    if (tab==='projects'||tab==='processing') setHasProjects(true);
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
    <dialog ref={ref} className="wb" data-page={page} aria-label="کارگاه پردازش" onCancel={e=>{if (e.target===e.currentTarget) {e.preventDefault();exit();}}}>
      <div className="wb-bar wb-row">
        <h2 className="wb-row"><PanelsTopLeft size={23}/>کارگاه پردازش</h2>
        <div className="wb-tabs wb-row" role="group" aria-label="ابزارها">
          {tabs.map(([key,label,Icon])=><button key={key} aria-pressed={page===key} onClick={()=>show(key)}>
            <Icon size={17}/>{label}{key==='batch'&&page==='batch'&&queue.live>0&&<b>{queue.live}</b>}</button>)}
        </div>
        <span className="spacer"/>
        {(page==='mosaic'||page==='calculator') && <button className="secondary wb-layout" onClick={()=>setLayouts(true)}
          title="چیدمان پنل‌ها" aria-label="چیدمان پنل‌ها"><LayoutDashboard size={17}/><span>چیدمان</span></button>}
        <button className="plain" title="بستن کارگاه" aria-label="بستن کارگاه" onClick={exit}><X size={21}/></button>
      </div>
      {error && <div role="alert" className="wb-error">{error}</div>}
      <div className="wb-page" hidden={page!=='mosaic'}>
        <VirtualMosaic active={page==='mosaic'} summary={summary} revision={revision} photos={real} area={area}
          project={project} choose={choose} sources={sources}/>
      </div>
      {hasOrtho && <div className="wb-page" hidden={page!=='ortho'}>
        <Orthophoto key={recipes.ortho?.key} recipe={recipes.ortho?.tool==='ortho'?recipes.ortho.settings:undefined} active={page==='ortho'} photos={[...photos,...real,...(catalog?.board.filter(p=>p.available) ?? [])]}
          sources={sources}/>
      </div>}
      {hasResolution && <div className="wb-page" hidden={page!=='resolution'}>
        <Resolution key={recipes.resolution?.key} recipe={recipes.resolution?.tool==='resolution'?recipes.resolution.settings:undefined} active={page==='resolution'} photos={[...photos,...real,...(catalog?.board.filter(p=>p.available) ?? [])]}
          sources={sources}/>
      </div>}
      {hasCalc && <div className="wb-page" hidden={page!=='calculator'}>
        <Calculator key={recipes.batch?.key} recipe={recipes.batch?.tool==='batch'?recipes.batch.settings:undefined} active={page==='calculator'} photos={real} picked={picked} pageItems={pageItems} revision={revision}
          board={board} collections={catalog?.collections ?? []} open={open} sources={sources}
          busy={queue.busy} enqueue={async args=>{await queue.send(args);show('batch');}}/>
      </div>}
      {hasProjects&&<div className="wb-page" hidden={page!=='projects'&&page!=='processing'}>
        <Projects page={page} show={show} dirty={unsaved} open={open} reuse={next=>{
          setRecipes(old=>({...old,[next.tool]:{...next,key:(old[next.tool]?.key??0)+1}}));
          if(next.tool==='batch') setPicked(undefined);
          show(next.tool==='batch'?'calculator':next.tool);
        }}/>
      </div>}
      {page==='batch'&&<Queue queue={queue} create={()=>show('calculator')}/>}
      {page==='maintenance'&&<Maintenance sources={sources} refresh={refresh}/>}
      {layouts && <Layouts close={()=>setLayouts(false)}/>}
    </dialog>
  </DockContext>;
}
