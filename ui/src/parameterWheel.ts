// Prevent the browser's implicit spin/selection without blurring the field,
// losing a partially typed value or replacing native keyboard controls.
const inputs = new Set(['number','range','date','time','datetime-local','month','week']);
const hasOpen = CSS.supports('selector(:open)');

function isParameter(el: Element) {
  if (el instanceof HTMLSelectElement) {
    // Let the browser scroll open popups and multi-row list boxes.
    if (el.multiple || el.size>1) return false;
  } else if (!(el instanceof HTMLInputElement && inputs.has(el.type))) return false;
  return !(hasOpen && el.matches(':open'));
}

// A cancelled wheel event no longer scrolls its ancestors. Route each axis
// to the first pane with room in that direction, including RTL scrollLeft.
// Keep subpixel trackpad motion on browsers that round scroll positions.
const residue = new WeakMap<Element, {x:number;y:number}>();
function move(el: Element, axis:'x'|'y', delta:number, mode:number) {
  const y=axis==='y';
  for (let pane=el.parentElement;pane;pane=pane.parentElement) {
    const style=getComputedStyle(pane);
    const overflow=y?style.overflowY:style.overflowX;
    if (overflow==='auto'||overflow==='scroll'||(pane===document.scrollingElement && overflow==='visible')) {
      const extent=y?pane.clientHeight:pane.clientWidth;
      const limit=(y?pane.scrollHeight:pane.scrollWidth)-extent;
      const pos=y?pane.scrollTop:pane.scrollLeft;
      const start=!y && style.direction==='rtl' ? -limit : 0;
      if (limit>0 && (delta<0 ? pos>start : pos<start+limit)) {
        const unit=mode===WheelEvent.DOM_DELTA_LINE ? parseFloat(style.lineHeight)||16 :
          mode===WheelEvent.DOM_DELTA_PAGE ? extent : 1;
        const rest=residue.get(pane)??{x:0,y:0};
        const amount=delta*unit+rest[axis];
        pane.scrollBy({top:y?amount:0,left:y?0:amount,behavior:'instant'});
        const error=amount-((y?pane.scrollTop:pane.scrollLeft)-pos);
        rest[axis]=Math.abs(error)<1 ? error : 0;
        residue.set(pane,rest);
        return;
      }
      if (['contain','none'].includes(y?style.overscrollBehaviorY:style.overscrollBehaviorX)) return;
    }
    if (pane instanceof HTMLDialogElement) return;
  }
}

export function parameterWheel(event: WheelEvent) {
  const field=event.target;
  if (!(field instanceof Element) || !isParameter(field) || event.defaultPrevented) return;
  event.preventDefault();
  event.stopPropagation();
  const {deltaMode,deltaX,deltaY}=event;
  const sideways=event.shiftKey && !deltaX;
  if (deltaX || sideways) move(field,'x',sideways?deltaY:deltaX,deltaMode);
  if (deltaY && !sideways) move(field,'y',deltaY,deltaMode);
}
