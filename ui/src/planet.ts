import {VectorTile} from '@mapbox/vector-tile';
import {PbfReader} from 'pbf';
import type L from 'leaflet';
import type {Caption, View} from './streets';

export type Planet = {key:string; size:number; path:string; version:string; min:number; max:number; full:boolean};
type Cell = {z:number; x:number; y:number; bytes?:Uint8Array};
const limit=85.0511287798066;
const deg=180/Math.PI;
const latitude=(y:number)=>deg*Math.atan(Math.sinh(Math.PI*(1-2*y)));
const mercator=(lat:number)=>(1-Math.asinh(Math.tan(lat/deg))/Math.PI)/2;

// Leaflet uses plate carrée in this app, not the spherical Mercator of MVT.
// Cover the geographic viewport, then inverse-project every vertex when painting.
export function cells(bounds:L.LatLngBounds,zoom:number,planet:Planet) {
  const north=Math.min(limit,bounds.getNorth()), south=Math.max(-limit,bounds.getSouth());
  const west=Math.max(-180,bounds.getWest()), east=Math.min(180,bounds.getEast());
  if (north<=south || west>=east) return [];
  for (let z=Math.min(Math.round(zoom),planet.max);z>=planet.min;z--) {
    const n=2**z;
    const x0=Math.floor(n*(west+180)/360), x1=Math.ceil(n*(east+180)/360);
    const y0=Math.max(0,Math.floor(n*mercator(north))), y1=Math.min(n,Math.ceil(n*mercator(south)));
    if ((x1-x0)*(y1-y0)>48) continue;
    const result:Cell[]=[];
    for (let y=y0;y<y1;y++) for(let x=x0;x<x1;x++) result.push({x,y,z});
    return result;
  }
  return [];
}

export async function loadWorld(planet:Planet,bounds:L.LatLngBounds,zoom:number,signal:AbortSignal) {
  const tiles=cells(bounds,zoom,planet);
  let budget=32*1024**2, next=0;
  async function worker() {
    while(next<tiles.length && !signal.aborted) {
      const tile=tiles[next++];
      const {z,x,y}=tile;
      const res=await fetch('/planet/'+planet.key+'/'+z+'/'+x+'/'+y,{signal});
      if (res.status===204) continue;
      if (!res.ok) throw new Error();
      budget-=Number(res.headers.get('Content-Length'));
      if (budget<0) throw new Error();
      tile.bytes=new Uint8Array(await res.arrayBuffer());
    }
  }
  await Promise.all(Array.from({length:4},worker));
  return tiles;
}

const surfaces:Record<string,string>={
  forest:'#b6d5b5',wood:'#b6d5b5',park:'#b4daad',grass:'#c9e4b8',garden:'#bedeb2',
  cemetery:'#cbdcc7',pitch:'#abd6b1',recreation_ground:'#bee0ae',protected_area:'#bedfbb',
  national_park:'#c5e3c1',wetland:'#add9d1',nature_reserve:'#cae2b6',orchard:'#c9e0ac',
  beach:'#f6e4ac',sand:'#f1dfba',pedestrian:'#e5e2d6',residential:'#eae7df',
  industrial:'#dfdce1',commercial:'#f0e0d7',retail:'#f1ddd5',hospital:'#f0d7d8',
  university:'#e5dfca',school:'#efe5cb',aerodrome:'#dcdce4',parking:'#e1ded7',
};
const classes:Record<string,number>={motorway:6,trunk:5,primary:4,secondary:3,tertiary:2,
  residential:1,living_street:1,unclassified:1,service:0};
const widths=[1.3,2,2.7,3.5,4.5,5.4,6.5];
const roads=['#fffdf9','#fff','#fffefa','#ffe8ae','#ffd083','#ffba78','#fb9b72'];
const water='#7fbfda';

export function drawWorld(ctx:CanvasRenderingContext2D,view:View,tiles:Cell[]) {
  const {scale,origin,width,height,zoom}=view;
  const labels:Caption[]=[];
  const factor=Math.min(3.15,Math.max(.46,2**((zoom-12)*.42)));
  let roadsDrawn=0,buildings=0;
  const pen=(path:Path2D,color:string,size:number)=>{
    ctx.strokeStyle=color;ctx.lineWidth=size;ctx.stroke(path);
  };
  for(const {x,y,z,bytes} of tiles) {
    if (!bytes) continue;
    const layers=new VectorTile(new PbfReader(bytes)).layers;
    const n=2**z;
    const left=origin.x+scale*(x*360/n-180), right=left+360*scale/n;
    const top=origin.y-scale*latitude(y/n), bottom=origin.y-scale*latitude((y+1)/n);
    ctx.save();
    try {
      // Buffered geometries extend past tile bounds. Clip once per tile.
      ctx.beginPath();ctx.rect(left-.35,top-.35,right-left+.7,bottom-top+.7);ctx.clip();
      ctx.fillStyle=layers.earth?'#f5f1e9':water;
      ctx.fillRect(left-1,top-1,right-left+2,bottom-top+2);
      ctx.lineJoin=ctx.lineCap='round';
      const lines=widths.map(()=>new Path2D());
      const rail=new Path2D(), foot=new Path2D(), borders=new Path2D(), blocks=new Path2D();
      for (const name of ['landuse','water','buildings','roads','boundaries','places','pois']) {
        const layer=layers[name];
        if(!layer || (name==='buildings' && zoom<13) || (name==='pois' && zoom<14)) continue;
        if(layer.length>100000 || !layer.extent) throw Error();
        for(let i=0;i<layer.length;i++) {
          const feature=layer.feature(i);
          const tags=feature.properties;
          const kind=String(tags.kind), detail=String(tags.kind_detail).replace(/_link$/,'');
          if (Number(tags.min_zoom)>zoom+1.5) continue;
          if (name==='buildings' && feature.type!==3) continue;
          if (name==='landuse' && !Object.hasOwn(surfaces,kind)) continue;
          if (name==='pois' && !['station','museum','hospital','attraction','university','park','library','townhall','stadium'].includes(kind)) continue;
          const text=String(tags['name:fa']||tags.name||tags['name:en']||tags.ref||'').slice(0,96);
          const isPoint=feature.type===1;
          if(isPoint && (!text || !['pois','places'].includes(name))) continue;
          const type=Object.hasOwn(classes,detail) ? classes[detail] : kind==='highway'?5:kind==='major_road'?3:1;
          let path:Path2D;
          if(name==='roads') {
            roadsDrawn++;
            path=kind==='rail'?rail:kind==='path'?foot:lines[type];
          } else if(name==='buildings') {buildings++;path=blocks;}
          else if(name==='boundaries') path=borders;
          else path=new Path2D();
          for (const ring of feature.loadGeometry()) {
            let px=0,py=0,best=0,cx=0,cy=0,angle=0;
            for(let j=0;j<ring.length;j++) {
              const p=ring[j];
              const a=left+(right-left)*p.x/layer.extent;
              const b=origin.y-scale*latitude((y+p.y/layer.extent)/n);
              if(isPoint) {
                const importance=name==='pois'?13:kind==='locality'?16:15;
                labels.push({kind:importance,x:a,y:b,angle:0,text,span:0});
                break;
              }
              if(j===0) path.moveTo(a,b);
              else {
                path.lineTo(a,b);
                if(name==='roads' && text && zoom>=11) {
                  const length=Math.hypot(a-px,b-py);
                  if(length>best && a+px>0 && a+px<2*width && b+py>0 && b+py<2*height) {
                    best=length;cx=(a+px)/2;cy=(b+py)/2;angle=Math.atan((b-py)/(a-px));
                  }
                }
              }
              px=a;py=b;
            }
            if (feature.type===3) path.closePath();
            if(best>20) labels.push({kind:type+6,text,x:cx,y:cy,span:best,angle});
          }
          if(name==='landuse' || name==='water') {
            if(feature.type===3) {
              ctx.fillStyle=name==='water'?water:surfaces[kind];
              ctx.fill(path,'evenodd');
            } else if (name==='water') pen(path,water,(kind==='river'?2:1)*factor);
          }
        }
      }
      ctx.fillStyle='#d8cec0';ctx.fill(blocks);
      if(zoom>=14.5) pen(blocks,'#c1b8aa',.55);
      ctx.setLineDash([3,3]);pen(foot,'#bea78c',1.15);pen(rail,'#939499',1.6);ctx.setLineDash([]);
      for(let k=0;k<lines.length;k++) {
        const w=widths[k]*factor;
        if(w>1.3) pen(lines[k],k<3?'#cbc5b9':'#d2a069',w+1.4);
        pen(lines[k],roads[k],w);
      }
      ctx.setLineDash([7,5]);pen(borders,'#a086a5',1);
    } finally {ctx.restore();}
  }
  ctx.canvas.dataset.roads=String(roadsDrawn);
  ctx.canvas.dataset.buildings=String(buildings);
  return labels;
}
