import {reducedMotion} from './dream';
import L from 'leaflet';

// One target for the wheel, trackpad and zoom buttons. Leaflet's regular wheel
// handler ignores deltas while the CSS zoom transition is in progress.
export function mapMotion(map: L.Map) {
  const container = map.getContainer();
  let target = map.getZoom();
  let pointer: L.Point | undefined;
  let frame = 0;

  function applyMotion() {
    const reduced=reducedMotion();
    map.options.inertia = !reduced;
    map.options.zoomAnimation = !reduced;
    if (reduced) map.stop();
  }
  function settle() {
    if (!frame) target = map.getZoom();
  }
  function move() {
    frame = 0;
    const half = map.getSize().divideBy(2);
    const anchor = pointer ?? half;
    // Keep the ground under the cursor fixed, constrained to the world edges.
    const center = map.project(map.containerPointToLatLng(anchor), target).add(half).subtract(anchor);
    const bounds = map.getPixelWorldBounds(target);
    center.x = Math.min(bounds.max!.x-half.x, Math.max(bounds.min!.x+half.x, center.x));
    center.y = Math.min(bounds.max!.y-half.y, Math.max(bounds.min!.y+half.y, center.y));
    map.flyTo(map.unproject(center, target), target, {duration:.19, animate:!reducedMotion()});
  }
  function zoom(delta: number, anchor?: L.Point) {
    const next = Math.max(map.getMinZoom(), Math.min(map.getMaxZoom(), target + delta));
    if (next === target) return;
    pointer = anchor;
    target = next;
    if (!frame) frame = requestAnimationFrame(move);
  }
  function wheel(e: WheelEvent) {
    if (e.altKey || e.metaKey || !e.deltaY || !map.touchZoom.enabled()) return;
    e.preventDefault();
    const pixels = e.deltaY * (e.deltaMode === 1 ? 18 : e.deltaMode === 2 ? container.clientHeight : 1);
    zoom(Math.max(-2, Math.min(2, -pixels / (e.ctrlKey ? 40 : 135))), map.mouseEventToContainerPoint(e));
  }
  applyMotion();
  map.on('moveend', settle);
  container.addEventListener('wheel', wheel, {passive:false});
  window.addEventListener('atlas:motion', applyMotion);
  return {
    zoom,
    destroy() {
      cancelAnimationFrame(frame);
      map.off('moveend', settle);
      container.removeEventListener('wheel', wheel);
      window.removeEventListener('atlas:motion', applyMotion);
    },
  };
}
