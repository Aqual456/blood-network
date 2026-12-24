"use client";
import { type FormEvent, useState } from "react";
import { Body, Hero, Shell, useUser } from "@/components/shell";
import { Button, Field, field, Notice, useAction, useLoad, when } from "@/components/ui";
import { get, post } from "@/lib/api";

type Status = "PENDING" | "ACTIVE" | "REJECTED" | "SUSPENDED";
type Account = { id: string; email: string; role: "HOSPITAL" | "BLOOD_BANK" | "ADMIN"; status: Status; org_name: string; contact_name: string | null; licence_no: string | null; district: string | null; state: string | null; km_from_centre: number | null; same_licence: number; created_at: string; reviewed_at: string | null; reviewed_by: string | null; review_note: string | null };
const TABS: [Status, string][] = [["PENDING", "Waiting"], ["ACTIVE", "Active"], ["SUSPENDED", "Suspended"], ["REJECTED", "Rejected"]];
const ROLE = { HOSPITAL: "Hospital", BLOOD_BANK: "Blood bank", ADMIN: "Administrator" };
const EMPTY = { PENDING: "Nobody is waiting. New registrations appear here within 15 seconds.", ACTIVE: "No active accounts.", SUSPENDED: "No suspended accounts.", REJECTED: "No rejected registrations." };

function Card({ u, mine, done }: { u: Account; mine: boolean; done: (msg: string) => void }) {
  const a = useAction(), [ask, setAsk] = useState<"REJECTED" | "SUSPENDED" | null>(null), [note, setNote] = useState("");
  const decide = async (status: Status, text = "") => {
    const ok = await a.run(() => post(`/auth/users/${u.id}`, { status, note: text }, {}, "PATCH"));
    if (ok) done(`${u.org_name}: ${{ ACTIVE: "approved. They can sign in now", REJECTED: "rejected", SUSPENDED: "suspended. Their access has ended", PENDING: "" }[status]}.`);
  };
  return (
    <li className="flip border-b border-line px-2 py-6 sm:px-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0"><h2 className="text-2xl leading-none font-extrabold tracking-[-0.05em] sm:text-4xl">{u.org_name} <span className="text-base font-medium tracking-normal text-dim">{ROLE[u.role]}</span></h2>
          <p className="mt-2 text-dim">{[u.contact_name, u.email].filter(Boolean).join(", ")}</p>
          <p>{u.licence_no && <>Licence <b className="font-semibold">{u.licence_no}</b></>}{u.district && <span className="text-dim">{u.licence_no ? ", " : ""}{u.district}, {u.state}{u.km_from_centre != null && `, ${Math.round(u.km_from_centre)} km from the district centre`}</span>}</p>
          {u.same_licence > 0 && <p className="mt-1 text-warn">{u.same_licence} other account{u.same_licence > 1 ? "s use" : " uses"} this licence number. Check before approving.</p>}
          <p className="mt-1 text-xs text-dim">Registered {when(u.created_at)}{u.reviewed_at && `. ${u.status === "ACTIVE" ? "Approved" : u.status === "REJECTED" ? "Rejected" : "Suspended"} ${when(u.reviewed_at)}${u.reviewed_by ? ` by ${u.reviewed_by}` : ""}`}{u.review_note && `. Reason: ${u.review_note}`}</p></div>
        <div className="flex items-center gap-2">{mine ? <span className="text-dim">This is you</span> : <>
          {u.status !== "ACTIVE" && <Button tone="primary" disabled={a.busy} onClick={() => decide("ACTIVE")}>{u.status === "SUSPENDED" ? "Restore access" : "Approve"}</Button>}
          {u.status === "PENDING" && <Button disabled={a.busy} onClick={() => setAsk("REJECTED")}>Reject</Button>}
          {u.status === "ACTIVE" && <Button disabled={a.busy} onClick={() => setAsk("SUSPENDED")}>Suspend</Button>}</>}</div>
      </div>
      {ask && <form className="arrive mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); decide(ask, note); }}><div className="min-w-60 flex-1"><Field label="Reason (they see this when they sign in)"><input autoFocus required minLength={3} maxLength={300} className={field} value={note} onChange={(e) => setNote(e.target.value)} /></Field></div><Button tone="alarm" disabled={a.busy}>{ask === "REJECTED" ? "Reject registration" : "Suspend account"}</Button><Button type="button" onClick={() => setAsk(null)}>Cancel</Button></form>}
      {a.error && <div className="mt-3"><Notice>{a.error}</Notice></div>}
    </li>
  );
}

function Invite() {
  const a = useAction(), [link, setLink] = useState<{ url: string; email: string; until: string } | null>(null), [copied, setCopied] = useState(false);
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault(); setLink(null); setCopied(false);
    const form = e.currentTarget, r = await a.run(() => post<{ token: string; email: string; expires_at: string }>("/auth/invites", { email: new FormData(form).get("email") }));
    // After #, so the token never reaches a server log or a Referer header.
    if (r) { setLink({ url: `${location.origin}/invite#${r.token}`, email: r.email, until: r.expires_at }); form.reset(); }
  };
  return (
    <section className="panel pearl space-y-4 self-start p-6"><h2>Invite an administrator</h2>
      <p className="text-dim">Administrators see every hospital and approve accounts. The link works once, for 48 hours.</p>
      <form onSubmit={send} className="space-y-3"><Field label="Email"><input name="email" type="email" required className={field} /></Field><Button className="w-full" disabled={a.busy}>Create invitation link</Button></form>
      {a.error && <Notice>{a.error}</Notice>}
      {link && <div className="arrive space-y-2"><p>Send this to <b>{link.email}</b> yourself. It is shown only once and expires {when(link.until)}.</p><input readOnly aria-label="Invitation link" className={field} value={link.url} onFocus={(e) => e.target.select()} /><Button className="w-full" onClick={async () => { try { await navigator.clipboard.writeText(link.url); setCopied(true); } catch { setCopied(false); } }}>{copied ? "Copied" : "Copy link"}</Button></div>}
    </section>
  );
}

function Accounts() {
  const me = useUser(), [tab, setTab] = useState<Status>("PENDING"), [msg, setMsg] = useState<string | null>(null);
  const l = useLoad(() => get<{ counts: Record<string, number>; items: Account[] }>(`/auth/users?status=${tab}`), 10000);
  const items = l.data?.items.filter((u) => u.status === tab);
  return (
    <>
      <Hero title="Accounts" lead="Check the licence number with the issuing authority before approving. An approved hospital can reserve real units, and an approved bank’s stock is offered to everyone." />
      <Body>
      {msg && <Notice tone="good">{msg}</Notice>}{l.error && <Notice>{l.error}</Notice>}
      <div className="grid gap-5 lg:grid-cols-[1fr_380px]"><section>
        <div className="mb-3 flex flex-wrap gap-1" role="group" aria-label="Account status">{TABS.map(([s, t]) => <button key={s} aria-pressed={tab === s} onClick={() => { setTab(s); setMsg(null); setTimeout(l.reload); }} className={`min-h-12 rounded-full px-5 text-lg font-bold transition ${tab === s ? "bg-pearl text-ink" : "text-dim hover:text-fg"}`}>{t} {l.data?.counts[s] ?? 0}</button>)}</div>
        <ul className="border-t border-line">{items?.map((u) => <Card key={u.id} u={u} mine={u.id === me.id} done={(m) => { setMsg(m); l.reload(); dispatchEvent(new Event("accounts-changed")); }} />)}{items?.length === 0 && <li className="py-8 text-xl font-semibold text-dim">{EMPTY[tab]}</li>}</ul></section>
        <Invite /></div>
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="ADMIN"><Accounts /></Shell>; }
