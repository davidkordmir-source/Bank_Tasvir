import {useEffect, useRef} from 'react';

// Only a bounded, already aligned display frame enters the shader. Analytical
// sampling, GeoTIFFs, camera geometry and NoData are independent of this path.
export type Engine = 'auto'|'cpu';
export type Backend = 'WebGL'|'CPU'|'fallback';
type Renderer = {draw:(brightness:number,contrast:number)=>void; destroy:()=>void};

function hardware(target:HTMLCanvasElement, img:HTMLImageElement):Renderer|null {
  const gl=target.getContext('webgl',{alpha:true,antialias:false,premultipliedAlpha:false,
    preserveDrawingBuffer:true,powerPreference:'low-power'});
  if (!gl) return null;
  const shader=(type:number, source:string)=>{
    const part=gl.createShader(type);
    if (!part) throw Error();
    gl.shaderSource(part,source);gl.compileShader(part);
    if (!gl.getShaderParameter(part,gl.COMPILE_STATUS)) {gl.deleteShader(part); throw Error();}
    return part;
  };
  const program=gl.createProgram(), buffer=gl.createBuffer(), texture=gl.createTexture();
  if (!program||!buffer||!texture) throw Error();
  const destroy=()=>{gl.deleteTexture(texture);gl.deleteBuffer(buffer);gl.deleteProgram(program);};
  try {
    const vert=shader(gl.VERTEX_SHADER,
      'attribute vec2 p; varying vec2 uv; void main(){uv=vec2(0.5+p.x*0.5,0.5-p.y*0.5);gl_Position=vec4(p,0.,1.);}');
    gl.attachShader(program,vert);gl.deleteShader(vert);
    const frag=shader(gl.FRAGMENT_SHADER,`
      precision mediump float;
      varying vec2 uv;
      uniform sampler2D frame;
      uniform vec2 levels;
      void main() {
        vec4 v = texture2D(frame,uv);
        gl_FragColor = vec4(clamp((v.rgb-0.5)*levels.y+0.5+levels.x,0.,1.),v.a);
      }`);
    gl.attachShader(program,frag);gl.deleteShader(frag);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program,gl.LINK_STATUS)) throw Error();
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
    gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1, 1,-1, -1,1, 1,1]),gl.STATIC_DRAW);
    const p = gl.getAttribLocation(program,'p');
    gl.vertexAttribPointer(p,2,gl.FLOAT,false,0,0);
    gl.enableVertexAttribArray(p);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D,texture);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,img);
    gl.uniform1i(gl.getUniformLocation(program,'frame'),0);
    gl.viewport(0,0,target.width,target.height);
    const loc=gl.getUniformLocation(program,'levels');
    return {draw(brightness,contrast) {
      gl.uniform2f(loc,brightness/100,contrast/100);
      gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
      if (gl.isContextLost() || gl.getError()!==gl.NO_ERROR) throw Error();
    },destroy};
  } catch {destroy();throw Error();}
}

function software(canvas:HTMLCanvasElement,img:HTMLImageElement):Renderer {
  const ctx=canvas.getContext('2d',{willReadFrequently:true})!;
  const w=canvas.width,h=canvas.height;
  ctx.clearRect(0,0,w,h);ctx.drawImage(img,0,0);
  const original=ctx.getImageData(0,0,w,h), output=ctx.createImageData(w,h);
  return {draw(brightness,contrast) {
    if (!brightness&&contrast===100) {ctx.putImageData(original,0,0);return;}
    const table=new Uint8ClampedArray(256);
    for(let i=0;i<256;i++) table[i]=(i-127.5)*contrast/100+127.5+brightness*2.55;
    const a=original.data,b=output.data;
    for(let i=0;i<a.length;i+=4) {
      b[i]=table[a[i]];b[i+1]=table[a[i+1]];b[i+2]=table[a[i+2]];b[i+3]=a[i+3];
    }
    ctx.putImageData(output,0,0);
  }, destroy(){}};
}

export function ToneCanvas({png,engine,brightness,contrast,status}:{
  png:string;engine:Engine;brightness:number;contrast:number;status:(mode:Backend)=>void;
}) {
  const canvas=useRef<HTMLCanvasElement>(null);
  const backup=useRef<HTMLCanvasElement>(null);
  const draw=useRef<()=>void>(()=>{});
  const levels=useRef([brightness,contrast]);
  useEffect(()=>{
    const main=canvas.current!,cpu=backup.current!;
    const img=new Image();
    let renderer:Renderer|null=null;
    let active=true;
    const fallback=()=>{
      renderer?.destroy();
      main.hidden=true;cpu.hidden=false;
      renderer=software(cpu,img);
      renderer.draw(levels.current[0],levels.current[1]);
      status(engine==='auto'?'fallback':'CPU');
    };
    const lost=(e:Event)=>{e.preventDefault();if(active&&img.naturalWidth) fallback();};
    main.addEventListener('webglcontextlost',lost);
    img.onload=()=>{
      if (!active) return;
      for(const c of [main,cpu]) {c.width=img.naturalWidth;c.height=img.naturalHeight;}
      draw.current=()=>{
        try {renderer?.draw(levels.current[0],levels.current[1]);} catch {fallback();}
      };
      if (engine==='auto') {
        try {
          renderer=hardware(main,img);
          if (renderer) {
            main.hidden=false;cpu.hidden=true;
            renderer.draw(levels.current[0],levels.current[1]);
            status('WebGL');return;
          }
        } catch { /* Drivers may reject the shader even with a context. */ }
      }
      fallback();
    };
    img.src='data:image/png;base64,'+png;
    return ()=>{active=false;img.onload=null;draw.current=()=>{};main.removeEventListener('webglcontextlost',lost);renderer?.destroy();};
  },[png,engine,status]);
  useEffect(()=>{
    levels.current=[brightness,contrast];
    const id=requestAnimationFrame(()=>draw.current());
    return ()=>cancelAnimationFrame(id);
  },[brightness,contrast]);
  return <><canvas ref={canvas}/><canvas hidden ref={backup}/></>;
}
