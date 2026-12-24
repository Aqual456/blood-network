"use client";
import { type FormEvent, useState } from "react";
import { Body, Hero, Shell, useUser } from "@/components/shell";
import { Button, Field, field, Notice, Tag, Td, Th, useAction, useLoad, when, words } from "@/components/ui";
import { get, post } from "@/lib/api";

type Cell = { component: string; abo: string; rhd: string; available: number; reserved: number; expiring: number };
type Res = { id: string; status: string; hospital: string; distance_km: number; severity: string; component: string; hold_expires_at: string; simulated: boolean; units: { unit_no: string; group: string; expires_at: string }[] };
type Donor = { id: string; name: string; group: string; phone: string };
const NEXT: Record<string, [string, string]> = { HELD: ["CONFIRMED", "Confirm"], CONFIRMED: ["DISPATCHED", "Dispatch"] };
const COMP = ["RED_CELLS", "PLATELETS", "PLASMA", "WHOLE_BLOOD", "CRYO"], GROUPS = ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"];

function Desk() {
  const me = useUser(), a = useAction(), inv = useLoad(() => get<Cell[]>("/inventory/summary"), 8000), res = useLoad(() => get<{ items: Res[] }>("/reservations?limit=30"), 5000), don = useLoad(() => get<Donor[]>("/donors?limit=8"));
  const [phones, setPhones] = useState<Record<string, string>>({});
  const [ok, setOk] = useState<string | null>(null);
  const avail = useLoad(() => get<{ is_operational: boolean }>("/bank/availability")), open = avail.data?.is_operational ?? true;
  const reload = () => Promise.all([inv.reload(), res.reload()]);
  const add = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget, f = new FormData(form), g = String(f.get("group"));
    const r = await a.run(() => post<{ registered: number; expires_at: string }>("/inventory", { abo: g.slice(0, -1), rhd: g.endsWith("+") ? "POS" : "NEG", component: f.get("component"), count: Number(f.get("count")), batch_no: f.get("batch"), collected_at: new Date(String(f.get("collected"))).toISOString(), storage_location: f.get("loc") }));
    if (r) { setOk(`${r.registered} units added. They expire on ${when(r.expires_at)}.`); form.reset(); reload(); }
  };
  const move = (id: string, to: string) => a.run(async () => { await post(`/reservations/${id}/transition`, { to }); await reload(); });
  const at = (c: string, g: string) => inv.data?.find((x) => x.component === c && x.abo + (x.rhd === "POS" ? "+" : "-") === g);
  return (
    <>
      <Hero title="Send blood" lead={me.org_name}><Button className="min-h-14 bg-ink px-7 text-lg" disabled={a.busy || !avail.data} onClick={() => a.run(async () => { await post("/bank/availability", { is_operational: !open }, {}, "PATCH"); await avail.reload(); })}>{open ? "Stop taking new reservations" : "Take reservations again"}</Button></Hero>
      <Body>
      {a.error && <Notice>{a.error}</Notice>}{!open && <Notice tone="warn">Hospitals cannot see or reserve your stock. Existing reservations still stand.</Notice>}{ok && <Notice tone="good">{ok}</Notice>}
      <section className="panel overflow-x-auto"><h2 className="px-5 pt-6 pb-3">Reservations to prepare</h2><table className="w-full"><thead><tr><Th>Urgency</Th><Th>Hospital</Th><Th>Units</Th><Th>Status</Th><Th /></tr></thead><tbody>{res.data?.items.map((r) => <tr key={r.id}><Td><Tag v={r.severity} />{r.simulated && <span className="text-dim"> drill</span>}</Td><Td>{r.hospital} <span className="text-dim">{r.distance_km} km</span></Td><Td>{words(r.component)}: {r.units.map((u) => `${u.unit_no} (${u.group})`).join(", ")}</Td><Td><Tag v={r.status} />{r.status === "HELD" && <span className="text-dim"> until {when(r.hold_expires_at)}</span>}</Td><Td><div className="flex justify-end gap-2">{NEXT[r.status] && <><Button tone="primary" disabled={a.busy} onClick={() => move(r.id, NEXT[r.status]![0])}>{NEXT[r.status]![1]}</Button><Button disabled={a.busy} onClick={() => move(r.id, "CANCELLED")}>Cancel</Button></>}</div></Td></tr>)}</tbody></table>{res.data?.items.length === 0 && <p className="p-4 text-dim">No reservations. New ones appear here within seconds.</p>}</section>
      <div className="grid gap-5 lg:grid-cols-[1fr_400px]">
        <section className="panel self-start overflow-x-auto"><h2 className="px-5 pt-6 pb-3">Stock</h2><table className="w-full"><thead><tr><Th>Component</Th>{GROUPS.map((g) => <Th key={g}>{g}</Th>)}</tr></thead><tbody>{COMP.map((c) => <tr key={c}><Td className="font-medium whitespace-nowrap">{words(c)}</Td>{GROUPS.map((g) => { const x = at(c, g); return <Td key={g}>{x?.available ? <b className="text-2xl font-extrabold tracking-tight text-good">{x.available}</b> : <span className="text-dim">0</span>}{!!x?.reserved && <span className="block text-xs text-link">{x.reserved} held</span>}{!!x?.expiring && <span className="block text-xs text-warn">{x.expiring} soon</span>}</Td>; })}</tr>)}</tbody></table><p className="px-4 py-3 text-dim">“Soon” means the unit expires within 3 days.</p></section>
        <form onSubmit={add} className="panel pearl space-y-5 self-start p-7"><h2>Register units</h2>
          <div className="grid grid-cols-2 gap-3"><Field label="Group"><select name="group" className={field}>{GROUPS.map((g) => <option key={g}>{g}</option>)}</select></Field><Field label="Units"><input name="count" type="number" min={1} max={100} defaultValue={5} required className={field} /></Field></div>
          <Field label="Component"><select name="component" className={field}>{COMP.map((c) => <option key={c} value={c}>{words(c)}</option>)}</select></Field>
          <Field label="Collected"><input name="collected" type="datetime-local" required className={field} /></Field>
          <Field label="Batch number"><input name="batch" required minLength={2} maxLength={40} pattern="[A-Za-z0-9_\/\-]+" className={field} /></Field><Field label="Storage location"><input name="loc" maxLength={60} className={field} /></Field>
          <Button tone="primary" className="min-h-16 w-full text-xl" disabled={a.busy}>Add to stock</Button></form>
      </div>
      <section className="panel overflow-x-auto"><h2 className="px-5 pt-6 pb-3">Donors</h2><p className="px-5 text-dim">Phone numbers are stored encrypted. Showing one is recorded in the audit log.</p><table className="w-full"><thead><tr><Th>Donor</Th><Th>Group</Th><Th>Phone</Th><Th /></tr></thead><tbody>{don.data?.map((d) => <tr key={d.id}><Td>{d.name}</Td><Td>{d.group}</Td><Td>{phones[d.id] ?? d.phone}</Td><Td><div className="text-right">{!phones[d.id] && <Button onClick={() => a.run(async () => { const p = await post<{ phone: string }>(`/donors/${d.id}/reveal-phone`); setPhones((x) => ({ ...x, [d.id]: p.phone })); })}>Show number</Button>}</div></Td></tr>)}</tbody></table></section>
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="BLOOD_BANK"><Desk /></Shell>; }
