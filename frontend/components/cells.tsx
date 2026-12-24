"use client";
import { useEffect, useRef } from "react";

/** One canvas for the whole site, behind every page, so the cells keep drifting while you navigate.
 *  A page opens a "window" onto it with data-window; only that rectangle is drawn, and nothing at all when it is off screen.
 *  Two worlds in one canvas. Above: black, with slow red blood cells. Below: pearl.
 *  The pointer melts the surface; the liquid closes again behind it.
 *  Pass 1 keeps a "melt" field that spreads, swirls and fades. Pass 2 ray-marches the cells and mixes the worlds. */
const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p,0.,1.); }`;
const NOISE = `float h(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
float n(vec2 p){ vec2 i=floor(p),f=fract(p); f=f*f*(3.-2.*f); return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y); }`;
const MELT = `precision highp float; uniform sampler2D prev; uniform vec2 res,a,b; uniform float t,dt,force,radius; ${NOISE}
void main(){ vec2 uv=gl_FragCoord.xy/res; float asp=res.x/res.y;
 vec2 q=uv*vec2(asp,1.)*3.5; vec2 flow=vec2(n(q+t*.25)-.5,n(q+7.3-t*.2)-.5)*.004;
 vec2 px=1.5/res; vec2 s=uv-flow;
 float v=texture2D(prev,s).r*.5+(texture2D(prev,s+vec2(px.x,0)).r+texture2D(prev,s-vec2(px.x,0)).r+texture2D(prev,s+vec2(0,px.y)).r+texture2D(prev,s-vec2(0,px.y)).r)*.125;
 v*=exp(-dt*.95); v=max(0.,v-dt*.05);
 vec2 P=uv*vec2(asp,1.),A=a*vec2(asp,1.),B=b*vec2(asp,1.); vec2 d=B-A; float k=clamp(dot(P-A,d)/max(dot(d,d),1e-6),0.,1.);
 float r=length(P-A-d*k)+(n(P*9.+t)-.5)*.05; v+=force*smoothstep(radius,0.,r); gl_FragColor=vec4(min(v,1.),0.,0.,1.); }`;
const VIEW = `precision highp float; uniform sampler2D melt; uniform vec2 res,look; uniform float t,scroll; uniform vec4 calm0,calm1; ${NOISE}
// 1 inside a block of text, fading out around it: red under inverted white letters would turn them teal.
float box(vec2 p,vec4 b){ vec2 d=max(b.xy-p,p-b.zw); return smoothstep(.05,.0,max(d.x,d.y)); }
mat2 R(float a){ float c=cos(a),s=sin(a); return mat2(c,-s,s,c); }
float smin(float a,float b,float k){ float h=max(k-abs(a-b),0.)/k; return min(a,b)-h*h*k*.25; }
float cell(vec3 p){ float r=length(p.xz); float ring=length(vec2(r-.62,p.y))-.25; float disc=max(abs(p.y)-.09,r-.6); return smin(ring,disc,.22); } // the biconcave shape of a red cell
float map(vec3 p){ float d=1e5;
 for(int i=0;i<7;i++){ float f=float(i); vec3 c=vec3(sin(f*2.4+.4)*2.7+1.1,mod(f*1.37+t*(.10+.03*sin(f*5.))+scroll*(1.+.35*f),6.4)-3.2,cos(f*1.7)*1.5-.6);
  vec3 q=p-c; if(dot(q,q)>2.4){ d=min(d,length(q)-1.); continue; } q.xy*=R(t*.22+f*1.9); q.yz*=R(t*.17+f*2.7); d=min(d,cell(q)); }
 return d; }
void main(){ vec2 uv=gl_FragCoord.xy/res, s=(gl_FragCoord.xy*2.-res)/res.y;
 float m=texture2D(melt,uv).r, e=2./res.y; vec2 g=vec2(texture2D(melt,uv+vec2(.006,0)).r-texture2D(melt,uv-vec2(.006,0)).r,texture2D(melt,uv+vec2(0,.006)).r-texture2D(melt,uv-vec2(0,.006)).r);
 m*=1.-.85*box(uv,calm0); float edge=smoothstep(.30,.34,m); // small text always stays white on black
 s+=g*.45;
 vec3 ro=vec3(look*.35,6.2), rd=normalize(vec3(s-look*.05,-2.1)); float z=2.5; bool hit=false; float near=9.;
 for(int i=0;i<64;i++){ float d=map(ro+rd*z); near=min(near,d); if(d<.0035*z){ hit=true; break; } z+=d*.8; if(z>11.) break; }
 vec3 dark=vec3(.02), lite=vec3(.957,.941,.910);
 dark+=vec3(.05,.045,.04)*exp(-dot(s-vec2(.9,.1),s-vec2(.9,.1))*.9);
 if(hit){ vec3 p=ro+rd*z; vec2 o=vec2(.004,0); vec3 N=normalize(vec3(map(p+o.xyy)-map(p-o.xyy),map(p+o.yxy)-map(p-o.yxy),map(p+o.yyx)-map(p-o.yyx)));
  vec3 L=normalize(vec3(-.5,.8,.7)); float dif=max(dot(N,L),0.), rim=pow(1.-max(dot(N,-rd),0.),3.), spec=pow(max(dot(reflect(rd,N),L),0.),42.), fog=exp(-max(z-5.,0.)*.33);
  vec3 blood=vec3(.62,.035,.05)*(.16+.95*dif)+vec3(1.,.25,.22)*rim*.55+spec*.55;
  vec3 pearl=vec3(.90,.88,.84)*(.10+.78*dif)+rim*.28+spec*.7;
  dark=mix(dark,min(pearl*.30,vec3(.36)),fog); blood=mix(blood,vec3(.03),max(box(uv,calm0),box(uv,calm1))); lite=mix(lite,blood,.35+.65*fog); }
 vec3 c=mix(dark,lite,edge); c+=(1.-abs(edge*2.-1.))*.10; c+=(h(gl_FragCoord.xy+t)-.5)*.022; gl_FragColor=vec4(c,1.); }`;

/** Drop melt into the surface from anywhere: x and y run 0 to 1 across the window. */
export const splash = (x: number, y: number) => dispatchEvent(new CustomEvent("bn-splash", { detail: { x, y } }));

export default function World() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = ref.current!, gl = c.getContext("webgl", { antialias: false, powerPreference: "high-performance" });
    if (!gl) return; // the CSS background remains
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const program = (fs: string) => {
      const p = gl.createProgram()!;
      for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, fs]] as const) { const s = gl.createShader(type)!; gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) console.warn(gl.getShaderInfoLog(s)); gl.attachShader(p, s); }
      gl.bindAttribLocation(p, 0, "p"); gl.linkProgram(p);
      return { p, u: (n: string) => gl.getUniformLocation(p, n) };
    };
    const melt = program(MELT), view = program(VIEW);
    const U = { res: melt.u("res"), a: melt.u("a"), b: melt.u("b"), t: melt.u("t"), dt: melt.u("dt"), force: melt.u("force"), radius: melt.u("radius") }, V = { res: view.u("res"), look: view.u("look"), t: view.u("t"), scroll: view.u("scroll"), calm: [view.u("calm0"), view.u("calm1")] };
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const MW = 256, MH = 160, target = () => {
      const tx = gl.createTexture()!, fb = gl.createFramebuffer()!;
      gl.bindTexture(gl.TEXTURE_2D, tx); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, MW, MH, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]] as const) gl.texParameteri(gl.TEXTURE_2D, k, v);
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tx, 0); gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
      return { tx, fb };
    };
    let A = target(), B = target(), quality = Math.min(1, 1100 / innerWidth), id = 0, last = 0, slow = 0, stirred = 0, skip = false, glide = 0;
    const drops: { x: number; y: number }[] = [];
    const at = { x: 0.7, y: 0.55 }, was = { ...at }, look = { x: 0, y: 0 };
    let force = 0, touched = false;
    const size = () => { c.width = Math.max(2, Math.round(c.clientWidth * quality)); c.height = Math.max(2, Math.round(c.clientHeight * quality)); };
    const move = (e: PointerEvent) => { const r = c.getBoundingClientRect(); at.x = (e.clientX - r.left) / r.width; at.y = 1 - (e.clientY - r.top) / r.height; if (at.y < -0.2 || at.y > 1.2) return; force = 1; touched = true; stirred = performance.now(); };
    const drop = (e: Event) => { if (drops.length < 8) drops.push((e as CustomEvent).detail); stirred = performance.now(); };
    // The visible part of the page's window, in canvas pixels.
    const pane = () => { const r = document.querySelector("[data-window]")?.getBoundingClientRect(); if (!r) return null; const k = c.height / innerHeight, top = Math.max(0, r.top), bottom = Math.min(innerHeight, r.bottom); return bottom - top < 2 ? null : { top, bottom, y: Math.floor((innerHeight - bottom) * k), h: Math.ceil((bottom - top) * k) }; };
    const frame = (now: number) => {
      if (!calm) id = requestAnimationFrame(frame);
      const w = pane(); if (!w) { last = now; return; }
      const idle = !calm && now - stirred > 12000; // nobody is playing: half the frames, half the power
      if (idle && (skip = !skip)) return;
      const dt = Math.min(0.05, (now - last) / 1000 || 0.016), t = now / 1000; last = now; glide += (scrollY / 900 - glide) * 0.12;
      // Drop resolution on a slow graphics chip rather than drop frames.
      slow = slow * 0.95 + (idle ? 0.016 : dt) * 0.05; if (slow > 0.028 && quality > 0.3) { quality *= 0.85; slow = 0.016; size(); }
      const d = drops.shift(); if (!touched) { at.x = 0.68 + 0.16 * Math.sin(t * 0.7); at.y = 0.52 + 0.24 * Math.sin(t * 1.1); force = 0.8; } // an invitation until somebody moves
      gl.useProgram(melt.p); gl.bindFramebuffer(gl.FRAMEBUFFER, B.fb); gl.viewport(0, 0, MW, MH); gl.bindTexture(gl.TEXTURE_2D, A.tx);
      gl.uniform2f(U.res, MW, MH); if (d) d.y = 1 - (w.top + d.y * (w.bottom - w.top)) / innerHeight; // down the window, to up the screen
      gl.uniform2f(U.a, d ? d.x : was.x, d ? d.y : was.y); gl.uniform2f(U.b, d ? d.x : at.x, d ? d.y : at.y); gl.uniform1f(U.t, t); gl.uniform1f(U.dt, dt); gl.uniform1f(U.force, d ? 0.95 : force * dt * 9); gl.uniform1f(U.radius, d ? 0.16 : 0.2);
      gl.drawArrays(gl.TRIANGLES, 0, 3); [A, B] = [B, A]; if (!d) { was.x = at.x; was.y = at.y; force *= 0.93; }
      look.x += ((at.x - 0.5) * 2 - look.x) * 0.05; look.y += ((at.y - 0.5) * 2 - look.y) * 0.05;
      gl.useProgram(view.p); gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, c.width, c.height); if (!calm) { gl.enable(gl.SCISSOR_TEST); gl.scissor(0, w.y, c.width, w.h); } gl.bindTexture(gl.TEXTURE_2D, A.tx);
      const quiet = [document.querySelector("[data-window] [data-calm=text]"), document.querySelector("[data-window] h1")];
      V.calm.forEach((u, i) => { const q = quiet[i]?.getBoundingClientRect(); if (q?.width) gl.uniform4f(u, q.left / innerWidth, 1 - q.bottom / innerHeight, q.right / innerWidth, 1 - q.top / innerHeight); else gl.uniform4f(u, 9, 9, 9, 9); });
      gl.uniform2f(V.res, c.width, c.height); gl.uniform2f(V.look, look.x, look.y); gl.uniform1f(V.t, calm ? 4 : t); gl.uniform1f(V.scroll, calm ? 0 : glide); gl.drawArrays(gl.TRIANGLES, 0, 3); gl.disable(gl.SCISSOR_TEST);
      c.dataset.ready = "1";
    };
    size(); id = requestAnimationFrame(frame);
    const ro = new ResizeObserver(() => { size(); if (calm) requestAnimationFrame(frame); }); ro.observe(c);
    const lost = (e: Event) => { e.preventDefault(); cancelAnimationFrame(id); c.style.visibility = "hidden"; }; // plain black remains
    c.addEventListener("webglcontextlost", lost);
    if (!calm) { addEventListener("pointermove", move, { passive: true }); addEventListener("bn-splash", drop); }
    return () => { cancelAnimationFrame(id); ro.disconnect(); c.removeEventListener("webglcontextlost", lost); removeEventListener("bn-splash", drop); removeEventListener("pointermove", move); gl.getExtension("WEBGL_lose_context")?.loseContext(); };
  }, []);
  return <canvas ref={ref} className="pointer-events-none fixed inset-0 -z-10 h-dvh w-full" aria-hidden />;
}
