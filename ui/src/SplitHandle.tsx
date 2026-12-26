import {useState} from 'react';

const min = 30, max = 72;
const limit = (n: number) => Math.round(Math.max(min, Math.min(n, max)));

export function SplitHandle() {
  const [height, setHeight] = useState<number>();
  const defaultHeight = () => window.innerWidth < 690 ? 44 : 52;
  const adjust = (element: HTMLDivElement, value?: number) => {
    const next = value === undefined ? undefined : limit(value);
    element.parentElement!.style.setProperty('--map-height', next ? next + '%' : null);
    setHeight(next);
  };
  return <div className="split-handle" tabIndex={0} role="separator" aria-controls="image-catalog"
    title="تغییر ارتفاع نقشه • دو بار کلیک برای بازنشانی" aria-label="ارتفاع نقشه"
    aria-valuemin={min} aria-valuemax={max} aria-valuenow={height ?? defaultHeight()}
    onPointerDown={e => {
      if (e.button === 0) e.currentTarget.setPointerCapture(e.pointerId);
    }}
    onPointerMove={e => {
      if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
      const rect = e.currentTarget.parentElement!.getBoundingClientRect();
      adjust(e.currentTarget, 100*(e.clientY-rect.top)/rect.height);
    }}
    onDoubleClick={e => adjust(e.currentTarget)}
    onKeyDown={e => {
      const current = height ?? defaultHeight();
      switch (e.key) {
        case 'ArrowUp': adjust(e.currentTarget, current-4); break;
        case 'ArrowDown': adjust(e.currentTarget, current+4); break;
        case 'Home': adjust(e.currentTarget, min); break;
        case 'End': adjust(e.currentTarget, max); break;
        case 'Enter': adjust(e.currentTarget); break;
        default: return;
      }
      e.preventDefault();
    }}/>
}
