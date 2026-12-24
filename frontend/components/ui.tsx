"use client";
import { type ComponentProps, type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api";

export function Button({ tone = "quiet", className = "", ...p }: ComponentProps<"button"> & { tone?: "quiet" | "primary" | "alarm" }) {
  const t = { quiet: "btn-quiet", primary: "btn-primary", alarm: "btn-alarm" }[tone];
  return <button {...p} className={`btn min-h-10 rounded-full px-5 font-bold whitespace-nowrap active:scale-[0.96] disabled:cursor-not-allowed disabled:opacity-45 ${t} ${className}`} />;
}
export const field = "field min-h-12 w-full text-fg";
export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return <label className="block"><span className="block font-medium text-dim">{label}</span>{children}{hint && <span className="mt-1 block text-xs text-dim">{hint}</span>}</label>;
}
export function PasswordField({ hint }: { hint: string }) {
  const [show, setShow] = useState(false);
  return <div><Field label="Password" hint={hint}><input name="password" type={show ? "text" : "password"} required minLength={12} maxLength={128} autoComplete="new-password" className={field} /></Field>
    <label className="mt-1.5 flex items-center gap-2 text-dim"><input type="checkbox" className="accent-(--color-fg)" checked={show} onChange={(e) => setShow(e.target.checked)} />Show password</label></div>;
}
const TONE: Record<string, string> = {
  CRITICAL: "text-alarm", HIGH: "text-warn", MEDIUM: "text-warn", LOW: "text-good", UNMET: "text-alarm", PARTIALLY_RESERVED: "text-warn", MANUAL_REVIEW: "text-warn", RESERVED: "text-link", HELD: "text-warn",
  CONFIRMED: "text-link", DISPATCHED: "text-link", RECEIVED: "text-good", FULFILLED: "text-good", AVAILABLE: "text-good", PENDING: "text-warn", ACTIVE: "text-good", REJECTED: "text-alarm", SUSPENDED: "text-alarm", CANCELLED: "text-dim", EXPIRED: "text-dim", IDENTICAL: "text-good", COMPATIBLE: "text-link", REVIEW: "text-warn", URGENT: "text-warn",
};
export const words = (s: string) => (s.charAt(0) + s.slice(1).toLowerCase()).replaceAll("_", " ");
export function Tag({ v }: { v: string }) { return <span className={`font-semibold whitespace-nowrap ${TONE[v] ?? "text-fg"}`}>{words(v)}</span>; }
export function Notice({ tone = "alarm", children }: { tone?: "alarm" | "warn" | "good"; children: ReactNode }) {
  const c = { alarm: "border-alarm/60 text-alarm", warn: "border-warn/60 text-warn", good: "border-good/60 text-good" }[tone];
  return <p role={tone === "alarm" ? "alert" : "status"} className={`rounded-2xl border-2 bg-ink px-5 py-3 text-base font-semibold ${c}`}>{children}</p>;
}
export function Th({ children }: { children?: ReactNode }) { return <th className="border-b border-line px-5 py-3 text-left font-medium whitespace-nowrap text-dim">{children}</th>; }
export function Td({ children, className = "" }: { children?: ReactNode; className?: string }) { return <td className={`border-b border-line/60 px-5 py-3 align-top ${className}`}>{children}</td>; }
export const when = (s: string) => new Date(s).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
export const daysLeft = (s: string) => { const d = (Date.parse(s) - Date.now()) / 864e5; return d < 0 ? "expired" : d < 1 ? `${Math.floor(d * 24)} h left` : `${Math.floor(d)} days left`; };

export function useLoad<T>(fn: () => Promise<T>, everyMs?: number) {
  const [data, set] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const f = useRef(fn);
  f.current = fn;
  const reload = useCallback(async () => {
    try { set(await f.current()); setError(null); } catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => {
    reload();
    if (!everyMs) return;
    const t = setInterval(() => { if (!document.hidden) reload(); }, everyMs);
    return () => clearInterval(t);
  }, [reload, everyMs]);
  return { data, error, reload };
}
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null), [code, setCode] = useState<string | null>(null);
  const run = async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true); setError(null); setCode(null);
    try { return await fn(); } catch (e) { setCode(e instanceof ApiError ? e.code : null); setError(e instanceof ApiError ? e.message : "The server could not be reached. Try again."); return undefined; } finally { setBusy(false); }
  };
  return { busy, error, code, run };
}

/** Headline figures. Each tile turns pearl under the pointer. */
export function Stats({ items, cols = "md:grid-cols-4" }: { items: { label: string; value: ReactNode; tone?: string; note?: ReactNode }[]; cols?: string }) {
  return <dl className={`tiles grid grid-cols-2 border-y border-line ${cols}`}>{items.map((i) => <div key={i.label} className="flip min-w-0 px-4 py-5"><dt className="font-medium text-dim">{i.label}</dt><dd className={`figure ${i.tone ?? ""}`}>{i.value}</dd>{i.note != null && <dd className="text-dim">{i.note}</dd>}</div>)}</dl>;
}
