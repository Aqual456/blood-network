"use client";
import { useState } from "react";
import { Body, Hero, Shell } from "@/components/shell";
import { Button, field, Notice, Td, Th, useLoad, words } from "@/components/ui";
import { get } from "@/lib/api";

type Row = { id: number; occurred_at: string; actor_role: string; action: string; entity: string; entity_id: string; old_value: { status?: string } | null; new_value: { status?: string } | null; correlation_id: string | null; reason: string | null };
function Log() {
  const [cid, setCid] = useState("");
  const [applied, apply] = useState("");
  const l = useLoad(() => get<Row[]>(`/ops/audit?limit=100${applied ? `&correlation_id=${encodeURIComponent(applied)}` : ""}`));
  const trace = (v: string) => { setCid(v); apply(v); setTimeout(l.reload); };
  return (
    <>
      <Hero title="Audit log" lead="Written by database triggers. The application can add to this log but cannot change or delete it. Select a trace to follow one action through every table it touched." />
      <Body>
      <form className="flex max-w-3xl items-end gap-3" onSubmit={(e) => { e.preventDefault(); trace(cid.trim()); }}><input aria-label="Correlation ID" placeholder="Correlation ID" className={field} value={cid} onChange={(e) => setCid(e.target.value)} /><Button>Trace</Button>{applied && <Button type="button" onClick={() => trace("")}>Show all</Button>}</form>
      {l.error && <Notice>{l.error}</Notice>}
      <div className="panel overflow-x-auto"><table className="w-full"><thead><tr><Th>Time</Th><Th>Actor</Th><Th>Record</Th><Th>Change</Th><Th>Reason</Th><Th>Trace</Th></tr></thead><tbody>
        {l.data?.map((r) => <tr key={r.id}><Td className="whitespace-nowrap">{new Date(r.occurred_at).toLocaleString("en-IN", { hour12: false })}</Td><Td>{words(r.actor_role)}</Td><Td>{words(r.entity)} <span className="text-dim">{r.entity_id.slice(0, 8)}</span></Td><Td className="whitespace-nowrap">{r.new_value?.status ? <>{r.old_value?.status && <span className="text-dim">{words(r.old_value.status)} → </span>}{words(r.new_value.status)}</> : words(r.action.split(".")[1] ?? r.action)}</Td><Td className="text-dim">{r.reason}</Td><Td>{r.correlation_id && <button className="swipe font-bold text-link" onClick={() => trace(r.correlation_id!)}>{r.correlation_id.slice(0, 8)}</button>}</Td></tr>)}
      </tbody></table>{l.data?.length === 0 && <p className="p-4 text-dim">No entries. Changes appear here as they happen.</p>}</div>
      </Body>
    </>
  );
}
export default function Page() { return <Shell role="ADMIN"><Log /></Shell>; }
