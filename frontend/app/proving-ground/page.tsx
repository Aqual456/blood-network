"use client";
import { useEffect, useRef, useState } from "react";
import { Num } from "@/components/motion";
import { Body, Hero, Shell } from "@/components/shell";
import { Button, Notice, useAction, useLoad } from "@/components/ui";
import { splash } from "@/components/cells";
import { get, lines } from "@/lib/api";

type Check = { id: number; group: string; title: string; expect: string };
type Result = { id: number; state: "running" | "passed" | "failed"; saw?: string; ms?: number };

function State({ r }: { r?: Result }) {
  if (!r) return <span className="mt-0.5 size-5 shrink-0 rounded-full border border-line" role="img" aria-label="Not run" />;
  if (r.state === "running") return <span className="spin mt-0.5 size-5 shrink-0 rounded-full border-2 border-line border-t-pearl" role="img" aria-label="Running" />;
  const ok = r.state === "passed";
  return <svg viewBox="0 0 20 20" className="pop mt-0.5 size-5 shrink-0" role="img" aria-label={ok ? "Passed" : "Failed"}><circle cx="10" cy="10" r="10" fill={ok ? "#55c08f" : "#ff5a5f"} /><path d={ok ? "m5.8 10.4 2.9 2.8 5.5-6" : "m6.8 6.8 6.4 6.4m0-6.4-6.4 6.4"} fill="none" stroke="#050505" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

function Ground() {
  const list = useLoad(() => get<Check[]>("/ops/checks")), a = useAction();
  const [res, setRes] = useState<Record<number, Result>>({});
  const [loop, setLoop] = useState(false), looping = useRef(false), [rounds, setRounds] = useState(0), alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; looping.current = false; }; }, []);
  const run = () => a.run(async () => {
    do {
      setRes({});
      const seen: Result[] = [];
      await lines<Result>("/ops/checks", (r) => { if (r.state !== "running") { seen.push(r); splash(0.15 + Math.random() * 0.7, Math.random()); } if (alive.current) setRes((x) => ({ ...x, [r.id]: r })); });
      if (!alive.current) return;
      setRounds((n) => n + 1);
      if (seen.some((r) => r.state === "failed")) { looping.current = false; setLoop(false); } // stop on the evidence
      if (looping.current) await new Promise((ok) => setTimeout(ok, 1500));
    } while (looping.current && alive.current);
  });
  const all = Object.values(res), done = all.filter((r) => r.state !== "running"), bad = done.filter((r) => r.state === "failed"), total = list.data?.length ?? 0;
  const groups = [...new Set(list.data?.map((c) => c.group))];
  return (
    <>
      <Hero title="Proving ground" lead="Each check attacks the live system: the same database, locks and permissions that serve hospitals. It uses its own test stock and cleans up afterwards.">
        <label className="flex items-center gap-2 rounded-full bg-ink px-4 py-2 font-semibold"><input type="checkbox" className="size-4 accent-[#f4f0e8]" checked={loop} onChange={(e) => { setLoop(e.target.checked); looping.current = e.target.checked; }} />Repeat until one fails</label>
        <Button tone="primary" className="min-h-14 px-7 text-lg" disabled={a.busy || !total} onClick={run}>{a.busy ? "Running…" : done.length ? "Run again" : `Run all ${total || ""} checks`}</Button>
      </Hero>
      <Body>
      {(a.error || list.error) && <Notice>{a.error ?? list.error}</Notice>}
      <div className="flex flex-wrap items-end gap-x-12 gap-y-4" role="status">
        <p className="text-[24vw] leading-[0.78] font-extrabold tracking-[-0.08em] lg:text-[19vw]"><Num value={done.length - bad.length} /><span className="text-[#6f6c67]">/{total}</span></p>
        <div className="min-w-60 flex-1"><p className={`text-2xl font-bold tracking-tight sm:text-4xl ${bad.length ? "text-alarm" : ""}`}>{bad.length ? `${bad.length} failed. Details below.` : done.length === total && total ? `Every check passed${rounds > 1 ? `, ${rounds} rounds in a row` : ""}.` : a.busy ? "Checks are running against the live system." : "Not run yet."}</p>
          <div className="mt-4 h-3 overflow-hidden rounded-full bg-raise"><div className={`h-full rounded-full transition-[width] duration-500 ${bad.length ? "bg-alarm" : "bg-pearl"}`} style={{ width: `${total ? (100 * done.length) / total : 0}%` }} /></div></div>
      </div>
      {groups.map((g) => <section key={g} className="glide pt-6"><h2 className="big mb-6 !text-[clamp(2rem,5vw,5rem)]">{g}</h2><ul className="border-t border-line">
        {list.data!.filter((c) => c.group === g).map((c) => { const r = res[c.id]; return (
          <li key={c.id} className={`flip flex gap-4 border-b border-line px-2 py-4 sm:px-4 ${r?.state === "running" ? "bg-raise" : ""}`}><State r={r} />
            <div className="grid min-w-0 flex-1 gap-x-6 md:grid-cols-[1.1fr_1fr]"><div><p className="text-lg leading-snug font-bold tracking-tight sm:text-xl">{c.title}</p><p className="text-dim">{c.expect}</p></div>
              <p className={`md:pt-px ${r?.state === "failed" ? "text-alarm" : ""}`}>{r?.saw && <span className="arrive block">{r.saw} <span className="text-dim">({r.ms} ms)</span></span>}</p></div></li>); })}
      </ul></section>)}
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="ADMIN"><Ground /></Shell>; }
