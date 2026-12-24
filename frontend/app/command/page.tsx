"use client";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Num } from "@/components/motion";
import { Pulse } from "@/components/pulse";
import { splash } from "@/components/cells";
import { Ribbon } from "@/components/play";
import { Body, Hero, Shell } from "@/components/shell";
import { Button, Field, field, Notice, Stats, useAction, useLoad, words } from "@/components/ui";
import { type FeedEvent, get, type MapData, post, stream } from "@/lib/api";

const LiveMap = dynamic(() => import("@/components/live-map"), { ssr: false });
type Overview = Record<"hospitals" | "blood_banks" | "banks_offline" | "units_available" | "units_expiring" | "active_requests" | "short_requests" | "pending_reservations" | "outbox_pending", number> & { median_match_ms: number | null; transport: string };
type Integrity = { checks: Record<string, number>; healthy: boolean; took_ms: number };
type Sim = { id: string; status: string; result: { outcomes?: Record<string, number>; units?: Record<string, number>; reserve_ms?: Record<string, number> } | null };
type RaceRow = { contenders: number; units: number; told_success: number; double_booked_units: number; patients_without_blood: number; think_ms: number };
const n = (x: number | null | undefined) => (x ?? 0).toLocaleString("en-IN");

function line(e: FeedEvent): [string, string, string] {
  const p = e.payload, need = `${p.quantity} × ${p.group} ${words(p.component ?? "").toLowerCase()}`, u = `${p.units} unit${p.units === 1 ? "" : "s"}`;
  switch (e.event_type) {
    case "RequestCreated": return ["text-fg", `${words(p.severity)} request`, `${need} for ${p.hospital}`];
    case "UnitsReserved": return ["text-fg", `${u} reserved`, `${p.bank} → ${p.hospital}, ${p.distance_km} km`];
    case "RequestUnmet": return ["text-alarm", `Short by ${p.short_by}`, `${p.group} ${words(p.component).toLowerCase()} in ${p.district}`];
    case "RequestCancelled": return ["text-dim", "Request cancelled", p.hospital];
    case "RequestNeedsReview": return ["text-warn", "Needs a clinician", `Special phenotype at ${p.hospital}`];
    case "ReservationConfirmed": return ["text-link", "Confirmed", `${u} at ${p.bank}`];
    case "ReservationDispatched": return ["text-good", "Dispatched", `${u}, ${p.bank} → ${p.hospital}`];
    case "ReservationReceived": return ["text-good", "Received", `${u} at ${p.hospital}`];
    case "ReservationCancelled": return ["text-dim", "Reservation cancelled", `${u} back at ${p.bank}`];
    case "ReservationExpired": return ["text-warn", "Hold lapsed", `${u} back at ${p.bank}`];
    case "UnitsRegistered": return ["text-good", `${u} added`, `${p.group} at ${p.bank}`];
    case "UnitsExpired": return ["text-warn", `${u} expired`, p.bank];
    case "UnitDiscarded": return ["text-dim", "Unit discarded", p.reason];
    case "BankAvailabilityChanged": return [p.operational ? "text-good" : "text-alarm", p.operational ? "Bank back online" : "Bank unavailable", p.bank];
    case "EmergencyBroadcast": return ["text-alarm", `Broadcast to ${p.region}`, p.message];
    case "AccountDecided": return ["text-fg", `Account ${words(p.status).toLowerCase()}`, ""];
    case "SimulationStarted": return ["text-warn", "Drill started", `${p.requests} requests`];
    case "SimulationFinished": return ["text-warn", "Drill finished", `${p.units?.reserved ?? 0} of ${p.units?.requested ?? 0} units found`];
    default: return ["text-dim", e.event_type, ""];
  }
}

function Drill({ states, onFocus, refresh }: { states: [string, string][]; onFocus: (s: string) => void; refresh: () => void }) {
  const [f, set] = useState({ requests: 60, severity: "CRITICAL", state: "KA", duration_s: 12 });
  const [sim, setSim] = useState<Sim | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const a = useAction();
  const start = async () => {
    setMsg(null); setSim(null);
    onFocus(states.find(([c]) => c === f.state)?.[1] ?? "");
    await a.run(async () => {
      const { simulation_id } = await post<{ simulation_id: string }>("/ops/simulations", { ...f, state: f.state || null });
      for (let i = 0; i < 120; i++) {
        await new Promise((ok) => setTimeout(ok, 1000));
        const s = (await get<Sim[]>("/ops/simulations")).find((x) => x.id === simulation_id);
        if (s && s.status !== "RUNNING") { setSim(s); break; }
      }
      refresh();
    });
  };
  const reset = () => a.run(async () => {
    const r = await post<{ requests_cancelled: number }>("/ops/simulations/reset");
    setSim(null); setMsg(`${r.requests_cancelled} simulated requests cancelled. Their units are back in stock.`); refresh();
  });
  const r = sim?.result;
  return (
    <section className="panel pearl space-y-4 p-6">
      <h2>Emergency drill</h2>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Region"><select className={field} value={f.state} onChange={(e) => { set({ ...f, state: e.target.value }); onFocus(states.find(([c]) => c === e.target.value)?.[1] ?? ""); }}><option value="">All states</option>{states.map(([c, s]) => <option key={c} value={c}>{s}</option>)}</select></Field>
        <Field label="Severity"><select className={field} value={f.severity} onChange={(e) => set({ ...f, severity: e.target.value })}><option value="CRITICAL">Critical</option><option value="URGENT">Urgent</option><option value="MIXED">Mixed</option></select></Field>
        <Field label={`Requests: ${f.requests}`}><input type="range" min={5} max={300} step={5} value={f.requests} onChange={(e) => set({ ...f, requests: +e.target.value })} className="w-full accent-alarm" /></Field>
        <Field label={`Duration: ${f.duration_s} s`}><input type="range" min={0} max={60} value={f.duration_s} onChange={(e) => set({ ...f, duration_s: +e.target.value })} className="w-full accent-alarm" /></Field>
      </div>
      <Button tone="alarm" className="min-h-14 w-full text-lg" disabled={a.busy} onClick={start}>{a.busy ? "Working…" : "Simulate emergency"}</Button>
      <Button className="w-full" disabled={a.busy} onClick={reset}>Reset simulated data</Button>
      {a.error && <Notice>{a.error}</Notice>}
      {msg && <Notice tone="good">{msg}</Notice>}
      {r && (sim?.status === "FINISHED" ? <p role="status">Found <b>{n(r.units?.reserved)}</b> of <b>{n(r.units?.requested)}</b> units. {n(r.outcomes?.RESERVED)} requests fully covered, {n((r.outcomes?.PARTIALLY_RESERVED ?? 0) + (r.outcomes?.UNMET ?? 0))} short. Median reservation {r.reserve_ms?.p50} ms, p99 {r.reserve_ms?.p99} ms.</p> : <Notice>The drill failed. Check the API log.</Notice>)}
    </section>
  );
}

type Flow = { running: boolean; per_minute: number; requests: number; errors: number; stops_in_s: number };
function Traffic() {
  const t = useLoad(() => get<Flow>("/ops/traffic"), 3000), a = useAction(), f = t.data;
  const set = (per_minute: number) => a.run(async () => { await post("/ops/traffic", { per_minute }); await t.reload(); });
  return (
    <section className="panel pearl space-y-4 p-6">
      <h2>Live traffic</h2>
      <div className="grid grid-cols-4 gap-1 rounded-full bg-ink p-1" role="group" aria-label="Requests per minute">{([[0, "Off"], [30, "Calm"], [120, "Busy"], [480, "Surge"]] as const).map(([v, l]) => { const on = (f?.per_minute ?? 0) === v; return <button key={v} aria-pressed={on} disabled={a.busy} onClick={() => set(v)} className={`min-h-10 rounded-full font-bold transition ${on ? "bg-pearl text-ink" : "text-dim hover:text-fg"}`}>{l}</button>; })}</div>
      {a.error && <Notice>{a.error}</Notice>}
      <p className="text-dim">{f?.running ? `${f.per_minute} synthetic requests a minute. ${n(f.requests)} served${f.errors ? `, ${f.errors} errors` : ", no errors"}. Stops in ${Math.ceil(f.stops_in_s / 60)} min.` : "Hospitals ask, banks dispatch and donors give, continuously, through the real engine. Synthetic data."}</p>
    </section>
  );
}

function Proof({ integrity }: { integrity: Integrity | null }) {
  const [race, setRace] = useState<{ naive: RaceRow; safe: RaceRow } | null>(null);
  const a = useAction(), bad = Object.entries(integrity?.checks ?? {}).filter(([, v]) => v > 0);
  const Row = ({ t, r, tone }: { t: string; r: RaceRow; tone: string }) => (
    <div>
      <div className="flex justify-between gap-2"><span>{t}</span><b className={tone}>{n(r.double_booked_units)} double-booked</b></div>
      <div className="mt-1 flex h-2.5 overflow-hidden rounded-sm bg-ink" role="img" aria-label={`${r.double_booked_units} of ${r.units} units double-booked`}>
        <i className="fill bg-alarm" style={{ width: `${(100 * r.double_booked_units) / r.units}%` }} /><i className="fill bg-good" style={{ width: `${(100 * (Math.min(r.told_success - r.patients_without_blood, r.units) - r.double_booked_units)) / r.units}%` }} />
      </div>
      <p className="mt-1 text-dim">{r.patients_without_blood ? `${n(r.patients_without_blood)} hospitals were promised blood that did not exist.` : `${n(r.told_success)} hospitals got a unit. The rest were told the truth.`}</p>
    </div>
  );
  return (
    <section className="panel space-y-4 p-6">
      <h2>Can two hospitals get the same bag?</h2>
      {integrity && (bad.length === 0
        ? <p><b className="text-good">0 double bookings.</b> <span className="text-dim">{Object.keys(integrity.checks).length} integrity checks pass on the live database, in {integrity.took_ms} ms.</span></p>
        : <Notice>Integrity check failed: {bad.map(([k, v]) => `${words(k)} (${v})`).join(", ")}</Notice>)}
      <Button className="w-full" disabled={a.busy} onClick={async () => { const r = await a.run(() => post<{ naive: RaceRow; safe: RaceRow }>("/ops/labs/race", { contenders: 1000, units: 200 })); if (r) setRace(r); }}>{a.busy ? "Racing 1,000 hospitals…" : "Race 1,000 hospitals for 200 units"}</Button>
      {a.error && <Notice>{a.error}</Notice>}
      {race && <div className="space-y-3"><Row t="Read, then write" r={race.naive} tone="text-alarm" /><Row t="Lock, then write (ours)" r={race.safe} tone="text-good" /><p className="text-xs text-dim">Runs on separate lab tables. Both versions use transactions and the same 0–{race.safe.think_ms} ms of work between read and write.</p></div>}
    </section>
  );
}

/** Quiet periods: rows slide in one by one. Surges: refresh every 1.5 s without motion, so the list stays readable. */
function useReadable(events: FeedEvent[]) {
  const [view, set] = useState<{ rows: FeedEvent[]; calm: boolean }>({ rows: [], calm: false });
  const latest = useRef(events), at = useRef(0), timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  latest.current = events;
  useEffect(() => {
    const top = view.rows[0]?.id ?? 0, fresh = events.filter((e) => e.id > top).length;
    if (!fresh || timer.current) return;
    const burst = fresh > 3 || performance.now() - at.current < 400, show = () => { timer.current = undefined; at.current = performance.now(); set({ rows: latest.current, calm: !burst }); };
    if (burst && view.rows.length) timer.current = setTimeout(show, 1500); else show();
  }, [events, view.rows]);
  useEffect(() => () => clearTimeout(timer.current), []);
  return view;
}

function Centre() {
  const [events, setEvents] = useState<FeedEvent[]>([]);
  const [live, setLive] = useState(false);
  const [focus, setFocus] = useState("");
  const queue = useRef<FeedEvent[]>([]);
  const ov = useLoad(() => get<Overview>("/ops/overview"), 2500), mp = useLoad(() => get<MapData>("/ops/map"), 6000), it = useLoad(() => get<Integrity>("/ops/integrity"), 5000);
  const dist = useLoad(() => get<{ state_code: string; state_name: string }[]>("/ops/districts"));

  useEffect(() => {
    get<FeedEvent[]>("/ops/feed").then((h) => setEvents((cur) => merge(h, cur))).catch(() => {});
    const stop = stream((e) => queue.current.push(e), setLive);
    const t = setInterval(() => { if (queue.current.length) { const q = queue.current.splice(0); setEvents((cur) => merge(q, cur)); } }, 200); // batch renders during a surge
    return () => { stop(); clearInterval(t); };
  }, []);

  const feed = useReadable(events);
  const o = ov.data, states = [...new Map((dist.data ?? []).map((d) => [d.state_code, d.state_name]))] as [string, string][];
  const critical = mp.data?.districts.filter((d) => d.level === "CRITICAL") ?? [];
  const kpi: [string, React.ReactNode, string, string?][] = o ? [
    ["Units available", <Num key="n" value={o.units_available} />, "", `${n(o.units_expiring)} expire within 3 days`],
    ["Active requests", <Num key="n" value={o.active_requests} />, "", "last 24 hours"],
    ["Requests short of blood", <Num key="n" value={o.short_requests} />, o.short_requests ? "text-alarm" : "", "last 24 hours"],
    ["Holds awaiting a bank", <Num key="n" value={o.pending_reservations} />, o.pending_reservations ? "text-warn" : ""],
    ["Median time to match", o.median_match_ms == null ? "–" : <Num key="n" value={o.median_match_ms} format={(x) => `${Math.round(x)} ms`} />, "", "request to reservation"],
    ["Blood banks", <Num key="n" value={o.blood_banks} />, "", `${n(o.hospitals)} hospitals${o.banks_offline ? `, ${o.banks_offline} offline` : ""}`],
  ] : [];
  return (
    <>
      <Alarm events={events} />
      <Hero title="Command centre" lead={<><span role="status" className="block">{live ? "National command centre, live" : "Reconnecting…"}</span>{o && <span>Events via {o.transport === "kafka" ? "Kafka" : "the outbox directly (Kafka is off)"}{o.outbox_pending ? `, ${n(o.outbox_pending)} waiting` : ""}</span>}</>} />
      <Stats cols="bg-ink md:grid-cols-3 xl:grid-cols-6" items={kpi.map(([label, value, tone, note]) => ({ label, value, tone, note: note ?? "\u00a0" }))} />
      <LiveRibbon events={events} />
      <Body>
      {ov.error && <Notice>{ov.error} Figures may be out of date.</Notice>}
      <div className="grid gap-4 lg:grid-cols-[1fr_370px] xl:grid-cols-[1fr_360px_340px]">
        <section className="panel relative isolate flex min-h-[620px] flex-col overflow-hidden">
          <div className="relative flex-1"><div className="absolute inset-0"><LiveMap data={mp.data} events={events} focus={focus} /></div></div>
          <div className="flex flex-wrap gap-x-5 gap-y-1 border-t border-line px-4 py-2 text-dim">
            <span><i className="mr-1.5 inline-block size-2.5 rounded-full bg-good" />Blood bank, sized by stock</span><span><i className="mr-1.5 inline-block size-2.5 rounded-full border border-alarm bg-alarm/25" />Critical shortage</span><span><i className="mr-1.5 inline-block size-2.5 rounded-full border border-dashed border-warn" />Low cover</span><span><i className="mr-1.5 inline-block h-0.5 w-4 bg-pearl align-middle" />Reservation</span><span><i className="mr-1.5 inline-block size-2.5 rounded-full bg-alarm" />Request short</span>
          </div>
        </section>
        <div className="space-y-4"><Traffic /><Drill states={states} onFocus={setFocus} refresh={() => { ov.reload(); mp.reload(); it.reload(); }} /><Proof integrity={it.data} /></div>
        <section className="panel flex max-h-[720px] min-h-80 flex-col lg:col-span-2 xl:col-span-1 xl:max-h-[820px]">
          <h2 className="border-b border-line px-5 py-5">Activity</h2>
          <ol className="flex-1 overflow-y-auto" tabIndex={0} aria-label="Activity feed">{feed.rows.length === 0 && <li className="p-4 text-dim">Nothing yet. Start a drill to see the network respond.</li>}
            {feed.rows.slice(0, 120).map((e) => { const [c, t, d] = line(e); return <li key={e.id} className={`${feed.calm ? "arrive " : ""}flip border-b border-line/50 px-5 py-2.5`}><div className="flex justify-between gap-2"><b className={`font-semibold ${c}`}>{t}</b><span className="text-xs whitespace-nowrap text-dim">{e.is_simulated && "Drill, "}{new Date(e.occurred_at).toLocaleTimeString("en-IN", { hour12: false })}</span></div><p className="text-dim">{d}</p></li>; })}</ol>
        </section>
      </div>
      <Pulse />
      {critical.length > 0 && <section><h2 className="big mb-6">Running out</h2><ul className="border-t border-line">{critical.slice(0, 6).map((d) => <li key={d.id} className="flip flex flex-wrap items-baseline justify-between gap-x-8 border-b border-line px-2 py-4"><span className="text-3xl font-extrabold tracking-[-0.05em] sm:text-5xl">{d.name}</span><span className="text-xl font-bold text-alarm sm:text-3xl">{d.grp}, {d.days_cover} days left</span></li>)}</ul></section>}
      </Body>
    </>
  );
}
/** The last few events as a ribbon. The full, readable list is under Activity. */
function LiveRibbon({ events }: { events: FeedEvent[] }) {
  const [items, set] = useState<string[]>([]), latest = useRef(events), top = useRef(0);
  latest.current = events;
  const some = events.length > 0;
  useEffect(() => {
    const load = () => set(latest.current.slice(0, 8).map((e) => { const [, t, d] = line(e); return `${t} ${d}`.trim(); }));
    if (some) load();
    const t = setInterval(load, 12000);
    return () => clearInterval(t);
  }, [some]);
  // Every event stirs the cells above: the page beats with the network.
  useEffect(() => {
    const id = events[0]?.id ?? 0, fresh = top.current ? events.filter((e) => e.id > top.current).length : 0;
    top.current = Math.max(top.current, id);
    for (let i = 0; i < Math.min(fresh, 3); i++) splash(0.45 + Math.random() * 0.5, 0.2 + Math.random() * 0.6);
  }, [events]);
  return <div aria-hidden className="border-b border-line bg-ink py-4 text-3xl font-extrabold tracking-[-0.045em] sm:text-5xl">{items.length ? <Ribbon items={items} /> : <span className="invisible">.</span>}</div>;
}
function merge(a: FeedEvent[], b: FeedEvent[]) {
  return [...new Map([...a, ...b].map((e) => [e.id, e])).values()].sort((x, y) => y.id - x.id).slice(0, 400);
}
/** The newest emergency slides in over the page, one at a time, and leaves by itself. */
function Alarm({ events }: { events: FeedEvent[] }) {
  const [now, set] = useState<FeedEvent | null>(null), seen = useRef(-1);
  useEffect(() => {
    if (seen.current < 0) { if (events[0]) seen.current = events[0].id; return; }
    const e = events.find((x) => x.id > seen.current && (x.event_type === "EmergencyBroadcast" || (x.event_type === "RequestUnmet" && x.payload.severity === "CRITICAL")));
    if (events[0]) seen.current = Math.max(seen.current, events[0].id);
    if (e) set(e);
  }, [events]);
  useEffect(() => { if (!now) return; const t = setTimeout(() => set(null), 7000); return () => clearTimeout(t); }, [now]);
  if (!now) return null;
  const [, t, d] = line(now);
  return <aside key={now.id} role="alert" className="toast fixed left-4 bottom-4 z-40 w-[min(92vw,380px)] rounded-2xl bg-alarm p-5 text-ink shadow-2xl"><div className="flex justify-between gap-3"><b className="text-xl leading-tight font-bold">{t}</b><button className="font-semibold underline underline-offset-2" onClick={() => set(null)}>Close</button></div><p className="mt-1 font-medium">{d}</p>{now.is_simulated && <p className="mt-2 font-semibold">Drill, no patient involved</p>}<Link href="/messages" className="mt-2 inline-block font-semibold underline underline-offset-2">See who was alerted</Link></aside>;
}

export default function Page() { return <Shell role="ADMIN"><Centre /></Shell>; }
