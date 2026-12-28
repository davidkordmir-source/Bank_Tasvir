import L from 'leaflet';
import type {Basemap} from './BasemapDialog';

export const world: L.LatLngBoundsExpression = [[-90,-180],[90,180]];
export function rasterBounds({bounds:[w,s,e,n]}: Basemap) {
  return L.latLngBounds([s,w],[n,e]);
}

// Raster tiles require a reprojection on the local server. Leave room for
// catalog and vector requests, and drop queued tiles on pan or zoom.
class RasterTiles extends L.TileLayer {
  private queue = new Map<HTMLElement, () => void>();
  private loading = new Set<HTMLElement>();

  constructor(url: string, options: L.TileLayerOptions) {
    super(url,options);
    this.on('tileabort tileunload', event => {
      const {tile} = event as L.TileEvent;
      this.queue.delete(tile);
      if (this.loading.delete(tile)) queueMicrotask(() => this.next());
    });
  }

  private next() {
    for (const [image,start] of this.queue) {
      if (this.loading.size >= 3) break;
      this.queue.delete(image);
      this.loading.add(image);
      start();
    }
  }

  protected createTile(coords: L.Coords, done: L.DoneCallback) {
    const tile = document.createElement('img');
    tile.alt = '';
    const url = this.getTileUrl(coords);
    const finish = (error?: Error) => {
      if (!this.loading.delete(tile)) return;
      if (tile.getAttribute('src') === url) done(error,tile);
      this.next();
    };
    tile.addEventListener('load', () => finish(), {once:true});
    tile.addEventListener('error', () => finish(new Error('خواندن کاشی ممکن نشد.')), {once:true});
    this.queue.set(tile, () => {tile.src = url;});
    this.next();
    return tile;
  }
}

export function satellite(base: Basemap) {
  const layer = new RasterTiles('/basemap/'+encodeURIComponent(base.key)+'/{z}/{x}/{y}.png', {
    className: 'satellite-tiles', bounds:rasterBounds(base), noWrap:true,
    // Blue Marble reaches its native resolution around z7.4. Reuse its
    // finest tiles for deeper zooms instead of requesting more resamples.
    maxZoom:22, maxNativeZoom:base.custom ? 22 : 8, updateWhenZooming:false, updateWhenIdle:true,
    keepBuffer:2, zIndex:2, opacity:0,
  });
  // Reveal the first frame together, so terrain never shows through in patches.
  layer.once('load', () => layer.setOpacity(1));
  return layer;
}

export function relief() {
  const tiles = L.tileLayer('/atlas/r/{z}/{x}/{y}.webp', {
    className:'relief-tiles', bounds:world, noWrap:true, maxNativeZoom:5,
    maxZoom:22, updateWhenZooming:false, updateWhenIdle:true, keepBuffer:1,
  });
  // Hide subpixel seams during fractional zoom.
  tiles.on('tileloadstart', (e: L.TileEvent) => {
    if (e.coords.z < 5) e.tile.style.width = e.tile.style.height = '257px';
  });
  return tiles;
}

const styles = [
  {color:'#ddedf1',weight:1.25,opacity:.84},
  {color:'#ffe1a3',weight:1.55,opacity:.98},
  {color:'#65d1ee',weight:1.15,opacity:.9},
  {color:'#63c4ef',weight:1.05,opacity:.87},
];

function decode(line: number[]): L.LatLngTuple[] {
  const points: L.LatLngTuple[] = [];
  let x = 0, y = 0;
  for (let i=0; i<line.length; i+=2) {
    x += line[i];
    y += line[i+1];
    points.push([y/100000, x/100000]);
  }
  return points;
}

export type Borders = {countries:boolean; provinces:boolean};

function cells(map: L.Map, borders:Borders) {
  const view = map.getBounds();
  const zoom = map.getZoom();
  const z = zoom < 2.5 ? 0 : zoom < 4.5 ? 2 : zoom < 6.5 ? 4 : 5;
  const size = 180 / 2**z;
  const names = [];
  const physical = !map.getContainer().classList.contains('satellite-base');
  const boundaries = borders.countries || (borders.provinces && zoom >= 4.5);
  for (let y=Math.max(0, Math.floor((90-view.getNorth())/size));
    y<Math.min(2**z, Math.ceil((90-view.getSouth())/size)); y++) {
    for (let x=Math.max(0, Math.floor((view.getWest()+180)/size));
      x<Math.min(2**(z+1), Math.ceil((view.getEast()+180)/size)); x++) {
      const id = z+'/'+x+'/'+y+'.json';
      if (physical) names.push('/atlas/v/'+id);
      if (boundaries) names.push('/atlas/b/'+id);
    }
  }
  return names;
}

// Keep the old vector layer during a zoom, then replace only changed cells.
// The browser caches compressed tiles independently of catalog queries.
export function addLinework(map: L.Map, settings:()=>Borders, onError: () => void) {
  function surface(name:string,index:number) {
    const pane = map.createPane(name);
    pane.style.zIndex = String(index);
    pane.style.pointerEvents = 'none';
    return {pane,renderer:L.canvas({pane:name,padding:.25}).addTo(map)};
  }
  const {renderer} = surface('cartography',350);
  const local = surface('province',377);
  const national = surface('country',378);
  const shown = new Map<string,L.LayerGroup>();
  let pending: AbortController | undefined;
  async function redraw() {
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    const borders = settings();
    local.pane.hidden = !borders.provinces || map.getZoom()<4.5;
    national.pane.hidden = !borders.countries;
    const wanted = cells(map, borders);
    try {
      const added = await Promise.all(wanted.filter(name => !shown.has(name)).map(async name => {
        const response = await fetch(name,{signal:controller.signal});
        if (!response.ok) throw new Error();
        const data: number[][][] = await response.json();
        const group = L.layerGroup();
        const boundary = name.startsWith('/atlas/b/');
        const overview = name.split('/')[3]==='0';
        data.forEach((lines,i) => {
          if (!lines.length || (!boundary && (i === 1 || (i === 3 && overview)))) return;
          const points = lines.filter(line=>line.length>=4).map(decode);
          const options = {renderer,interactive:false,smoothFactor:.55};
          if (boundary) {
            const edge = {...options, renderer:i ? local.renderer : national.renderer,
              dashArray:i ? '4 4' : undefined};
            L.polyline(points,{...edge,color:'#0b2031',weight:i ? 2.6 : overview ? 2 : 3.1,opacity:.76}).addTo(group);
            L.polyline(points,{...edge,color:i ? '#c0f1ff' : '#ffe1a3',
              weight:i ? 1.2 : overview ? 1 : 1.55,opacity:.98}).addTo(group);
            return;
          }
          if (i===0) L.polyline(points,{...options,color:'#142735',weight:2.4,opacity:.76}).addTo(group);
          const style = {...styles[i]};
          if (overview) style.weight *= .72;
          if (i >= 2 && name.startsWith('/atlas/v/2/')) style.opacity = .55;
          L.polyline(points,{...options,...style}).addTo(group);
        });
        return {name,group};
      }));
      if (controller.signal.aborted) return;
      for (const [key,group] of shown) if (!wanted.includes(key)) {
        group.remove();
        shown.delete(key);
      }
      for (const {name,group} of added) shown.set(name,group.addTo(map));
    } catch {
      if (!controller.signal.aborted) onError();
    }
  }
  map.on('moveend basemapchange boundarychange',redraw);
  void redraw();
  return () => {pending?.abort(); map.off('moveend basemapchange boundarychange',redraw);};
}
