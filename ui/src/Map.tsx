import {useEffect, useRef, useState} from 'react';
import {Check, ChevronDown, Globe2, Crosshair, Layers, MapPinned, Maximize, Minus, Minimize, Plus, Scan, X} from 'lucide-react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {addLinework, relief, world} from './atlas';
import type {Categories} from './Districts';
import {addStreets, extent, Pack} from './streets';
import type {Planet} from './planet';
import {PlanetDialog} from './PlanetDialog';
import {Shapes} from './Shapes';
import type {Project} from './Analysis';
import {api, Bounds, Group, num, Photo, sprite} from './model';

type Props = {
  windows:boolean;
  categories:Categories;
  query: string;
  onProject: (project:Project) => void;
  bbox: string;
  project?: GeoJSON.Geometry;
  destination: Bounds | null;
  picking: boolean;
  timePick:boolean;
  onPick: (point?: L.LatLng,radius?:number) => void;
  focus: Photo | null;
  expanded: boolean;
  onExpand: () => void;
  onArea: (bounds: string) => void;
  onOpen: (id: number) => void;
  onError: (message: string) => void;
};
const bases = {terrain: 'نقشهٔ طبیعی', satellite: 'ماهواره‌ای', political: 'مرز کشورها'};
type Base = keyof typeof bases;
const center = (g: Group): L.LatLngTuple => [g.lat, g.lon];
const clampLon = (x: number) => Math.max(-180, Math.min(180, x));
const clampLat = (y: number) => Math.max(-90, Math.min(90, y));

function viewport(b: L.LatLngBounds): Bounds {
  return [clampLon(b.getWest()), clampLat(b.getSouth()), clampLon(b.getEast()), clampLat(b.getNorth())];
}
function rectangles([w,s,e,n]: Bounds, color: string) {
  const ranges = w > e ? [[w,180], [-180,e]] : [[w,e]];
  return L.layerGroup(ranges.map(([left,right]) =>
    L.rectangle([[s,left], [n,right]], {weight: 2, color, fillOpacity: .12, dashArray: '6 4', interactive: false})));
}
function initialZoom(map: L.Map) {
  const pixels = map.getSize();
  return Math.log2(Math.max(pixels.x / 512, pixels.y / 256));
}
function resetMap(map: L.Map) {
  const zoom = initialZoom(map);
  map.setMinZoom(zoom);
  map.setView([17, 7], zoom, {animate: false});
}

// The server bins large archives first. Coalesce adjacent bins that would
// overlap on screen, even if they fell on opposite sides of a grid line.
function consolidate(input: Group[], map: L.Map) {
  const output: Group[] = [];
  for (const point of input) {
    const p = map.latLngToLayerPoint(center(point));
    const match = output.find(g => {
      const offset = map.latLngToLayerPoint(center(g)).subtract(p);
      return Math.abs(offset.x) < 70 && Math.abs(offset.y) < 64;
    });
    if (!match) {
      output.push({...point});
      continue;
    }
    const total = match.count + point.count;
    match.lon = (match.lon * match.count + point.lon * point.count) / total;
    match.lat = (match.lat * match.count + point.lat * point.count) / total;
    match.count = total;
    match.min_lon = Math.min(match.min_lon, point.min_lon);
    match.max_lon = Math.max(match.max_lon, point.max_lon);
    match.min_lat = Math.min(match.min_lat, point.min_lat);
    match.max_lat = Math.max(match.max_lat, point.max_lat);
  }
  return output;
}

function markerIcon(group: Group, photos: boolean, below: boolean) {
  const node = document.createElement('span');
  node.className = photos ? 'map-pin' + (below ? ' below' : '') : 'map-count';
  if (photos) {
    const image = document.createElement('span');
    image.className = 'pin-photo';
    if (group.sample !== null) Object.assign(image.style, sprite(group.sample));
    else image.style.backgroundImage = 'url(/api/preview?id=' + group.id + ')';
    node.appendChild(image);
  }
  if (group.count > 1 || !photos) {
    const n = document.createElement('b');
    n.textContent = group.count >= 10000 ? num(Math.floor(group.count/1000)) + 'ه‍' : num(group.count);
    node.appendChild(n);
  }
  return L.divIcon({className: 'geo-marker', html: node, iconSize: photos ? [54, 43] : [38,38],
    iconAnchor: photos ? [27, below ? -12 : 55] : [19,19]});
}

type Places = GeoJSON.FeatureCollection<GeoJSON.Geometry, {
  name: string; x: number; y: number; rank: number; iso: string;
}>;
type Town = [number,number,string,number];
function drawLabels(map: L.Map, places: Places, labels: L.LayerGroup, groups: Group[], towns: Town[]) {
  labels.clearLayers();
  const zoom = map.getZoom();
  const used: L.Point[] = [];
  const pins = groups.map(group => map.latLngToContainerPoint(center(group)));
  const visible = map.getBounds().pad(.1);
  const size = map.getSize();
  const obstructsControl = (pos:L.Point) => pos.x < 42 || pos.x > size.x-42 || pos.y < 6 ||
    pos.y > size.y-27 || (pos.x < 98 && pos.y < 230) || (pos.x > size.x-200 && pos.y < 110) ||
    (pos.x < 230 && pos.y > size.y-65);
  const maxRank = zoom < 1.7 ? 2 : zoom < 2.5 ? 3 : zoom < 4 ? 4 : 7;
  for (const {properties: place} of places.features) {
    if (zoom > 6.5 || place.rank > maxRank || !visible.contains([place.y, place.x])) continue;
    const pos = map.latLngToContainerPoint([place.y,place.x]);
    const obstructed = pins.some(pin => {
      if (Math.abs(pos.x - pin.x) > 50) return false;
      const dy = pos.y - pin.y;
      if (groups.length > 24) return Math.abs(dy) < 28;
      if (pin.y < 64) return dy > -12 && dy < 65;
      if (dy < -66 || dy > 14) return false;
      if (dy < -4) return true;
      pos.y = pin.y + 16;
      return false;
    });
    if (obstructed) continue;
    if (obstructsControl(pos)) continue;
    if (used.some(p => Math.abs(pos.x - p.x) < 85 && Math.abs(pos.y - p.y) < 28)) continue;
    used.push(pos);
    const label = document.createElement('span');
    label.textContent = place.iso === 'US' ? 'آمریکا' : place.iso === 'CN' ? 'چین' : place.name;
    L.marker(map.containerPointToLatLng(pos), {
      icon: L.divIcon({html: label, className: 'country-name', iconSize: [100,24]}),
      interactive: false, keyboard: false, pane: 'shadowPane',
    }).addTo(labels);
  }
  if (zoom < 3.5) return;
  for (const [x,y,name,minZoom] of towns) {
    if (minZoom > zoom+.5 || !visible.contains([y,x])) continue;
    const pos = map.latLngToContainerPoint([y,x]);
    if (obstructsControl(pos) || pins.some(pin => Math.abs(pos.x-pin.x)<80 && Math.abs(pos.y-pin.y)<65) ||
        used.some(p => Math.abs(pos.x-p.x)<85 && Math.abs(pos.y-p.y)<24)) continue;
    used.push(pos);
    const node = document.createElement('span');
    node.textContent = name;
    L.marker([y,x], {interactive:false, keyboard:false, pane:'shadowPane',
      icon:L.divIcon({className:'town-name',html:node,iconAnchor:[50,4],iconSize:[100,25]})}).addTo(labels);
  }
}

export function AtlasMap(props: Props) {
  const element = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const groupRef = useRef<Group[]>([]);
  const redrawLabels = useRef(() => {});
  const [base, setBase] = useState<Base>('terrain');
  const [planet,setPlanet]=useState<Planet>();
  const [problem,setProblem]=useState('');
  const [configure,setConfigure]=useState(false);
  const [packs,setPacks] = useState<Pack[]>([]);
  const [detail,setDetail] = useState('');
  const [layers, setLayers] = useState(false);
  const [draw, setDraw] = useState(false);
  const coords = useRef<HTMLSpanElement>(null);
  const callbacks = useRef(props);
  callbacks.current = props;

  useEffect(() => {
    const map = L.map(element.current!, {
      crs: L.CRS.EPSG4326, maxZoom: 16, zoomSnap: 0, zoomDelta: 1, maxBounds: world,
      maxBoundsViscosity: 1, zoomControl: false, attributionControl: false,
      preferCanvas: true, fadeAnimation: false, boxZoom: false,
    });
    mapRef.current = map;
    resetMap(map);
    const removeStreets = addStreets(map,(items,current,warning)=>{
      setPacks(items);setPlanet(current);setProblem(warning);
    },setDetail);
    const removeLinework = addLinework(map, () => callbacks.current.onError('مرزهای محلی بارگذاری نشد.'));
    const labelGroup = L.layerGroup().addTo(map);
    Promise.all([
      fetch('/data/map.json').then(r => r.json() as Promise<Places>),
      fetch('/atlas/cities.json').then(r => r.json() as Promise<Town[]>),
    ]).then(([places,towns]) => {
      if (map !== mapRef.current) return;
      places.features.sort((a,b) => a.properties.rank - b.properties.rank);
      redrawLabels.current = () => drawLabels(map, places, labelGroup, groupRef.current,towns);
      redrawLabels.current();
    }).catch(() => callbacks.current.onError('نقشهٔ محلی بارگذاری نشد.'));
    const updateCoordinates = ({lat, lng}: L.LatLng) => {
      if (coords.current) coords.current.textContent =
        Math.abs(lat).toFixed(3) + '° ' + (lat >= 0 ? 'N' : 'S') + '   ' +
        Math.abs(lng).toFixed(3) + '° ' + (lng >= 0 ? 'E' : 'W');
    };
    map.on('mousemove', e => updateCoordinates(e.latlng));
    map.on('moveend', () => updateCoordinates(map.getCenter()));
    updateCoordinates(map.getCenter());
    const observer = new ResizeObserver(() => {
      const wasHome = map.getZoom() <= map.getMinZoom() + .01;
      map.invalidateSize({pan: false});
      map.setMinZoom(initialZoom(map));
      if (wasHome) resetMap(map);
    });
    observer.observe(element.current!);
    return () => { observer.disconnect(); removeStreets(); removeLinework(); map.remove(); mapRef.current = null; };
  }, []);

  useEffect(() => {
    const layer = base === 'satellite' ? L.imageOverlay('/data/bmng.jpg', world, {className:'earth'}) : relief();
    layer.addTo(mapRef.current!);
    return () => {layer.remove();};
  }, [base]);

  useEffect(() => {
    const map = mapRef.current!;
    if (!props.destination) return resetMap(map);
    const [w,s,e,n] = props.destination;
    map.fitBounds([[s,w], [n,e]], {maxZoom:5.5, padding:[78,78], animate:false});
  }, [props.destination]);

  useEffect(() => {
    if (!props.picking) return;
    const map = mapRef.current!;
    setDraw(false);
    const select = (e: L.LeafletMouseEvent) => callbacks.current.onPick(e.latlng, Math.max(.0001,Math.min(.04,(map.getBounds().getEast()-map.getBounds().getWest())*.18)));
    const cancel = (e: KeyboardEvent) => {if (e.key === 'Escape') callbacks.current.onPick();};
    map.on('click', select);
    document.addEventListener('keydown', cancel);
    return () => {map.off('click', select); document.removeEventListener('keydown', cancel);};
  }, [props.picking]);

  useEffect(() => {
    const map = mapRef.current!;
    const markers = L.layerGroup().addTo(map);
    let request: AbortController | undefined;
    const refresh = async () => {
      request?.abort();
      request = new AbortController();
      const bounds = viewport(map.getBounds());
      const step = 38 * 180 / map.options.crs!.scale(map.getZoom());
      try {
        const data = await api<Group[]>('map?' + props.query + '&viewport=' + bounds.join(',') +
          '&step=' + step, undefined, request.signal);
        markers.clearLayers();
        const groups = consolidate(data, map);
        groupRef.current = groups;
        redrawLabels.current();
        for (const group of groups) {
          const below = map.latLngToContainerPoint(center(group)).y < 64;
          const marker = L.marker(center(group), {icon: markerIcon(group, groups.length <= 24, below),
            title: group.count > 1 ? num(group.count) + ' تصویر' : group.name,
            riseOnHover: true, alt: group.name,
          }).addTo(markers);
          marker.on('click', () => {
            if (group.count === 1) return callbacks.current.onOpen(group.id);
            if ((group.min_lon === group.max_lon && group.min_lat === group.max_lat) || map.getZoom() >= 15) {
              callbacks.current.onArea([group.min_lon, group.min_lat,group.max_lon,group.max_lat].join(','));
            } else {
              map.fitBounds([[group.min_lat, group.min_lon], [group.max_lat, group.max_lon]],
                {padding: [85,85], maxZoom: Math.min(16, map.getZoom()+5)});
            }
          });
        }
      } catch (e) {
        if ((e as Error).name !== 'AbortError') callbacks.current.onError((e as Error).message);
      }
    };
    map.on('moveend', refresh);
    refresh();
    return () => { request?.abort(); map.off('moveend', refresh); markers.remove(); };
  }, [props.query]);

  useEffect(() => {
    if (props.project) {
      const map = mapRef.current!;
      const layer = L.geoJSON(props.project, {interactive:false, style:{color:'#41e4be', weight:2, fillOpacity:.12}}).addTo(map);
      map.fitBounds(layer.getBounds(), {padding:[48,48], maxZoom:16, animate:false});
      return () => {layer.remove();};
    }
    if (!props.bbox) return;
    const layer = rectangles(props.bbox.split(',').map(Number) as Bounds, '#41e4be').addTo(mapRef.current!);
    return () => { layer.remove(); };
  }, [props.bbox,props.project]);

  useEffect(() => {
    const map = mapRef.current!;
    const p = props.focus;
    if (!p || p.lat === null || p.lon === null) return;
    const layer = rectangles([p.west,p.south,p.east,p.north], '#ffcb65').addTo(map);
    if (p.west < p.east && p.north > p.south) {
      map.fitBounds([[p.south,p.west],[p.north,p.east]], {maxZoom: 9, padding:[64,64]});
    } else {
      map.setView([p.lat,p.lon], 6);
    }
    return () => { layer.remove(); };
  }, [props.focus]);

  useEffect(() => {
    if (!draw) return;
    const map = mapRef.current!;
    const container = map.getContainer();
    map.dragging.disable();
    map.touchZoom.disable();
    let anchor: L.LatLng | undefined;
    let box: L.Rectangle | undefined;
    const down = (e: PointerEvent) => {
      if (e.button !== 0 || anchor) return;
      container.setPointerCapture(e.pointerId);
      anchor = map.mouseEventToLatLng(e);
    };
    const move = (e: PointerEvent) => {
      if (!anchor) return;
      const bounds = L.latLngBounds(anchor, map.mouseEventToLatLng(e));
      if (!box) box = L.rectangle(bounds, {color: '#4af3c6', weight: 2}).addTo(map);
      box.setBounds(bounds);
    };
    const up = () => {
      if (box) callbacks.current.onArea(viewport(box.getBounds()).join(','));
      setDraw(false);
    };
    const cancel = (e: KeyboardEvent) => {if (e.key === 'Escape') setDraw(false);};
    container.addEventListener('pointerdown', down);
    container.addEventListener('pointermove', move);
    container.addEventListener('pointerup', up);
    document.addEventListener('keydown', cancel);
    return () => {
      box?.remove();
      map.dragging.enable();
      map.touchZoom.enable();
      container.removeEventListener('pointerdown', down);
      container.removeEventListener('pointermove', move);
      container.removeEventListener('pointerup', up);
      document.removeEventListener('keydown', cancel);
    };
  }, [draw]);

  return <section className={'atlas ' + base + (draw || props.picking ? ' drawing' : '')} aria-label="نقشه پوشش تصاویر">
    <div className="map" ref={element}/>
    <div className="map-tools">
      <div className="map-block">
        <button title="بزرگ‌نمایی" onClick={() => mapRef.current!.zoomIn()}><Plus/></button>
        <button title="کوچک‌نمایی" onClick={() => mapRef.current!.zoomOut()}><Minus/></button>
      </div>
      <div className="map-block">
        <button title="نمای جهان" onClick={() => resetMap(mapRef.current!)}><Crosshair/></button>
        <button disabled={props.picking} className={draw ? 'chosen' : ''} title="جست‌وجو در محدوده" onClick={() => setDraw(!draw)}><Scan/></button>
      </div>
      <div className="map-block">
        <button title={props.expanded ? 'بازگشت به تصاویر' : 'تمام‌صفحه'} onClick={props.onExpand}>
          {props.expanded ? <Minimize/> : <Maximize/>}
        </button>
      </div>
    </div>
    <Shapes categories={props.categories} map={mapRef} useArea={props.onProject} picking={props.picking}/>
    <div className="layer-switcher" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setLayers(false); }}>
      <button title="نقشه‌های آفلاین" onClick={() => setLayers(!layers)}><Layers size={17}/>{detail ? "نقشهٔ محلی" : bases[base]}<ChevronDown size={14}/></button>
      <button className={'planet-button'+(planet?' enabled':'')} title="تنظیم نقشهٔ جهان" onClick={()=>{
        setLayers(false);setConfigure(true);
      }}><Globe2 size={16}/><span>جزئیات جهان</span>{problem?'خطای فایل':planet?(planet.full?'فعال':'پوشش محدود'):'غیرفعال'}</button>
      {layers && <div className="menu">
        {packs.map(pack=><button key={pack.id} onClick={()=>{
          mapRef.current!.fitBounds(extent(pack),{padding:[30,30],maxZoom:13,animate:false});setLayers(false);
        }}><MapPinned size={14}/> گسترهٔ {pack.title}</button>)}
        <button onClick={()=>{mapRef.current!.setView([33.32,44.40],12);setLayers(false);}}>خیابان‌های بغداد</button>
        <small>نمای دور جهان</small>
        {(Object.keys(bases) as Base[]).map(key =>
        <button key={key} onClick={() => {setBase(key); setLayers(false);}}>{bases[key]}{key === base && <Check size={16}/>}</button>)}</div>}
    </div>
    {configure && <PlanetDialog current={planet} problem={problem} windows={props.windows} close={()=>setConfigure(false)}/>}
    {draw && <div className="draw-message">روی نقشه بکشید تا محدوده انتخاب شود <button onClick={() => setDraw(false)}><X size={15}/></button></div>}
    {props.picking && <div className="draw-message">{props.timePick?'برای ماشین زمان یک نقطه روی نقشه بزنید':'موقعیت تصویر را روی نقشه انتخاب کنید'} <button onClick={() => props.onPick()}><X size={15}/></button></div>}
    <span ref={coords} dir="ltr" className="coordinates"/>
    {detail ? <>
      <span className="street-status" role="status">{detail}</span>
      <span className="street-credit" dir="ltr">{planet ? "Protomaps · " : ""}© OpenStreetMap contributors · ODbL · openstreetmap.org/copyright</span>
    </> : <span className="attribution" dir="ltr">Natural Earth{base === 'satellite' ? ' · NASA' : ''}</span>}
  </section>;
}
