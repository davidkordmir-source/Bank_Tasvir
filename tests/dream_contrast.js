// Check computed colours of real, enabled, solid-background text in Chromium.
// Exclude imagery, map labels and gradients (tested separately with design tokens).
(scope) => {
  const meter=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
  const cache=new Map();
  function color(value) {
    if (!cache.has(value)) {
      meter.clearRect(0,0,1,1);
      meter.fillStyle=value;
      meter.fillRect(0,0,1,1);
      cache.set(value,[...meter.getImageData(0,0,1,1).data].map(v=>v/255));
    }
    return cache.get(value);
  }
  function light(rgb){
    const c=rgb.map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
    return .2126*c[0]+.7152*c[1]+.0722*c[2];
  }
  const bad=[], ratios=[];
  for(const node of scope.querySelectorAll('*')) {
    if (!node.getClientRects().length || node.closest(':disabled,[hidden],.map,canvas,svg,option,script,style')) continue;
    if (![...node.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()) && !node.matches('input,textarea,select')) continue;
    const style=getComputedStyle(node);
    if(style.visibility!=='visible') continue;
    let bg, alpha=1;
    for(let n=node;n;n=n.parentElement) {
      const current=getComputedStyle(n);
      alpha*=Number(current.opacity);
      if (current.backgroundImage!=='none' || alpha<.96) break;
      const rgba=color(current.backgroundColor);
      if (rgba[3]>=.94) {bg=rgba;break;}
      if (rgba[3]>.01) break;
    }
    if (!bg) continue;
    const a=light(color(style.color)), b=light(bg);
    const ratio=(Math.max(a,b)+.05)/(Math.min(a,b)+.05);
    ratios.push(ratio);
    if (ratio<4.5) bad.push([node.tagName,node.className||node.parentElement.className,
      style.color,bg.map(v=>Math.round(v*255)),Number(ratio.toFixed(2))]);
  }
  return {count:ratios.length,minimum:Math.min(...ratios),bad:bad.slice(0,10)};
}
