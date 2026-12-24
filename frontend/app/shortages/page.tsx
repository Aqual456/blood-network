"use client";
import { useMemo, useState } from "react";
import { Body, Hero, Shell } from "@/components/shell";
import { Notice, useLoad } from "@/components/ui";
import { type Cover, get, type MapData } from "@/lib/api";

const GROUPS = ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"];
const CELL = { CRITICAL: "bg-alarm text-ink font-bold", HIGH: "bg-warn/80 text-ink font-semibold", MEDIUM: "bg-warn/20 text-warn", LOW: "text-dim" };

function Matrix() {
  const m = useLoad(() => get<MapData>("/ops/map"), 10000);
  const [state, setState] = useState("");
  const rows = useMemo(() => {
    const by = new Map<number, { name: string; state: string; cells: Record<string, Cover>; min: number }>();
    for (const c of m.data?.cover ?? []) {
      const r = by.get(c.id) ?? { name: c.name, state: c.state, cells: {}, min: Infinity };
      r.cells[c.grp] = c; r.min = Math.min(r.min, c.days_cover); by.set(c.id, r);
    }
    return [...by.values()].filter((r) => !state || r.state === state).sort((a, b) => a.min - b.min);
  }, [m.data, state]);
  const states = [...new Set((m.data?.cover ?? []).map((c) => c.state))].sort(), t = m.data?.thresholds_days;
  return (
    <>
      <Hero title="Days left" lead="Red cell cover by district: how long today's stock lasts at the average demand of the past 28 days. Worst first. This is today, not a forecast.">
        <select aria-label="State" className="min-h-14 rounded-full border-2 border-line bg-ink px-6 text-lg font-bold" value={state} onChange={(e) => setState(e.target.value)}><option value="">All states</option>{states.map((s) => <option key={s}>{s}</option>)}</select>
      </Hero>
      <Body>
      {m.error && <Notice>{m.error}</Notice>}
      {t && <p className="flex flex-wrap gap-2 font-semibold"><span className={`rounded-full px-4 py-1.5 ${CELL.CRITICAL}`}>Critical: under {t.critical} day</span><span className={`rounded-full px-4 py-1.5 ${CELL.HIGH}`}>High: under {t.high} days</span><span className={`rounded-full px-4 py-1.5 ${CELL.MEDIUM}`}>Medium: under {t.medium} days</span><span className="px-2 py-1 text-dim">Low: {t.medium} days or more</span></p>}
      <div className="panel overflow-x-auto"><table className="w-full border-collapse"><thead><tr><th className="sticky left-0 bg-panel px-5 py-4 text-left font-medium text-dim">District</th>{GROUPS.map((g) => <th key={g} className="px-3 py-2 text-right font-medium text-dim">{g}</th>)}</tr></thead>
        <tbody>{rows.map((r) => <tr key={r.state + r.name} className="border-t border-line/60"><th scope="row" className="sticky left-0 bg-panel px-5 py-2.5 text-left text-lg font-bold tracking-tight whitespace-nowrap">{r.name} <span className="font-normal text-dim">{r.state}</span></th>
          {GROUPS.map((g) => { const c = r.cells[g]; return <td key={g} className={`px-3 py-2.5 text-right text-lg ${c ? CELL[c.level] : "text-dim"}`} title={c ? `${c.stock} units, ${c.daily_demand} needed per day` : "No demand in 28 days"}>{c ? c.days_cover.toFixed(1) : "–"}</td>; })}</tr>)}</tbody></table>
        {!m.data && !m.error && <p className="p-4 text-dim">Loading…</p>}</div>
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="ADMIN"><Matrix /></Shell>; }
