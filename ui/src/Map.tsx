import {reducedMotion} from './dream';
import {useEffect, useRef, useState} from 'react';
import {Check, ChevronDown, Globe2, Crosshair, Layers, MapPinned, Maximize, Minus,
  Minimize, Plus, Scan, X, MapPin, ImagePlus, LocateFixed, Mountain, Map, Satellite} from 'lucide-react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import './boundaries.css';
import {addLinework, type Borders, rasterBounds, relief, satellite, world} from './atlas';
import {Basemap, BasemapDialog} from './BasemapDialog';
import {mapMotion} from './mapMotion';
import type {Coordinate} from './Coordinates';
import type {Categories} from './Districts';
import {addStreets, extent, Pack} from './streets';
import type {Planet} from './planet';
import {PlanetDialog} from './PlanetDialog';
import {Shapes} from './Shapes';
import type {Project} from './Analysis';
import {api, Bounds, Group, num, Photo, sprite} from './model';

type Props = {
  drawRequest:number;
  pin?: Coordinate;
  clearPin:()=>void;
  shortcut:string;
  coordinates:()=>void;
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
  highlighted?: number;
  onHighlight: (id?:number) => void;
  onExpand: () => void;
  onArea: (bounds: string) => void;
  onOpen: (id: number) => void;
  onError: (message: string) => void;
};
const bases = {satellite: 'ماهواره‌ای', terrain: 'نقشهٔ طبیعی', political: 'زمینهٔ تیره'};
const baseIcons = {satellite: Satellite, terrain: Mountain, political: Map};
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
  return Math.log2(Math.max(.5, pixels.x / 512, pixels.y / 256));
}
function resetMap(map: L.Map) {
  const zoom = initialZoom(map);
  map.setMinZoom(zoom);
  map.setView([16, 7], zoom, {animate: false});
}

function belowPin(pos:L.Point, size:L.Point) {
  return pos.y < 64 || (pos.x > size.x - (size.x < 570 ? 315 : 500) && pos.y < 122);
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
function savedBorders():Borders {
  try {
    return {countries:localStorage.getItem('map.countries')!=='false',
      provinces:localStorage.getItem('map.provinces')!=='false'};
  } catch { return {countries:true,provinces:true}; }
}

function drawLabels(map: L.Map, places: Places, labels: L.LayerGroup, groups: Group[], towns: Town[],
                    provinces:Town[], borders:Borders) {
  labels.clearLayers();
  const zoom = map.getZoom();
  const used: L.Point[] = [];
  const pins = groups.map(group => map.latLngToContainerPoint(center(group)));
  const visible = map.getBounds().pad(.1);
  const size = map.getSize();
  const obstructsControl = (pos:L.Point) => pos.x < 42 || pos.x > size.x-42 || pos.y < 6 ||
    pos.y > size.y-27 || (pos.x < 98 && pos.y < 230) || (pos.x > size.x-500 && pos.y < 68) ||
    (pos.x < 230 && pos.y > size.y-65);
  const maxRank = zoom < 1.7 ? 2 : zoom < 2.5 ? 3 : zoom < 4 ? 4 : 7;
  if (borders.countries) for (const {properties: place} of places.features) {
    if (zoom > 6.5 || place.rank > maxRank || !visible.contains([place.y, place.x])) continue;
    const pos = map.latLngToContainerPoint([place.y,place.x]);
    const obstructed = pins.some(pin => {
      if (Math.abs(pos.x - pin.x) > 50) return false;
      const dy = pos.y - pin.y;
      if (groups.length > 24) return Math.abs(dy) < 28;
      if (belowPin(pin,size)) return dy > -12 && dy < 65;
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
    const names: Record<string,string> = {US:'آمریکا',CN:'چین',CD:'کنگو'};
    label.textContent = names[place.iso] ?? place.name;
    L.marker(map.containerPointToLatLng(pos), {
      icon: L.divIcon({html: label, className: 'country-name', iconSize: [100,24]}),
      interactive: false, keyboard: false, pane: 'shadowPane',
    }).addTo(labels);
  }
  if (borders.provinces && zoom >= 4.5) for (const [x,y,name,minZoom] of provinces) {
    if (minZoom > zoom || used.length >= 96) break;
    if (!visible.contains([y,x])) continue;
    const pos = map.latLngToContainerPoint([y,x]);
    if (obstructsControl(pos) || pins.some(pin => Math.abs(pos.x-pin.x)<86 && Math.abs(pos.y-pin.y)<64) ||
        used.some(p => Math.abs(pos.x-p.x)<128 && Math.abs(pos.y-p.y)<29)) continue;
    used.push(pos);
    const node = document.createElement('span');
    node.textContent = name;
    L.marker([y,x], {interactive:false, keyboard:false, pane:'shadowPane',
      icon:L.divIcon({className:'province-name',html:node,iconSize:[122,24]})}).addTo(labels);
  }
  if (zoom < 3.5 || map.getContainer().classList.contains('custom-base')) return;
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
  const [base, setBase] = useState<Base>('satellite');
  const [borders,setBorders] = useState(savedBorders);
  const visibleBorders = useRef(borders);
  function toggleBorder(key:keyof Borders) {
    const next = {...borders,[key]:!borders[key]};
    visibleBorders.current = next;
    setBorders(next);
    try { localStorage.setItem('map.'+key, String(next[key])); } catch { /* Session only. */ }
    mapRef.current?.fire('boundarychange');
    redrawLabels.current();
  }
  const [source,setSource] = useState<Basemap>();
  const [editBase,setEditBase] = useState(false);
  const [tileError,setTileError] = useState(false);
  const [zoom,setZoom] = useState(0);
  const motion = useRef<ReturnType<typeof mapMotion> | null>(null);
  const custom = base === 'satellite' && source?.available && source.custom;
  const BaseIcon = baseIcons[base];
  const [planet,setPlanet]=useState<Planet>();
  const [problem,setProblem]=useState('');
  const [configure,setConfigure]=useState(false);
  const [packs,setPacks] = useState<Pack[]>([]);
  const [detail,setDetail] = useState('');
  const [showingStreets,setShowingStreets] = useState(false);
  const [layers, setLayers] = useState(false);
  const [draw, setDraw] = useState(false);
  useEffect(()=>{if (props.drawRequest) setDraw(true);},[props.drawRequest]);
  const coords = useRef<HTMLSpanElement>(null);
  const callbacks = useRef(props);
  callbacks.current = props;

  function centerPin(pin:Coordinate) {
    const map=mapRef.current!;
    map.stop();
    map.invalidateSize({animate:false,pan:false});
    // Retain a more detailed zoom and let the existing world bounds constrain the view.
    map.setView([pin.lat,pin.lon], Math.max(9,map.getZoom()), {animate:false});
  }

  function showSource(next: Basemap) {
    setSource(next);
    setBase('satellite');
    const map = mapRef.current!;
    if (next.available && next.custom)
      map.fitBounds(rasterBounds(next), {padding:[36,36],maxZoom:22,animate:false});
    else resetMap(map);
  }

  useEffect(() => {
    const reduced = reducedMotion();
    const map = L.map(element.current!, {
      crs: L.CRS.EPSG4326, maxZoom: 22, zoomSnap: 0, zoomDelta: 1, maxBounds: world,
      maxBoundsViscosity: 1, zoomControl: false, attributionControl: false,
      preferCanvas:true, fadeAnimation:false, boxZoom:false, scrollWheelZoom:false,
      zoomAnimation:!reduced, inertia:!reduced, inertiaDeceleration:3000, inertiaMaxSpeed:1500,
    });
    mapRef.current = map;
    resetMap(map);
    motion.current = mapMotion(map);
    const elev = () => setZoom(map.getZoom());
    map.on('zoomend',elev);
    elev();
    L.control.scale({position:'bottomleft',metric:true,imperial:false,maxWidth:94,updateWhenIdle:true}).addTo(map);
    const controller = new AbortController();
    api<Basemap>('basemap',undefined,controller.signal).then(config => {
      if (controller.signal.aborted) return;
      if (config.available && config.custom && !callbacks.current.pin) showSource(config);
      else setSource(config);
    }).catch(() => {if (!controller.signal.aborted) setTileError(true);});
    relief().addTo(map);
    const removeStreets = addStreets(map,(items,current,warning)=>{
      setPacks(items);setPlanet(current);setProblem(warning);
    },(text,visible)=>{setDetail(text);setShowingStreets(visible);});
    const removeLinework = addLinework(map, () => visibleBorders.current, () => callbacks.current.onError('مرزهای محلی بارگذاری نشد.'));
    const labelGroup = L.layerGroup().addTo(map);
    Promise.all([
      fetch('/data/map.json').then(r => r.json() as Promise<Places>),
      fetch('/atlas/cities.json').then(r => r.json() as Promise<Town[]>),
      fetch('/atlas/b/labels.json').then(r => r.json() as Promise<Town[]>),
    ]).then(([places,towns,provinces]) => {
      if (map !== mapRef.current) return;
      places.features.sort((a,b) => a.properties.rank - b.properties.rank);
      redrawLabels.current = () => drawLabels(map, places, labelGroup, groupRef.current,towns,provinces,visibleBorders.current);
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
    let resized = 0;
    const observer = new ResizeObserver(() => {
      if (!element.current?.clientHeight || !element.current.clientWidth) return;
      const wasHome = map.getZoom() <= map.getMinZoom() + .01;
      map.invalidateSize({animate:false,debounceMoveend:true});
      map.setMinZoom(initialZoom(map));
      if (wasHome) {
        cancelAnimationFrame(resized);
        resized = requestAnimationFrame(() => resetMap(map));
      }
    });
    observer.observe(element.current!);
    return () => {
      controller.abort();
      cancelAnimationFrame(resized);
      observer.disconnect();
      motion.current?.destroy();
      removeStreets();
      removeLinework();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current!;
    map.getContainer().classList.toggle('custom-base',!!custom);
    map.getContainer().classList.toggle('satellite-base',base === 'satellite' && !!source?.available);
    map.fire('basemapchange');
    redrawLabels.current();
    if (base !== 'satellite' || !source?.available) return;
    setTileError(false);
    const layer = satellite(source).on('tileerror',()=>setTileError(true)).addTo(map);
    return () => {layer.off('tileerror'); layer.remove();};
  }, [base,source,custom]);

  useEffect(() => {
    const map = mapRef.current!;
    const configure = () => {if (map.getContainer().classList.contains('custom-base')) setBase('terrain');};
    window.addEventListener('planet-change',configure);
    return () => window.removeEventListener('planet-change',configure);
  }, []);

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
          const below = belowPin(map.latLngToContainerPoint(center(group)),map.getSize());
          const marker = L.marker(center(group), {icon: markerIcon(group, groups.length <= 24, below),
            title: group.count > 1 ? num(group.count) + ' تصویر' : group.name,
            riseOnHover: true, alt: group.name,
          }).addTo(markers);
          if (group.count === 1) {
            const node = marker.getElement()!;
            node.dataset.photo = String(group.id);
            node.classList.toggle('linked', group.id === callbacks.current.highlighted);
            marker.on('mouseover focus', () => callbacks.current.onHighlight(group.id));
            marker.on('mouseout blur', () => callbacks.current.onHighlight());
          }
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
    element.current!.querySelectorAll<HTMLElement>('.geo-marker[data-photo]').forEach(node => {
      node.classList.toggle('linked', node.dataset.photo === String(props.highlighted));
    });
  }, [props.highlighted]);

  useEffect(() => {
    if (props.project) {
      const map = mapRef.current!;
      const layer = L.geoJSON(props.project, {interactive:false, style:{color:'#41e4be', weight:2, fillOpacity:.12}}).addTo(map);
      map.fitBounds(layer.getBounds(), {padding:[48,48], maxZoom:22, animate:false});
      return () => {layer.remove();};
    }
    if (!props.bbox) return;
    const layer = rectangles(props.bbox.split(',').map(Number) as Bounds, '#41e4be').addTo(mapRef.current!);
    return () => { layer.remove(); };
  }, [props.bbox,props.project]);

  useEffect(() => {
    const map = mapRef.current!;
    const p = props.focus;
    if (!p || p.mappable !== true || p.manual || p.error || p.lat === null || p.lon === null) return;
    const layer = rectangles([p.west,p.south,p.east,p.north], '#ffcb65').addTo(map);
    if (p.west < p.east && p.north > p.south) {
      map.fitBounds([[p.south,p.west],[p.north,p.east]], {maxZoom: 9, padding:[64,64]});
    } else {
      map.setView([p.lat,p.lon], 6);
    }
    return () => { layer.remove(); };
  }, [props.focus]);

  useEffect(()=>{
    const map=mapRef.current!;
    const pin=props.pin;
    if (!pin) return;
    centerPin(pin);
    const marker=L.marker([pin.lat,pin.lon],{
      icon:L.divIcon({className:'coordinate-marker',iconSize:[16,16],iconAnchor:[8,8]}),
      keyboard:false,interactive:false,zIndexOffset:3000,
    }).addTo(map);
    return ()=>{marker.remove();};
  },[props.pin]);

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
    <div className="map" ref={element} role="region" aria-label="نقشهٔ تعاملی" dir="ltr"/>
    <div className="map-tools" aria-label="کنترل نقشه">
      <div className="map-block">
        <button title="بزرگ‌نمایی" disabled={zoom >= 22} onClick={() => motion.current?.zoom(1)}><Plus/></button>
        <button title="کوچک‌نمایی" disabled={zoom <= (mapRef.current?.getMinZoom() ?? 0)}
          onClick={() => motion.current?.zoom(-1)}><Minus/></button>
      </div>
      <div className="map-block">
        <button title="نمای جهان" onClick={() => resetMap(mapRef.current!)}><Globe2/></button>
        {custom && <button title="نمای کامل تصویر محلی" onClick={()=>showSource(source)}><LocateFixed/></button>}
        <button disabled={props.picking} aria-pressed={draw} className={draw ? 'chosen' : ''}
          title="جست‌وجو در محدوده" onClick={() => setDraw(!draw)}><Scan/></button>
      </div>
      <div className="map-block">
        <button title={props.expanded ? 'بازگشت به تصاویر' : 'تمام‌صفحه'} onClick={props.onExpand}>
          {props.expanded ? <Minimize/> : <Maximize/>}
        </button>
      </div>
    </div>
    <div className="map-sources">
      <div className="layer-switcher" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setLayers(false); }}
        onKeyDown={e=>{if(e.key==='Escape'){e.stopPropagation();setLayers(false);}}}>
        <button title="نقشه‌های آفلاین" aria-expanded={layers} onClick={() => setLayers(!layers)}>
          <BaseIcon size={17}/>{showingStreets ? "نقشهٔ محلی" : custom ? 'تصویر محلی' : bases[base]}<ChevronDown size={14}/>
        </button>
        {layers && <div className="menu">
          <small>نقشهٔ پایه</small>
          {(Object.keys(bases) as Base[]).map(key => {
            const Icon = baseIcons[key];
            return <button key={key} aria-pressed={key === base} onClick={() => {
              if (key === 'satellite' && source?.available && source.custom) showSource(source);
              else setBase(key);
              setLayers(false);
            }}><Icon size={16}/>{key === 'satellite' && source?.custom ? 'تصویر محلی' : bases[key]}
              {key === base && <Check size={16}/>}</button>;
          })}
          <button onClick={()=>{setLayers(false);setEditBase(true);}}><ImagePlus size={16}/> انتخاب فایل نقشه</button>
          <small>مرزهای تقریبی · Natural Earth</small>
          <button className="boundary-country" aria-pressed={borders.countries}
            onClick={()=>toggleBorder('countries')}>مرز کشورها{borders.countries && <Check size={16}/>}</button>
          <button className="boundary-province" aria-pressed={borders.provinces}
            onClick={()=>toggleBorder('provinces')}>مرز استان‌ها{borders.provinces && <Check size={16}/>}</button>
          {zoom < 4.5 && borders.provinces && <span className="boundary-note">استان‌ها از زوم ۴٫۵ دیده می‌شوند</span>}
          <small>نقشه‌های شهری</small>
          {packs.map(pack=><button key={pack.id} onClick={()=>{
            if (custom) setBase('terrain');
            mapRef.current!.fitBounds(extent(pack),{padding:[30,30],maxZoom:13,animate:false});
            setLayers(false);
          }}><MapPinned size={14}/> گسترهٔ {pack.title}</button>)}
          <button onClick={()=>{
            if (custom) setBase('terrain');
            mapRef.current!.setView([33.32,44.40],12);
            setLayers(false);
          }}><MapPinned size={14}/> خیابان‌های بغداد</button>
        </div>}
      </div>
      <Shapes categories={props.categories} map={mapRef} useArea={props.onProject} picking={props.picking}/>
      <button className={'planet-button'+(planet?' enabled':'')} title="تنظیم نقشهٔ جهان" onClick={()=>{
        setLayers(false);setConfigure(true);
      }}><Layers size={16}/><span>جزئیات جهان</span><small>{problem?'خطای فایل':planet?(planet.full?'فعال':'پوشش محدود'):'غیرفعال'}</small></button>
      <button className="coordinate-open" aria-label="رفتن به مختصات" aria-keyshortcuts={props.shortcut||undefined}
        title={'رفتن به مختصات'+(props.shortcut?' ('+props.shortcut+')':'')} disabled={draw||props.picking} onClick={props.coordinates}>
        <MapPin size={17}/><span>مختصات</span>
      </button>
    </div>
    {props.pin&&<div className="coordinate-pin" role="group" aria-label="نشان موقت">
      <button aria-label="بازگشت به نشان موقت" title={props.pin.decimal} onClick={()=>centerPin(props.pin!)}>
        <MapPin size={15}/><bdi dir="ltr">{props.pin.decimal}</bdi>
      </button>
      <button title="حذف نشان موقت" aria-label="حذف نشان موقت" onClick={props.clearPin}><X size={15}/></button>
    </div>}
    {editBase && <BasemapDialog current={source} windows={props.windows} close={()=>setEditBase(false)} apply={showSource}/>}
    {base === 'satellite' && (source?.error || tileError) &&
      <button className="source-warning" onClick={()=>setEditBase(true)}>تصویر پایه در دسترس نیست • بررسی منبع</button>}
    {configure && <PlanetDialog current={planet} problem={problem} windows={props.windows} close={()=>setConfigure(false)}/>}
    {draw && <div className="draw-message">روی نقشه بکشید تا محدوده انتخاب شود <button onClick={() => setDraw(false)}><X size={15}/></button></div>}
    {props.picking && <div className="draw-message">برای ماشین زمان یک نقطه روی نقشه بزنید <button onClick={() => props.onPick()}><X size={15}/></button></div>}
    <div className="map-position" dir="ltr"><Crosshair size={14}/><span ref={coords} className="coordinates"/>
      <b aria-label={'سطح بزرگ‌نمایی '+num(zoom)}>Z {zoom.toFixed(1)}</b>
    </div>
    {detail && <span className="street-status" role="status">{detail}</span>}
    {showingStreets ? <span className="street-credit" dir="ltr">{planet ? "Protomaps · " : ""}© OpenStreetMap contributors · ODbL · openstreetmap.org/copyright</span>
      : <span className="attribution" dir="ltr">Natural Earth{base === 'satellite' && source?.available && source.attribution && ' · '+source.attribution}</span>}
  </section>;
}
