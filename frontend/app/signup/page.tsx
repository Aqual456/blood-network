"use client";
import Link from "next/link";
import { type FormEvent, useCallback, useState } from "react";
import { Hero, Stage } from "@/components/shell";
import { Button, Field, field, Notice, PasswordField, useAction, useLoad } from "@/components/ui";
import { get, post } from "@/lib/api";

type Kind = "HOSPITAL" | "BLOOD_BANK";
type District = { id: number; name: string; state_name: string; lat: number; lon: number };
const TYPES: { kind: Kind; title: string; does: string[]; org: string; licence: string }[] = [
  { kind: "HOSPITAL", title: "Hospital", does: ["Request blood for patients", "See ranked matches nearby", "Reserve units and track delivery"], org: "Hospital name", licence: "Hospital registration number" },
  { kind: "BLOOD_BANK", title: "Blood bank", does: ["Register and track stock", "Confirm and dispatch reservations", "Manage donors and expiry"], org: "Blood bank name", licence: "Blood bank licence number" },
];

export default function SignUp() {
  const [kind, setKind] = useState<Kind | null>(null), [sent, setSent] = useState<string | null>(null);
  const [district, setDistrict] = useState(""), [pos, setPos] = useState({ lat: "", lon: "" }), [geo, setGeo] = useState<string | null>(null);
  const list = useLoad(() => get<District[]>("/auth/districts")), a = useAction(), t = TYPES.find((x) => x.kind === kind);
  const states = [...new Set(list.data?.map((d) => d.state_name))];
  const pick = (id: string) => { setDistrict(id); const d = list.data?.find((x) => x.id === +id); if (d) setPos({ lat: d.lat.toFixed(4), lon: d.lon.toFixed(4) }); setGeo(null); };
  const locate = () => {
    setGeo("Finding your position…");
    if (!navigator.geolocation) return setGeo("This browser cannot share a position. Type it in instead.");
    navigator.geolocation.getCurrentPosition((p) => { setPos({ lat: p.coords.latitude.toFixed(4), lon: p.coords.longitude.toFixed(4) }); setGeo(`Position set, accurate to about ${Math.round(p.coords.accuracy)} m.`); },
      () => setGeo("Your position was not shared. Type it in instead."), { enableHighAccuracy: true, timeout: 10000 });
  };
  const reveal = useCallback((el: HTMLElement | null) => { el?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" }); }, []);
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget), s = (k: string): string => String(f.get(k) ?? "");
    const ok = await a.run(() => post("/auth/register", { kind, organisation: s("organisation"), licence_no: s("licence_no"), contact_name: s("contact_name"), district_id: +district, lat: +pos.lat, lon: +pos.lon, email: s("email"), password: s("password") }));
    if (ok) { setSent(s("email")); scrollTo(0, 0); }
  };
  if (sent) return (
    <Stage title={"Thank\nyou"}>
      <h2 className="big !text-4xl">Registration received</h2>
      <p className="mt-4">An administrator will check your licence number and approve the account. Then sign in with <b>{sent}</b>. Until then, signing in tells you the current state of your application.</p>
      <p className="mt-3 mb-7 text-dim">Already had an account with this email? Nothing has changed; sign in as usual.</p>
      <Link href="/login" className="btn btn-primary inline-flex min-h-12 items-center rounded-full px-7 text-base font-bold">Go to sign in</Link>
    </Stage>
  );
  return (
    <main>
      <header className="absolute inset-x-0 top-0 z-10 flex justify-between p-5 text-lg font-bold tracking-tight text-white mix-blend-difference sm:p-8"><Link href="/" className="swipe">Blood Network</Link><Link href="/login" className="swipe">Sign in</Link></header>
      <Hero title="Join us" lead="Create an account for your hospital or blood bank." />
      <form onSubmit={submit}>
        <fieldset className="bg-ink px-5 pt-10 pb-8 sm:px-8"><legend className="sr-only">Who are you registering?</legend><p aria-hidden className="mb-5 text-xl font-bold tracking-tight">Who are you registering?</p>
          <div className="grid gap-4 sm:grid-cols-2">{TYPES.map((x) => (
            <label key={x.kind} className={`flex min-h-[34vh] cursor-pointer flex-col justify-between rounded-3xl border-2 p-6 transition duration-300 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-pearl ${kind === x.kind ? "pearl border-pearl" : "flip border-line bg-panel hover:-translate-y-1"}`}>
              <input type="radio" name="kind" value={x.kind} className="sr-only" checked={kind === x.kind} onChange={() => setKind(x.kind)} />
              <span className="text-[13vw] leading-[0.85] font-extrabold tracking-[-0.07em] sm:text-[6.6vw]">{x.title}</span>
              <ul className="mt-6 text-base text-dim">{x.does.map((d) => <li key={d}>{d}</li>)}</ul>
            </label>))}</div>
          <p className="mt-3 text-dim">Administrators cannot sign up here. They join through a private invitation from another administrator.</p>
        </fieldset>
        {t && <div ref={reveal} className="pearl px-5 py-12 sm:px-8 sm:py-16"><div className="mx-auto max-w-3xl space-y-14">
          <fieldset className="space-y-6"><legend className="big mb-6 !text-[clamp(2.4rem,5vw,4.5rem)]">Your organisation</legend>
            <Field label={t.org}><input name="organisation" required minLength={3} maxLength={120} autoComplete="organization" className={field} /></Field>
            <div className="grid gap-4 sm:grid-cols-2"><Field label={t.licence} hint="The administrator checks this before approving."><input name="licence_no" required minLength={4} maxLength={60} pattern="[A-Za-z0-9 .\/\-]+" title="Letters, numbers, spaces, dots, slashes and hyphens" className={field} /></Field>
              <Field label="Contact person"><input name="contact_name" required minLength={2} maxLength={80} autoComplete="name" className={field} /></Field></div>
            <Field label="District"><select required className={field} value={district} onChange={(e) => pick(e.target.value)}><option value="" disabled>{list.data ? "Choose a district" : "Loading districts…"}</option>{states.map((s) => <optgroup key={s} label={s}>{list.data!.filter((d) => d.state_name === s).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</optgroup>)}</select></Field>
            {list.error && <Notice>{list.error} Reload the page to try again.</Notice>}
            {district && <div className="arrive space-y-2"><div className="grid grid-cols-2 gap-4"><Field label="Latitude"><input required inputMode="decimal" type="number" step="any" min={6} max={38} className={field} value={pos.lat} onChange={(e) => setPos({ ...pos, lat: e.target.value })} /></Field><Field label="Longitude"><input required inputMode="decimal" type="number" step="any" min={68} max={98} className={field} value={pos.lon} onChange={(e) => setPos({ ...pos, lon: e.target.value })} /></Field></div>
              <div className="flex flex-wrap items-center gap-3"><Button type="button" onClick={locate}>Use my current position</Button><span className="text-dim" role="status">{geo ?? "Set to the district centre. Make it exact: distance decides which blood is matched first."}</span></div></div>}
          </fieldset>
          <fieldset className="space-y-6"><legend className="big mb-6 !text-[clamp(2.4rem,5vw,4.5rem)]">Your sign-in</legend>
            <Field label="Work email"><input name="email" type="email" required autoComplete="username" className={field} /></Field>
            <PasswordField hint="At least 12 characters. A few unrelated words work well." /></fieldset>
          {a.error && <Notice>{a.error}</Notice>}
          <Button tone="primary" className="min-h-16 w-full text-xl" disabled={a.busy || !list.data}>{a.busy ? "Sending…" : `Register ${t.title.toLowerCase()}`}</Button>
        </div></div>}
      </form>
    </main>
  );
}
