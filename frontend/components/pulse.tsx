"use client";
import { useState } from "react";
import { useLoad } from "@/components/ui";
import { get } from "@/lib/api";

type P = { t: string; requests: number; short: number; match_ms: number | null };

/** One measure per chart, one axis each. Hover or focus reads a single second. */
function Strip({ data, value, max, unit, title, now }: { data: P[]; value: (p: P) => number | null; max: number; unit: string; title: string; now: string }) {
  const [i, set] = useState<number | null>(null), p = i == null ? null : data[i];
  return (
    <figure className="min-w-0 px-4 py-3">
      <figcaption className="flex justify-between gap-3 text-dim"><span>{title}</span><span className="text-fg">{p ? `${value(p) ?? "no request"}${value(p) == null ? "" : unit} at ${new Date(p.t).toLocaleTimeString("en-IN", { hour12: false })}` : now}</span></figcaption>
      <div className="mt-2 flex h-14 items-end gap-[2px] border-b border-line" onPointerLeave={() => set(null)} role="img" aria-label={`${title}, last 60 seconds. ${now}`}>
        {data.map((d, n) => { const v = value(d); return <div key={d.t} className="flex h-full flex-1 items-end" onPointerEnter={() => set(n)}><div className={`w-full rounded-t-[2px] transition-[height] duration-300 ${i === n ? "bg-white" : "bg-pearl/65"}`} style={{ height: v ? `${Math.max(5, (100 * Math.min(v, max)) / max)}%` : 0 }} /></div>; })}
      </div>
      <div className="mt-1 flex justify-between text-xs text-dim"><span>60 s ago</span><span>top of scale {max}{unit}</span><span>now</span></div>
    </figure>
  );
}
const nice = (x: number, floor: number) => { const v = Math.max(x, floor), m = 10 ** Math.floor(Math.log10(v)); return [1, 2, 5, 10].map((k) => k * m).find((k) => k >= v)!; };

export function Pulse() {
  const d = useLoad(() => get<P[]>("/ops/pulse"), 1000).data ?? [];
  const total = d.reduce((s, p) => s + p.requests, 0), ms = d.flatMap((p) => (p.match_ms == null ? [] : [p.match_ms])).sort((a, b) => a - b);
  return (
    <section className="panel grid divide-line md:grid-cols-2 md:divide-x" aria-label="Live load">
      <Strip title="Requests per second" data={d} value={(p) => p.requests} unit="" max={nice(Math.max(0, ...d.map((p) => p.requests)), 5)} now={`${total} in the last minute`} />
      <Strip title="Time from request to reservation" data={d} value={(p) => (p.match_ms == null ? null : Math.round(p.match_ms))} unit=" ms" max={nice(ms.at(-1) ?? 0, 20)} now={ms.length ? `median ${Math.round(ms[ms.length >> 1]!)} ms` : "no requests yet"} />
    </section>
  );
}
