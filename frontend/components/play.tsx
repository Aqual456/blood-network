"use client";
import Link from "next/link";
import { type ReactNode, useEffect, useRef, useState } from "react";

const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Leans towards the pointer, springs back when it leaves. */
export function Magnetic({ href, children, className = "" }: { href: string; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLAnchorElement>(null);
  const move = (e: React.PointerEvent) => { if (e.pointerType !== "mouse" || calm()) return; const el = ref.current!, r = el.getBoundingClientRect(); el.style.transform = `translate(${(e.clientX - r.left - r.width / 2) * 0.25}px, ${(e.clientY - r.top - r.height / 2) * 0.35}px)`; };
  return <span className="inline-block p-3 -m-3" onPointerMove={move} onPointerLeave={() => { ref.current!.style.transform = ""; }}><Link ref={ref} href={href} className={`magnetic ${className}`}>{children}</Link></span>;
}

/** Letters rise into place one after another. Screen readers get the whole line. */
export function Rise({ text, className = "" }: { text: string; className?: string }) {
  return <span className={`block ${className}`} aria-label={text} role="text">{text.split(" ").map((w, i) => <span key={i} aria-hidden className="inline-block overflow-hidden pb-[0.28em] -mb-[0.28em] pr-[0.06em] -mr-[0.06em] align-bottom whitespace-pre">{[...w].map((c, j) => <span key={j} className="rise inline-block" style={{ animationDelay: `${i * 90 + j * 28}ms` }}>{c}</span>)}{" "}</span>)}</span>;
}

/** A ribbon that runs by itself and speeds up with the scroll. */
export function Ribbon({ items, className = "" }: { items: string[]; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (calm()) return;
    let x = 0, v = 0, y = scrollY, id = 0, last = performance.now(), on = false;
    const el = ref.current!, step = (t: number) => {
      const dt = Math.min(50, t - last); last = t; v += ((scrollY - y) * 1.4 - v) * 0.08; y = scrollY;
      const w = el.scrollWidth / 2; x = (((x - dt * 0.07 - v) % w) - w) % w; el.style.transform = `translate3d(${x}px,0,0) skewX(${Math.max(-12, Math.min(12, -v * 0.35))}deg)`; id = requestAnimationFrame(step);
    };
    const io = new IntersectionObserver(([e]) => { if (e!.isIntersecting && !on) { on = true; last = performance.now(); id = requestAnimationFrame(step); } else if (!e!.isIntersecting) { on = false; cancelAnimationFrame(id); } });
    io.observe(el.parentElement!);
    return () => { cancelAnimationFrame(id); io.disconnect(); };
  }, []);
  return <div className={`overflow-hidden ${className}`}><div ref={ref} className="flex w-max whitespace-nowrap will-change-transform">{[0, 1].map((k) => <div key={k} aria-hidden={k === 1} className="flex">{items.map((s, i) => <span key={i} className="px-[0.35em]">{s}<span className="pl-[0.7em] text-alarm">●</span></span>)}</div>)}</div></div>;
}

/** Scrolling down moves the story sideways while the section stays put. */
const STORY = [["Ask", "A hospital says what it needs and how fast.", "ER-1042 needs 3 units of B positive. Critical."], ["Match", "Every eligible bag nearby is ranked, with the reason.", "Same group. 4.7 km away. Expires first."], ["Hold", "One database transaction locks the bag for one patient.", "About 20 milliseconds on a laptop. Nobody else can take it."], ["Move", "The bank confirms and sends it. Silent banks lose the hold.", "30 minutes to confirm, or it goes back on the shelf."]] as const;
export function Journey() {
  const outer = useRef<HTMLElement>(null), track = useRef<HTMLDivElement>(null), bag = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let id = 0, cur = 0;
    const step = () => {
      const r = outer.current!.getBoundingClientRect(), goal = Math.max(0, Math.min(1, -r.top / (r.height - innerHeight)));
      cur += (goal - cur) * (calm() ? 1 : 0.12);
      track.current!.style.transform = `translate3d(${-cur * (track.current!.scrollWidth - innerWidth)}px,0,0)`;
      bag.current!.style.transform = `translate(-50%,-50%) rotate(${Math.sin(cur * 20) * 9 + cur * 20 - 10}deg)`;
      outer.current!.style.setProperty("--fill", String(cur));
      id = requestAnimationFrame(step);
    };
    const io = new IntersectionObserver(([e]) => { cancelAnimationFrame(id); if (e!.isIntersecting) id = requestAnimationFrame(step); });
    io.observe(outer.current!);
    return () => { cancelAnimationFrame(id); io.disconnect(); };
  }, []);
  return (
    <section ref={outer} className="relative h-[420vh] bg-pearl text-ink" aria-label="How it works">
      <div className="sticky top-0 h-dvh overflow-hidden">
        <div ref={track} className="flex h-full w-max will-change-transform">{STORY.map(([w, d, x], i) => (
          <article key={w} className="relative flex h-full w-screen shrink-0 flex-col justify-between p-6 sm:p-12"><p className="text-xl font-semibold">{i + 1} of 4</p>
            <h2 className="text-[27vw] leading-[0.8] font-extrabold tracking-[-0.07em]">{w}</h2>
            <div className="grid gap-2 sm:grid-cols-2"><p className="max-w-md text-2xl font-semibold tracking-tight">{d}</p><p className="max-w-sm text-lg text-[#4b4842] sm:justify-self-end">{x}</p></div></article>))}</div>
        <div ref={bag} aria-hidden className="pointer-events-none absolute top-1/2 left-1/2 h-[min(46vh,340px)] w-[min(31vh,230px)]"><Bag /></div>
      </div>
    </section>
  );
}
function Bag() {
  return <svg viewBox="0 0 200 300" className="size-full drop-shadow-[0_24px_30px_rgba(5,5,5,.35)]"><defs><clipPath id="bag"><path d="M28 34h144a14 14 0 0 1 14 14v176c0 18-34 30-66 32v26H80v-26c-32-2-66-14-66-32V48a14 14 0 0 1 14-14Z" /></clipPath></defs>
    <path d="M70 8h60v28H70z" fill="#050505" /><g clipPath="url(#bag)"><rect width="200" height="300" fill="#fbf9f5" /><g className="bag-fill"><path className="bag-wave" d="M-200 20c50-22 50 22 100 0s50 22 100 0 50 22 100 0 50 22 100 0 50 22 100 0v320h-500z" fill="#c4161f" /></g></g>
    <path d="M28 34h144a14 14 0 0 1 14 14v176c0 18-34 30-66 32v26H80v-26c-32-2-66-14-66-32V48a14 14 0 0 1 14-14Z" fill="none" stroke="#050505" strokeWidth="5" /><rect x="46" y="74" width="108" height="86" rx="6" fill="#fbf9f5" stroke="#050505" strokeWidth="4" /><text x="100" y="134" textAnchor="middle" fontSize="50" fontWeight="800" fill="#050505">B+</text></svg>;
}

/** Play with the core problem. Everything here runs in the browser and says so. */
export function RaceGame() {
  const ref = useRef<HTMLCanvasElement>(null), [safe, setSafe] = useState(false), [score, setScore] = useState<{ won: number; fooled: number } | null>(null), run = useRef<(safe: boolean) => void>(() => {});
  useEffect(() => {
    const c = ref.current!, g = c.getContext("2d")!; let id = 0, w = 0, h = 0;
    type Dot = { x: number; y: number; sx: number; sy: number; unit: number; delay: number; ok: boolean | null };
    let dots: Dot[] = [], units: { x: number; y: number; n: number }[] = [], t0 = 0, isSafe = false, on = false;
    const layout = () => {
      const d = Math.min(2, devicePixelRatio || 1); w = c.clientWidth; h = c.clientHeight; c.width = w * d; c.height = h * d; g.setTransform(d, 0, 0, d, 0, 0);
      const cols = 10, gap = Math.min(w * 0.72 / cols, h / 8); units = Array.from({ length: 40 }, (_, i) => ({ x: w / 2 + ((i % cols) - 4.5) * gap, y: h / 2 + (Math.floor(i / cols) - 1.5) * gap * 1.5, n: 0 }));
      dots = Array.from({ length: 200 }, (_, i) => { const a = i * 2.39996, r = Math.max(w, h) * 0.62; const x = Math.max(8, Math.min(w - 8, w / 2 + Math.cos(a) * r)), y = Math.max(8, Math.min(h - 8, h / 2 + Math.sin(a) * r)); return { x, y, sx: x, sy: y, unit: -1, delay: 0, ok: null }; });
      draw(0);
    };
    const draw = (e: number) => {
      const U = Math.max(8, Math.min(15, w / 60));
      g.clearRect(0, 0, w, h);
      for (const u of units) { g.fillStyle = u.n > 1 ? "#ff5a5f" : u.n === 1 ? "#55c08f" : "#2b2b2e"; const s = u.n > 1 ? 1 + 0.18 * Math.sin(e / 60) : 1; g.beginPath(); g.roundRect(u.x - U * s, u.y - U * 1.35 * s, 2 * U * s, 2.7 * U * s, 5); g.fill(); }
      for (const d of dots) { g.globalAlpha = d.ok === false ? 0.28 : 1; g.fillStyle = d.ok === null ? "#f4f0e8" : d.ok ? "#55c08f" : isSafe ? "#a3a09a" : "#ff5a5f"; g.beginPath(); g.arc(d.x, d.y, 3.2, 0, 7); g.fill(); } g.globalAlpha = 1;
      for (const u of units) if (u.n > 1) { g.fillStyle = "#050505"; g.font = `700 ${Math.round(U * 0.95)}px Inter Variable, sans-serif`; g.textAlign = "center"; g.fillText(`${u.n}×`, u.x, u.y + 4); }
    };
    const loop = (t: number) => {
      const e = t - t0;
      for (const d of dots) {
        const k = Math.max(0, Math.min(1, (e - d.delay) / 900)), u = units[d.unit];
        if (u && k < 1) { const s = k * k * (3 - 2 * k); d.x = d.sx + (u.x - d.sx) * s; d.y = d.sy + (u.y - d.sy) * s; }
        if (k === 1 && d.ok === null) { if (!u) d.ok = false; else { u.n++; d.ok = u.n === 1; if (!isSafe && u.n === 2) for (const o of dots) if (o.unit === d.unit && o.ok) o.ok = false; } }
        if (d.ok === false && isSafe) { d.x += (d.sx - d.x) * 0.06; d.y += (d.sy - d.y) * 0.06; }
      }
      draw(e);
      if (e < 3400) id = requestAnimationFrame(loop); else { on = false; const promised = dots.filter((d) => d.unit >= 0).length, sold = units.filter((u) => u.n).length; setScore({ won: promised, fooled: promised - sold }); }
    };
    run.current = (s) => {
      if (on) return; layout(); isSafe = s; on = true; setScore(null);
      const order = dots.map((_, i) => i).sort(() => Math.random() - 0.5); order.forEach((i, k) => { dots[i]!.delay = Math.random() * 900; dots[i]!.unit = s ? (k < units.length ? k : -1) : Math.floor(Math.random() ** 1.6 * units.length); });
      t0 = performance.now(); if (calm()) t0 -= 3300; id = requestAnimationFrame(loop);
    };
    layout(); const ro = new ResizeObserver(() => { if (!on) layout(); }); ro.observe(c);
    return () => { cancelAnimationFrame(id); ro.disconnect(); };
  }, []);
  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
      <canvas ref={ref} className="h-[60vh] min-h-96 w-full rounded-2xl border border-line bg-panel" role="img" aria-label="200 hospitals racing for 40 bags of blood" />
      <div className="flex flex-col justify-between gap-6"><div className="flex flex-col gap-3">{([[false, "Ordinary code", "Look for a free bag, then take it."], [true, "Blood Network", "Lock the bag first, then take it."]] as const).map(([s, t, d]) => <button key={t} onClick={() => { setSafe(s); run.current(s); }} className={`rounded-2xl border p-5 text-left transition hover:-translate-y-1 ${safe === s && score ? "border-pearl" : "border-line hover:border-pearl"}`}><span className="block text-2xl font-bold tracking-tight">{t}</span><span className="text-dim">{d}</span><span className="mt-3 block font-semibold underline underline-offset-4">Start the race</span></button>)}</div>
        <p role="status" className="min-h-32 text-2xl leading-snug font-semibold tracking-tight">{score ? (score.fooled ? <><span className="text-alarm">{score.fooled} hospitals</span> were promised a bag somebody else already had.</> : <><span className="text-good">{score.won} bags, {score.won} patients.</span> The other hospitals knew at once and kept looking.</>) : "200 hospitals. 40 bags. Same second."}</p>
        <p className="text-dim">An illustration in your browser. The command centre runs the same race against the real database.</p></div>
    </div>
  );
}

/** Pointer companion, centred exactly on the real pointer. Position is never eased, only its size. Mouse only. */
export function Follower() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!matchMedia("(hover: hover) and (pointer: fine)").matches || calm()) return;
    const el = ref.current!; let x = 0, y = 0, s = 1, goal = 1, id = 0;
    const draw = () => { el.style.transform = `translate3d(${x - 10}px,${y - 10}px,0) scale(${s})`; };
    const step = () => { s += (goal - s) * 0.2; if (Math.abs(goal - s) < 0.01) s = goal; draw(); id = s === goal ? 0 : requestAnimationFrame(step); };
    const move = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      x = e.clientX; y = e.clientY; el.style.opacity = "1"; draw();
      const t = e.target as Element; goal = t.closest?.("a,button,label") ? 2.2 : t.closest?.("input,select,textarea,table") ? 0.35 : 1;
      if (goal !== s && !id) id = requestAnimationFrame(step);
    };
    const leave = () => { el.style.opacity = "0"; };
    addEventListener("pointermove", move, { passive: true }); document.documentElement.addEventListener("pointerleave", leave);
    return () => { removeEventListener("pointermove", move); document.documentElement.removeEventListener("pointerleave", leave); cancelAnimationFrame(id); };
  }, []);
  return <div ref={ref} data-follower aria-hidden className="pointer-events-none fixed top-0 left-0 z-[70] size-5 rounded-full bg-white opacity-0 mix-blend-difference" />;
}
