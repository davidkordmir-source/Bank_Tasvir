import L from 'leaflet';
import {drawWorld,loadWorld,Planet} from './planet';

export const NEAR = 7.5;
type Point = [number,number];
export type Pack = {id:string; title:string; ring:Point[]};
type Feature = [number,string,number[][]];
export type Caption = {text:string; kind:number; x:number; y:number; angle:number; span:number};
export type View = {width:number; height:number; zoom:number; origin:L.Point; scale:number};
type Context = CanvasRenderingContext2D;
const font = '"Vazirmatn Variable", Tahoma, sans-serif';

export function extent(pack:Pack) {
  return L.latLngBounds(pack.ring.map(([x,y])=>L.latLng(y,x)));
}

function tileNames(view:L.LatLngBounds, zoom:number, pack:Pack) {
  const z = zoom < 9.65 ? 8 : zoom < 11.65 ? 10 : 12;
  const size = 180/2**z;
  const box = extent(pack);
  const west = Math.max(view.getWest(),box.getWest()), east = Math.min(view.getEast(),box.getEast());
  const south = Math.max(view.getSouth(),box.getSouth()), north = Math.min(view.getNorth(),box.getNorth());
  const names:string[] = [];
  if (west >= east || south >= north) return names;
  for (let y=Math.floor((90-north)/size);y<Math.ceil((90-south)/size);y++)
    for (let x=Math.floor((west+180)/size);x<Math.ceil((east+180)/size);x++)
      names.push('/streets/'+pack.id+'/'+z+'/'+x+'/'+y+'.json');
  return names;
}

function grid(ctx:Context,{origin,scale,width,height}:View) {
  ctx.fillStyle='#182b3b';
  ctx.fillRect(0,0,width,height);
  const raw=135/scale;
  const unit=10**Math.floor(Math.log10(raw));
  const step=[1,2,5,10].find(n=>unit*n>=raw)!*unit;
  const digits=Math.max(0,Math.round(-Math.log10(unit)));
  ctx.strokeStyle='#30485b';
  ctx.fillStyle='#8eaabb';
  ctx.font='11px monospace';
  ctx.textAlign='left';
  ctx.beginPath();
  for (let x=Math.ceil(-origin.x/scale/step)*step; origin.x+x*scale<width; x+=step) {
    const px=origin.x+x*scale;
    ctx.moveTo(px,0);ctx.lineTo(px,height);
    ctx.fillText(Math.abs(x).toFixed(digits)+'°'+(x<0?'W':'E'),px+6,23);
  }
  for (let y=Math.floor(origin.y/scale/step)*step; origin.y-y*scale<height; y-=step) {
    const py=origin.y-y*scale;
    ctx.moveTo(0,py);ctx.lineTo(width,py);
    ctx.fillText(Math.abs(y).toFixed(digits)+'°'+(y<0?'S':'N'),width-75,py-6);
  }
  ctx.stroke();
}

function captions(ctx:Context, labels:Caption[], {width,height,zoom}:View) {
  const used=new Set<string>();
  const occupied=new Set<number>();
  ctx.lineJoin='round';
  ctx.textAlign='center';
  ctx.textBaseline='middle';
  ctx.direction='rtl';
  labels.sort((a,b)=>b.kind-a.kind || b.span-a.span);
  for (const {kind,x,y,text,angle,span} of labels) {
    if (used.has(text) || x<25 || y<14 || x>width-25 || y>height-15) continue;
    const place=kind>=13;
    const size=place ? (kind>=15?17:14) : (zoom>14?13:12);
    ctx.font=(place?'700 ':'500 ')+size+'px '+font;
    const w=ctx.measureText(text).width/2+5;
    if (!place && span < w*1.65) continue;
    const dx=Math.abs(Math.cos(angle))*w+9, dy=Math.abs(Math.sin(angle))*w+10;
    const cells:number[]=[];
    for(let i=Math.floor((x-dx)/16); i<=Math.floor((x+dx)/16); i++)
      for(let j=Math.floor((y-dy)/16);j<=Math.floor((y+dy)/16);j++) cells.push(i*65536+j);
    if(cells.some(c=>occupied.has(c))) continue;
    for (const c of cells) occupied.add(c);
    used.add(text);
    ctx.save();
    ctx.direction=/[\u0590-\u08ff]/u.test(text)?'rtl':'ltr';
    ctx.translate(x,y);
    ctx.rotate(angle);
    ctx.strokeStyle='#faf9f4';
    ctx.lineWidth=3.5;
    ctx.strokeText(text,0,0);
    ctx.fillStyle=place?'#26364b':'#53515c';
    ctx.fillText(text,0,0);
    ctx.restore();
  }
}

function paint(ctx:Context,frame:View,pack:Pack,tiles:Feature[][]) {
  const {width,height,zoom,origin,scale}=frame;
  const paths=Array.from({length:13},()=>new Path2D());
  const labels:Caption[]=[];
  const colors=['#dfdeda','#edd8cc','#b2d6ac','#7ebed9','#7ebed9','#86c5dc',
                '#f7f6f0','#fffefa','#fffdf4','#ffdfa0','#ffd079','#ffb670','#f49975'];
  const thickness=[0,0,0,0,3,1.3,1.3,2,2.8,3.5,4.4,5.5,6.4];
  const factor=Math.min(3.4, Math.max(.45,2**((zoom-12)*.44)));
  const mask=new Path2D();
  for(const [lon,lat] of pack.ring) mask.lineTo(origin.x+lon*scale,origin.y-lat*scale);
  mask.closePath();
  ctx.save();
  ctx.clip(mask);
  ctx.fillStyle='#f2efe7';
  ctx.fillRect(0,0,width,height);
  for(const tile of tiles) for (const [kind,name,rings] of tile) {
    if (!Number.isInteger(kind) || kind<0 || kind>16 || typeof name!=='string') throw Error();
    const polygon=kind<4;
    const path=polygon?new Path2D():paths[kind];
    for(const coords of rings) {
      let lon=0, lat=0, px=0, py=0;
      let longest=0, cx=0, cy=0, angle=0;
      for(let j=0;j<coords.length;j+=2) {
        lon+=coords[j];lat+=coords[j+1];
        const x=origin.x+lon*scale/1e6, y=origin.y-lat*scale/1e6;
        if (kind>=13) {
          labels.push({kind,text:name,x,y,angle:0,span:0});
          break;
        }
        if (!j) path.moveTo(x,y);
        else {
          path.lineTo(x,y);
          if (name && kind>=7 && zoom>=11) {
            const span=Math.hypot(x-px,y-py);
            if (span>longest && x+px>0 && x+px<width*2 && y+py>0 && y+py<height*2) {
              longest=span;cx=(x+px)/2;cy=(y+py)/2;
              angle=Math.atan((y-py)/(x-px));
            }
          }
        }
        px=x;py=y;
      }
      if(polygon) path.closePath();
      if(longest>20) labels.push({text:name,kind,x:cx,y:cy,angle,span:longest});
    }
    if(polygon) {
      ctx.fillStyle=colors[kind];
      ctx.fill(path,'evenodd');
    }
  }
  ctx.lineJoin=ctx.lineCap='round';
  for(let k=4;k<=12;k++) {
    const w=Math.max(.6,thickness[k]*factor);
    if(k>=7 && w>1.4) {
      ctx.strokeStyle=k<9?'#cfcac1':'#d6a65d';
      ctx.lineWidth=w+1.6;
      ctx.stroke(paths[k]);
    }
    ctx.strokeStyle=colors[k];
    ctx.lineWidth=w;
    ctx.stroke(paths[k]);
  }
  captions(ctx,labels,frame);
  ctx.restore();
}

// Draw at the actual fractional zoom and display density. Tile coordinates and
// the AOI, archive and Shapefile layers all use Leaflet's EPSG:4326 projection.
export function addStreets(map:L.Map, ready:(maps:Pack[],world:Planet | undefined,warning:string)=>void, status:(text:string,showingStreets:boolean)=>void) {
  const pane=map.createPane('streets');
  pane.style.zIndex='370';
  pane.style.pointerEvents='none';
  const canvas=L.DomUtil.create('canvas','leaflet-zoom-animated street-canvas',pane);
  const ctx=canvas.getContext('2d')!;
  let packs:Pack[]=[], broken=false, closed=false;
  let planet:Planet|undefined;
  let pending:AbortController|undefined;
  let last:L.LatLng|undefined, lastZoom=0;
  const cache=new Map<string,Feature[]>();
  let cachedBytes=0;
  async function load(url:string,signal:AbortSignal) {
    const cached=cache.get(url);
    if(cached) return cached;
    const response=await fetch(url,{signal});
    if(!response.ok) throw Error();
    const rows:Feature[]=await response.json();
    if(!Array.isArray(rows) || rows.length>120000) throw Error();
    if (!signal.aborted) {
      const size=Number(response.headers.get('Content-Length'));
      if(cache.size>=64 || cachedBytes+size>16*1024**2) {cache.clear();cachedBytes=0;}
      cache.set(url,rows);
      cachedBytes+=size;
    }
    return rows;
  }
  async function redraw() {
    pending?.abort();
    const zoom=map.getZoom();
    const near=zoom>=NEAR && !map.getContainer().classList.contains('custom-base');
    map.getContainer().classList.toggle('near',near);
    canvas.hidden=!near;
    if(!near){status('',false);last=undefined;return;}
    const request=pending=new AbortController();
    const {x:width,y:height}=map.getSize();
    if(!width || !height) return;
    if (last) L.DomUtil.setTransform(canvas,map.latLngToLayerPoint(last),map.getZoomScale(zoom,lastZoom));
    const frame={zoom,width,height,origin:map.latLngToContainerPoint([0,0]),scale:map.options.crs!.scale(zoom)/180};
    const active=packs.map(pack=>({pack,urls:tileNames(map.getBounds(),zoom,pack)})).filter(it=>it.urls.length);
    let world:Awaited<ReturnType<typeof loadWorld>>=[];
    let layers:{pack:Pack;tiles:Feature[][]}[]=[];
    let failure=false;
    try {
      if(planet) world=await loadWorld(planet,map.getBounds(),zoom,request.signal);
      if(!world.some(t=>t.bytes)) layers=await Promise.all(active.map(async ({pack,urls})=>({
        pack,tiles:await Promise.all(urls.map(url=>load(url,request.signal))),
      })));
    } catch {failure=true;}
    if(request.signal.aborted || closed) return;
    const ratio=Math.min(2,window.devicePixelRatio||1,4096/width,4096/height);
    canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
    canvas.style.width=width+'px';canvas.style.height=height+'px';
    last=map.containerPointToLatLng([0,0]);lastZoom=zoom;
    L.DomUtil.setPosition(canvas,map.containerPointToLayerPoint([0,0]));
    ctx.scale(ratio,ratio);
    if (!map.getContainer().classList.contains('satellite-base')) grid(ctx,frame);
    const visible:string[]=[];
    delete canvas.dataset.roads;
    delete canvas.dataset.buildings;
    try {
      if (planet && world.some(t=>t.bytes)) {
        captions(ctx,drawWorld(ctx,frame,world),frame);
        visible.push(planet.full?'جهان':'برش محلی');
      }
      for(const {pack,tiles} of layers.reverse()) {
        if(!tiles.some(tile=>tile.length)) continue;
        paint(ctx,frame,pack,tiles);
        visible.push(pack.title);
      }
    } catch {failure=true;}
    canvas.dataset.zoom=String(zoom);
    status(failure ? 'خطای خواندن نقشه • فایل را دوباره بررسی کنید' : visible.length ? 'خیابان‌ها · '+visible.join('، ')
      : broken ? 'بستهٔ نقشه خوانده نشد' : 'جزئیات محلی این کادر موجود نیست', visible.length>0);
  }
  function animate(e:L.ZoomAnimEvent) {
    if (!last) return;
    const offset=map.project(last,e.zoom).subtract(map.project(e.center,e.zoom)).add(map.getSize().divideBy(2))
      .add(map.containerPointToLayerPoint([0,0]));
    L.DomUtil.setTransform(canvas,offset,map.getZoomScale(e.zoom,lastZoom));
  }
  function followZoom() {
    if (last) L.DomUtil.setTransform(canvas,map.latLngToLayerPoint(last),map.getZoomScale(map.getZoom(),lastZoom));
  }
  map.on('moveend resize basemapchange',redraw);
  map.on('zoom',followZoom);
  map.on('zoomanim',animate);
  void redraw();
  let generation=0;
  function configure() {
    const id=++generation;
    fetch('/streets').then(r=>r.json()).then(data=>{
      if(closed || generation!==id) return;
      packs=data.maps;broken=!!data.errors;
      planet=data.planet?.key ? data.planet : undefined;
      ready(packs,planet,data.planet?.error||'');
      void redraw();
    }).catch(()=>{if(!closed && generation===id){broken=true;void redraw();}});
  }
  configure();
  window.addEventListener('planet-change',configure);
  return ()=>{
    closed=true;pending?.abort();map.off('moveend resize basemapchange',redraw);map.off('zoomanim',animate);
    map.off('zoom',followZoom);
    window.removeEventListener('planet-change',configure);canvas.remove();
  };
}
