"use client";
import { type FormEvent, useRef, useState } from "react";
import { Body, Hero, Shell, useUser } from "@/components/shell";
import { Button, daysLeft, Field, field, Notice, Tag, Td, Th, useAction, useLoad, when, words } from "@/components/ui";
import { splash } from "@/components/cells";
import { get, post } from "@/lib/api";

type Req = { id: string; patient_ref: string; abo: string; rhd: string; component: string; quantity: number; reserved_quantity: number; fulfilled_quantity: number; severity: string; status: string; created_at: string };
type Match = { rank: number; unit_id: string; blood_bank: string; group: string; verdict: string; distance_km: number; expires_at: string; why: string[] };
type Matches = { request: { special_phenotype: boolean }; ranking: string; matches: Match[]; notice: string };
type Res = { id: string; status: string; blood_bank: string; distance_km: number; patient_ref: string; created_at: string; hold_expires_at: string; units: { unit_no: string; group: string }[] };
const group = (r: { abo: string; rhd: string }) => r.abo + (r.rhd === "POS" ? "+" : "−");

function Desk() {
  const me = useUser(), a = useAction(), reqs = useLoad(() => get<{ items: Req[] }>("/requests?limit=15"), 10000), res = useLoad(() => get<{ items: Res[] }>("/reservations?limit=15"), 10000);
  const [sel, setSel] = useState<Req | null>(null);
  const [m, setM] = useState<Matches | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const keys = useRef(new Map<string, string>()); // one key per intent: a double click or retry cannot reserve twice
  const open = (r: Req) => { setSel(r); setM(null); setDone(null); return a.run(async () => setM(await get<Matches>(`/requests/${r.id}/matches?limit=12`))); };
  const create = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget, f = new FormData(form), g = String(f.get("group"));
    const body = { patient_ref: f.get("ref"), abo: g.slice(0, -1), rhd: g.endsWith("+") ? "POS" : "NEG", component: f.get("component"), quantity: Number(f.get("quantity")), severity: f.get("severity"), special_phenotype: f.get("special") === "on" };
    const out = await a.run(() => post<{ id: string }>("/requests", body));
    if (!out) return;
    form.reset();
    await reqs.reload();
    await open({ ...body, id: out.id, reserved_quantity: 0, fulfilled_quantity: 0, status: body.special_phenotype ? "MANUAL_REVIEW" : "OPEN", created_at: new Date().toISOString() } as Req);
  };
  const reserve = async (r: Req) => {
    const key = keys.current.get(r.id) ?? crypto.randomUUID();
    keys.current.set(r.id, key);
    const out = await a.run(() => post<{ reserved: number; requested: number; fulfilled: number; status: string }>(`/requests/${r.id}/reserve`, undefined, { "Idempotency-Key": key }));
    if (out) {
      splash(0.7, 0.5);
      keys.current.delete(r.id);
      setSel({ ...r, status: out.status, reserved_quantity: out.reserved, fulfilled_quantity: out.fulfilled });
      setDone(out.status === "RESERVED" ? `All ${out.requested} units are held for you. The blood bank must confirm within 30 minutes.` : out.reserved ? `${out.reserved} of ${out.requested} units held. No more eligible stock within 120 km right now.` : "No eligible stock within 120 km right now. Call your regional coordinator.");
    }
    reqs.reload(); res.reload();
  };
  const move = (id: string, to: string) => a.run(async () => { await post(`/reservations/${id}/transition`, { to }); await Promise.all([reqs.reload(), res.reload()]); });
  const canReserve = sel && ["OPEN", "PARTIALLY_RESERVED", "UNMET"].includes(sel.status);
  return (
    <>
      <Hero title="Find blood" lead={me.org_name} />
      <Body>
      {a.error && <Notice>{a.error}</Notice>}
      <div className="grid gap-5 lg:grid-cols-[400px_1fr]">
        <form onSubmit={create} className="panel pearl space-y-5 self-start p-7"><h2>Request blood</h2>
          <Field label="Case number" hint="Never enter a patient's name."><input name="ref" required maxLength={40} pattern="[A-Za-z0-9_\/\-]+" title="Letters, numbers, hyphen, underscore and slash" className={field} /></Field>
          <div className="grid grid-cols-2 gap-3"><Field label="Patient group"><select name="group" className={field}>{["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"].map((g) => <option key={g}>{g}</option>)}</select></Field><Field label="Units"><input name="quantity" type="number" min={1} max={50} defaultValue={2} required className={field} /></Field></div>
          <Field label="Component"><select name="component" className={field}>{["RED_CELLS", "PLATELETS", "PLASMA", "WHOLE_BLOOD", "CRYO"].map((c) => <option key={c} value={c}>{c === "CRYO" ? "Cryoprecipitate" : words(c)}</option>)}</select></Field>
          <Field label="Urgency"><select name="severity" className={field}><option value="CRITICAL">Critical</option><option value="URGENT">Urgent</option><option value="ROUTINE">Routine</option></select></Field>
          <label className="flex gap-2"><input type="checkbox" name="special" className="mt-1 accent-(--color-fg)" /><span>Bombay (Oh), rare phenotype or known antibody <span className="block text-xs text-dim">Turns automatic matching off and sends the case to a specialist.</span></span></label>
          <Button tone="primary" className="min-h-16 w-full text-xl" disabled={a.busy}>Find blood</Button></form>
        <section className="panel min-h-72 p-6">{!sel ? <p className="big max-w-3xl !text-[clamp(2rem,4.6vw,4.6rem)] text-dim">Send a request, or open one below, to see ranked matches.</p> : <>
          <div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="!text-[clamp(1.8rem,3.2vw,3.2rem)]">{sel.quantity} × {group(sel)} {words(sel.component).toLowerCase()} for {sel.patient_ref}</h2><p className="text-dim"><Tag v={sel.severity} />, <Tag v={sel.status} />{m && m.matches.length > 0 && `. Ranked by ${m.ranking}.`}</p></div>
            {canReserve && <Button tone="alarm" className="min-h-14 text-lg" disabled={a.busy || !m?.matches.some((x) => x.verdict !== "REVIEW")} onClick={() => reserve(sel)}>Reserve best matches</Button>}</div>
          {done && <div className="mt-3"><Notice tone={done.startsWith("All") ? "good" : "warn"}>{done}</Notice></div>}
          {m?.request.special_phenotype && <div className="mt-3"><Notice tone="warn">Automatic matching is off for this patient. Even group O units can be fatal for a Bombay (Oh) recipient. Contact a transfusion specialist.</Notice></div>}
          {m && !m.request.special_phenotype && m.matches.length === 0 && <p className="mt-4 text-dim">No eligible stock within 120 km.</p>}
          {m && m.matches.length > 0 && <div className="mt-3 overflow-x-auto"><table className="w-full"><thead><tr><Th>#</Th><Th>Unit</Th><Th>Blood bank</Th><Th>Distance</Th><Th>Expiry</Th><Th>Why it ranks here</Th></tr></thead><tbody>{m.matches.map((x) => <tr key={x.unit_id}><Td>{x.rank}</Td><Td><b>{x.group}</b> <Tag v={x.verdict} /></Td><Td>{x.blood_bank}</Td><Td className="whitespace-nowrap">{x.distance_km} km</Td><Td className="whitespace-nowrap">{daysLeft(x.expires_at)}</Td><Td className="text-dim">{x.why[0]}</Td></tr>)}</tbody></table><p className="mt-3 text-dim">{m.notice}</p></div>}</>}</section>
      </div>
      <section className="panel overflow-x-auto"><h2 className="px-5 pt-6 pb-3">Reservations</h2><table className="w-full"><thead><tr><Th>Case</Th><Th>Blood bank</Th><Th>Units</Th><Th>Status</Th><Th /></tr></thead><tbody>{res.data?.items.map((r) => <tr key={r.id}><Td>{r.patient_ref}</Td><Td>{r.blood_bank} <span className="text-dim">{r.distance_km} km</span></Td><Td>{r.units.length} × {r.units[0]?.group}</Td><Td><Tag v={r.status} />{r.status === "HELD" && <span className="text-dim"> until {when(r.hold_expires_at)}</span>}</Td><Td><div className="flex justify-end gap-2">{r.status === "DISPATCHED" && <Button disabled={a.busy} onClick={() => move(r.id, "RECEIVED")}>Mark received</Button>}{["HELD", "CONFIRMED"].includes(r.status) && <Button disabled={a.busy} onClick={() => move(r.id, "CANCELLED")}>Cancel</Button>}</div></Td></tr>)}</tbody></table>{res.data?.items.length === 0 && <p className="p-4 text-dim">No reservations yet.</p>}</section>
      <section className="panel overflow-x-auto"><h2 className="px-5 pt-6 pb-3">Request history</h2><table className="w-full"><thead><tr><Th>Case</Th><Th>Need</Th><Th>Urgency</Th><Th>Status</Th><Th>Received</Th><Th>Sent</Th><Th /></tr></thead><tbody>{reqs.data?.items.map((r) => <tr key={r.id}><Td>{r.patient_ref}</Td><Td>{r.quantity} × {group(r)} {words(r.component).toLowerCase()}</Td><Td><Tag v={r.severity} /></Td><Td><Tag v={r.status} /></Td><Td>{r.fulfilled_quantity} of {r.quantity}</Td><Td className="whitespace-nowrap text-dim">{when(r.created_at)}</Td><Td><div className="text-right">{["OPEN", "PARTIALLY_RESERVED", "MANUAL_REVIEW"].includes(r.status) && <Button onClick={() => open(r)}>Open</Button>}</div></Td></tr>)}</tbody></table></section>
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="HOSPITAL"><Desk /></Shell>; }
