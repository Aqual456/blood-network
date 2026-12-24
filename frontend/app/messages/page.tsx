"use client";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Num } from "@/components/motion";
import { Body, Hero, Shell } from "@/components/shell";
import { Button, Field, field, Notice, Stats, useAction, useLoad, words } from "@/components/ui";
import { splash } from "@/components/cells";
import { get, type Message, type Messages, post } from "@/lib/api";

const TO = { HOSPITAL: "Hospital", BLOOD_BANK: "Blood bank", NATIONAL: "National desk", REGION: "Region", USER: "Person" };
const TONE = { EMERGENCY: "bg-alarm text-ink", HIGH: "bg-warn text-ink", NORMAL: "bg-raise text-fg" };
const STEP = { QUEUED: 1, SENDING: 2, DELIVERED: 3, FAILED: 2, IN_APP: 0 };
const time = (s: string) => new Date(s).toLocaleTimeString("en-IN", { hour12: false });

function Track({ m }: { m: Message }) {
  const at = STEP[m.status], bad = m.status === "FAILED";
  if (!at) return <p className="text-dim">Shown in the app only. n8n is not connected.</p>;
  return <ol className="flex gap-1.5" aria-label={`Delivery: ${words(m.status)}`}>{["Queued", "n8n", bad ? "Failed" : "Inbox"].map((t, i) => { const on = i < at || (bad && i === 2); return <li key={t} className="flex-1"><div className="h-1.5 overflow-hidden rounded-full bg-raise">{on && <div className={`fill h-full rounded-full ${bad && i === 2 ? "bg-alarm" : at === 3 ? "bg-good" : "bg-pearl"}`} style={{ animationDelay: `${i * 90}ms` }} />}</div><span className={`text-xs ${on ? "" : "text-dim"}`}>{t}</span></li>; })}</ol>;
}

function Desk() {
  const l = useLoad(() => get<Messages>("/ops/messages?limit=80"), 1000), d = useLoad(() => get<{ state_code: string; state_name: string }[]>("/ops/districts")), a = useAction();
  const [pick, setPick] = useState<string | null>(null), [only, setOnly] = useState(false), first = useRef<number | null>(null), [sent, setSent] = useState(false);
  const items = l.data?.items.filter((m) => !only || m.priority === "EMERGENCY") ?? [], s = l.data?.stats, open = items.find((m) => m.id === pick) ?? items[0];
  useEffect(() => { if (l.data && first.current === null) first.current = l.data.items[0]?.seq ?? 0; }, [l.data]);
  const states = [...new Map((d.data ?? []).map((x) => [x.state_code, x.state_name]))];
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault(); setSent(false);
    const form = e.currentTarget, f = new FormData(form);
    const ok = await a.run(() => post("/ops/messages/broadcast", { state: f.get("state"), group: f.get("group"), message: f.get("message") }));
    if (ok) { splash(0.5, 0.5); splash(0.8, 0.3); setSent(true); setPick(null); setOnly(false); (form.elements.namedItem("message") as HTMLTextAreaElement).value = ""; }
  };
  return (
    <>
      <Hero title="Messages" lead="Who was told, when, and whether it arrived. Every email stays on this computer in a local inbox.">
        {l.data?.links && <><a href={l.data.links.n8n} target="_blank" rel="noreferrer" className="btn btn-quiet inline-flex min-h-14 items-center rounded-full bg-ink px-7 text-lg font-bold">Open n8n</a><a href={l.data.links.inbox} target="_blank" rel="noreferrer" className="btn btn-primary inline-flex min-h-14 items-center rounded-full px-7 text-lg font-bold">Open inbox</a></>}
      </Hero>
      <Stats cols="bg-ink md:grid-cols-4" items={[{ label: "Delivered today", value: <Num value={s?.delivered ?? 0} /> }, { label: "Emergencies", value: <Num value={s?.emergencies ?? 0} />, tone: s?.emergencies ? "text-alarm" : "" }, { label: "Waiting", value: <Num value={s?.waiting ?? 0} />, tone: s?.waiting ? "text-warn" : "" }, { label: "Typical delivery", value: s?.median_ms == null ? "–" : <Num value={s.median_ms} format={(n) => (n < 1000 ? `${Math.round(n)} ms` : `${(n / 1000).toFixed(1)} s`)} /> }]} />
      <Body>
      {l.error && <Notice>{l.error}</Notice>}
      {!!s?.waiting && s.waiting_because && <Notice tone="warn">{s.waiting} waiting: {s.waiting_because}. They go out by themselves as soon as it answers.</Notice>}
      {l.data && !l.data.via_n8n && <Notice tone="warn">n8n is not running, so messages appear here but no email is sent. Start with start.bat to include it.</Notice>}
      <div className="grid items-start gap-5 lg:grid-cols-2 xl:grid-cols-[1fr_1.15fr_380px]">
        <section className="panel overflow-hidden"><div className="flex items-center justify-between border-b border-line px-5 py-4"><h2>Live</h2><button aria-pressed={only} onClick={() => setOnly(!only)} className={`rounded-full px-4 py-1.5 font-bold ${only ? "bg-pearl text-ink" : "bg-raise"}`}>Emergencies only</button></div>
          <ul className="max-h-[640px] overflow-y-auto">{items.length === 0 && l.data && <li className="p-4 text-dim">No messages yet. Send a broadcast, or run a drill in the command centre.</li>}
            {items.map((m) => <li key={m.id} className={first.current !== null && m.seq > first.current ? "arrive" : ""}><button onClick={() => setPick(m.id)} aria-current={open?.id === m.id} className={`block w-full border-b border-line/60 px-5 py-3.5 text-left ${open?.id === m.id ? "pearl" : "flip"}`}><span className="flex items-center justify-between gap-2"><span className={`rounded px-1.5 text-xs font-semibold ${TONE[m.priority]}`}>{words(m.priority)}</span><span className="text-xs text-dim">{m.is_simulated && "Drill, "}{time(m.created_at)}{m.status === "DELIVERED" ? ", delivered" : m.status === "FAILED" ? ", failed" : m.status === "IN_APP" ? "" : ", on its way"}</span></span><span className="mt-1 block text-lg leading-tight font-bold tracking-tight">{m.subject}</span><span className="text-dim">{TO[m.audience]}: {m.recipient_name}</span></button></li>)}</ul></section>
        <section className="lg:sticky lg:top-4">{open ? <article key={open.id} className="arrive overflow-hidden rounded-3xl border border-line bg-pearl text-ink"><div className="flex items-center justify-between gap-3 bg-ink px-5 py-3 text-pearl"><span className="truncate text-dim">To <b className="text-fg">{open.recipient_email}</b></span><span className={`rounded px-1.5 text-xs font-semibold ${TONE[open.priority]}`}>{words(open.priority)}</span></div>
          <div className="p-6">{open.is_simulated && <p className="mb-4 rounded bg-[#ffe9b8] px-3 py-2">This is a drill. No patient is involved.</p>}<h2 className={`${open.subject.length > 32 ? "text-[clamp(1.7rem,2.5vw,2.7rem)]" : "text-[clamp(2.2rem,4vw,4.2rem)]"} leading-[0.95] font-extrabold tracking-[-0.055em]`}>{open.subject}</h2><p className="mt-4 text-lg leading-relaxed">{open.body}</p><p className="mt-6 text-[#4b4842]">For {open.recipient_name}</p></div>
          <div className="space-y-2 bg-ink px-5 py-4 text-fg"><Track m={open} />{open.took_ms != null && <p className="text-dim">Delivered in {open.took_ms < 1000 ? `${open.took_ms} ms` : `${(open.took_ms / 1000).toFixed(1)} s`}</p>}{open.last_error && open.status !== "DELIVERED" && <p className="text-warn">{open.last_error}</p>}</div></article> : <p className="panel p-6 text-dim">Pick a message to read it as its recipient does.</p>}</section>
        <form onSubmit={send} className="panel pearl space-y-4 p-6 lg:max-xl:col-span-2"><h2>Emergency broadcast</h2><p className="text-dim">Goes to every blood bank in a state.</p>
          <div className="grid grid-cols-[1fr_90px] gap-3"><Field label="State"><select name="state" className={field}>{states.map(([c, n]) => <option key={c} value={c}>{n}</option>)}</select></Field><Field label="Group"><select name="group" className={field}>{["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"].map((g) => <option key={g}>{g}</option>)}</select></Field></div>
          <Field label="Message"><textarea name="message" required minLength={10} maxLength={500} rows={4} className={`${field} py-2`} placeholder="What happened, what you need, by when" /></Field>
          {a.error && <Notice>{a.error}</Notice>}{sent && !a.busy && <Notice tone="good">Sent. Watch it arrive on the left.</Notice>}<Button tone="alarm" className="min-h-16 w-full text-xl" disabled={a.busy || !states.length}>Send broadcast</Button></form>
      </div>
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="ADMIN"><Desk /></Shell>; }
