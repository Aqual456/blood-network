"use client";
import dynamic from "next/dynamic";
import { useMemo, useState } from "react";
import { Num } from "@/components/motion";
import { Body, Hero, Shell } from "@/components/shell";
import { Button, Notice, Tag, Td, Th, useAction, useLoad, when } from "@/components/ui";
import { type Cover, get, post } from "@/lib/api";

const LiveMap = dynamic(() => import("@/components/live-map"), { ssr: false });
type Cell = { id: number; name: string; state: string; lat: number; lon: number; grp: string; expected: number; stock: number; probability: number; level: Cover["level"] };
type Score = { mae: number; rmse: number; bias: number; daily_mae: number; national_daily_error_pct: number };
type Forecast = { as_of: string; created_at: string; model: string; cells: Cell[]; districts: Cell[]; counts: Record<string, number>; history: { day: string; units: number }[]; daily: { day: string; units: number }[]; thresholds: Record<string, number>; evaluation: { models: Record<string, Score>; baseline: string; test_weeks: number; interval_80_coverage: number; by_group: Record<string, Score & { mean_weekly_units: number }> } };
type House = { months: { month_start: string; requested: number; unmet: number }[]; districts: { district: string; state: string; requested: number; unmet: number }[]; hospitals: { name: string; requested: number; unmet: number }[]; total: { requested: number; unmet: number }; loaded: { finished_at: string } | null };
const day = (s: string, o: Intl.DateTimeFormatOptions = { day: "numeric", month: "short" }) => new Date(`${s}T00:00`).toLocaleDateString("en-IN", o), n = (x: number) => x.toLocaleString("en-IN"), pct = (a: number, b: number) => `${((100 * a) / Math.max(b, 1)).toFixed(1)}%`;

function Demand({ f }: { f: Forecast }) {
  const bars = [...f.history.map((h) => ({ ...h, next: false })), ...f.daily.map((h) => ({ ...h, next: true }))], max = Math.ceil(Math.max(...bars.map((b) => b.units)) / 500) * 500, [i, set] = useState<number | null>(null), b = i == null ? null : bars[i]!;
  return (
    <figure className="panel p-5"><figcaption className="flex flex-wrap justify-between gap-2"><span className="text-2xl font-extrabold tracking-[-0.045em]">Red cell units requested per day, all districts</span><span role="status">{b ? `${day(b.day, { weekday: "long", day: "numeric", month: "long" })}: ${n(Math.round(b.units))} ${b.next ? "expected" : "requested"}` : `${n(Math.round(f.daily.reduce((s, x) => s + x.units, 0)))} units expected over the next 7 days`}</span></figcaption>
      <div className="mt-6 flex h-72 items-end gap-[3px] border-b border-line" onPointerLeave={() => set(null)}>{bars.map((x, k) => <button key={x.day} aria-label={`${day(x.day)}: ${Math.round(x.units)} units ${x.next ? "expected" : "requested"}`} className="group flex h-full flex-1 items-end" onPointerEnter={() => set(k)} onFocus={() => set(k)} onBlur={() => set(null)}><span className={`grow-bar w-full rounded-t-[4px] ${x.next ? "border-2 border-b-0 border-dashed border-pearl bg-pearl/10" : i === k ? "bg-white" : "bg-pearl/70"}`} style={{ height: `${(100 * x.units) / max}%`, animationDelay: `${k * 18}ms` }} /></button>)}</div>
      <div className="mt-2 flex justify-between text-xs text-dim"><span>{day(bars[0]!.day)}</span><span>Solid: requested. Dashed: forecast. Top of scale {n(max)}</span><span>{day(bars.at(-1)!.day)}</span></div></figure>
  );
}

function Page_() {
  const f = useLoad(() => get<Forecast>("/analytics/forecast"), 15000), w = useLoad(() => get<House>("/analytics/warehouse"), 60000), a = useAction(), [lvl, setLvl] = useState<string>("CRITICAL"), [place, setPlace] = useState("");
  const map = useMemo(() => f.data && { banks: [], cover: [], thresholds_days: { critical: 0, high: 0, medium: 0 }, districts: f.data.districts.map((d) => ({ ...d, daily_demand: 0, days_cover: 0, note: `${d.grp}: ${d.expected} units expected, ${d.stock} on the shelf` })) }, [f.data]);
  const cells = f.data?.cells.filter((c) => (lvl === "ALL" || c.level === lvl) && (!place || c.state === place)) ?? [], states = [...new Set(f.data?.cells.map((c) => c.state))].sort(), e = f.data?.evaluation, best = e?.models[f.data!.model], base = e?.models[e.baseline];
  return (
    <>
      <Hero title="Next 7 days" lead={`Where red cells may run out, if nobody donates. A planning aid, not a promise. Built on ${f.data ? `demand up to ${day(f.data.as_of, { day: "numeric", month: "long" })}` : "past demand"}; synthetic data.`}>
        <Button tone="primary" className="min-h-14 px-7 text-lg" disabled={a.busy} onClick={() => a.run(async () => { await post("/analytics/refresh"); await Promise.all([f.reload(), w.reload()]); })}>{a.busy ? "Recalculating…" : "Recalculate now"}</Button>
      </Hero>
      <Body>
      {(a.error || f.error) && <Notice tone={f.error ? "warn" : "alarm"}>{a.error ?? f.error}</Notice>}
      {f.data && e && best && base && <>
        <div className="tiles -mx-5 -mt-8 grid grid-cols-2 border-b border-line sm:-mx-8 sm:-mt-10 md:grid-cols-4" role="group" aria-label="Filter by risk">{(["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const).map((k) => <button key={k} aria-pressed={lvl === k} onClick={() => setLvl(lvl === k ? "ALL" : k)} className={`px-4 py-5 text-left ${lvl === k ? "pearl" : "flip"}`}><span className="font-medium text-dim">{{ CRITICAL: "Likely to run out", HIGH: "At risk", MEDIUM: "Watch", LOW: "Comfortable" }[k]}</span><span className="figure block"><Num value={f.data!.counts[k] ?? 0} /></span><span className="text-dim">{k === "LOW" ? `under ${f.data!.thresholds.medium! * 100}% chance` : `${f.data!.thresholds[k.toLowerCase()]! * 100}% chance or more`}</span></button>)}</div>
        <Demand f={f.data} />
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1fr_1.25fr]">
          <section className="panel isolate min-w-0 h-[560px] overflow-hidden"><LiveMap data={map as never} events={[]} focus={place} /></section>
          <section className="panel min-w-0 flex h-[560px] flex-col overflow-hidden"><div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3"><h2>{cells.length} district and group pairs</h2><select aria-label="State" className="rounded-md border border-line bg-ink px-2 py-1" value={place} onChange={(x) => setPlace(x.target.value)}><option value="">All states</option>{states.map((s) => <option key={s}>{s}</option>)}</select></div>
            <div className="flex-1 overflow-auto" tabIndex={0} aria-label="Risk list"><table className="w-full [&_td]:px-3.5 [&_th]:px-3.5"><thead><tr><Th>District</Th><Th>Group</Th><Th>Expected</Th><Th>In stock</Th><Th>Chance of shortage</Th></tr></thead><tbody>{cells.slice(0, 80).map((c) => <tr key={c.id + c.grp} className="hover:bg-raise"><Td>{c.name}</Td><Td className="font-semibold">{c.grp}</Td><Td>{c.expected}</Td><Td>{c.stock}</Td><Td><span className="flex items-center gap-2"><span className="h-2 w-14 overflow-hidden 2xl:w-20 rounded-full bg-raise"><span className={`fill block h-full rounded-full ${c.level === "CRITICAL" ? "bg-alarm" : c.level === "LOW" ? "bg-good" : "bg-warn"}`} style={{ width: `${c.probability * 100}%` }} /></span>{Math.round(c.probability * 100)}% <Tag v={c.level} /></span></Td></tr>)}</tbody></table>{cells.length === 0 && <p className="p-4 text-dim">Nothing at this level here.</p>}</div></section>
        </div>
        <section className="glide pt-6"><h2 className="big">How far off is it?</h2><p className="mt-5 mb-6 max-w-3xl text-lg text-dim">Each model forecast {e.test_weeks} past weeks using only the days before them, and the one in use was picked on earlier weeks. The trend model was added after an early look at these results, so treat its lead as slightly flattering. On average it misses a district and group’s weekly total by <b className="text-fg">{best.mae.toFixed(1)} units</b>, against {base.mae.toFixed(1)} for a plain 28-day average. Its 80% range held {Math.round(e.interval_80_coverage * 100)}% of the time. Stock counts only the district’s own banks, so nearby help is not included.</p>
          <div className="mt-3 overflow-x-auto"><table className="w-full"><thead><tr><Th>Model</Th><Th>Weekly error (MAE)</Th><Th>RMSE</Th><Th>Bias</Th><Th>National daily error</Th></tr></thead><tbody>{Object.entries(e.models).sort((x, y) => x[1].mae - y[1].mae).map(([m, s]) => <tr key={m} className={m === f.data!.model ? "bg-raise font-semibold" : ""}><Td>{m}{m === f.data!.model && ", in use"}</Td><Td>{s.mae.toFixed(2)}</Td><Td>{s.rmse.toFixed(2)}</Td><Td>{s.bias > 0 ? "+" : ""}{s.bias.toFixed(2)}</Td><Td>{s.national_daily_error_pct}%</Td></tr>)}</tbody></table></div></section></>}
      {w.data?.total && <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <section className="panel p-5 lg:col-span-1"><h2>Unmet demand by month</h2><p className="text-dim">{pct(w.data.total.unmet, w.data.total.requested)} of {n(w.data.total.requested)} units, all components</p><ul className="mt-3 space-y-2">{w.data.months.map((m) => <li key={m.month_start} className="grid grid-cols-[44px_1fr_108px] items-center gap-2"><span className="text-dim">{day(m.month_start, { month: "short" })}</span><span className="h-3 rounded-sm bg-raise"><span className="fill block h-full rounded-sm bg-pearl/70" style={{ width: pct(m.unmet, Math.max(...w.data!.months.map((x) => x.unmet))) }} /></span><span className="text-right">{n(m.unmet)} <span className="text-dim">{pct(m.unmet, m.requested)}</span></span></li>)}</ul></section>
        {([["Districts that miss most", w.data.districts.slice(0, 8).map((d) => [d.district, d] as const)], ["Hospitals that miss most", w.data.hospitals.map((h) => [h.name, h] as const)]] as const).map(([t, rows]) => <section key={t} className="panel p-5"><h2>{t}</h2><p className="text-dim">Share of requested units not received</p><ul className="mt-3 divide-y divide-line/60">{rows.map(([name, r]) => <li key={name} className="flex justify-between gap-3 py-1.5"><span className="truncate">{name}</span><b className="font-semibold">{pct(r.unmet, r.requested)}</b></li>)}</ul></section>)}</div>}
      {w.data?.loaded && <p className="text-dim">Warehouse last loaded {when(w.data.loaded.finished_at)}. Drills and live traffic are never counted as demand.</p>}
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="ADMIN"><Page_ /></Shell>; }
