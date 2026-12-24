"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { Rise } from "@/components/play";
import { get, logout, session, type User } from "@/lib/api";

const NAV: Record<User["role"], [string, string][]> = {
  ADMIN: [["/command", "Command centre"], ["/proving-ground", "Proving ground"], ["/messages", "Messages"], ["/forecast", "Forecast"], ["/shortages", "Shortages"], ["/accounts", "Accounts"], ["/audit", "Audit log"]],
  HOSPITAL: [["/hospital", "Requests"]],
  BLOOD_BANK: [["/bank", "Blood bank"]],
};
export const home = (u: User) => NAV[u.role][0]![0];
const Ctx = createContext<User | null>(null);
export const useUser = () => useContext(Ctx)!;
let known: User | null = null; // so moving between pages does not blink; the session is still checked every time

export function Mark() {
  return <svg viewBox="0 0 24 24" className="size-6" aria-hidden><path d="M12 2.5C8 8 5.5 11.4 5.5 15a6.5 6.5 0 0 0 13 0c0-3.6-2.5-7-6.5-12.5Z" fill="#ff5a5f" /><path d="M8.6 15.2h2l1.2-2.6 1.6 4.4 1-1.8h1.4" fill="none" stroke="#050505" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

/** Fits the longest line to the width, without ever pushing the work off the first screen. */
const wide = (t: string) => [...t].reduce((w, c) => w + (/[mwMW]/.test(c) ? 0.84 : /[iltfrj ]/.test(c) ? 0.33 : /[A-Z]/.test(c) ? 0.68 : 0.565), 0);
const fit = (t: string, tall: number) => ({ fontSize: `min(${Math.min(15.4, (86 / wide(t))).toFixed(2)}vw, ${tall}vh)` });

/** The opening of every page: a window onto the cells, with the page's name melting in it. */
export function Hero({ title, lead, children }: { title: string; lead?: ReactNode; children?: ReactNode }) {
  return (
    <section data-window className="relative flex min-h-[max(46vh,330px)] flex-col justify-between gap-6 overflow-hidden px-5 pt-20 pb-6 sm:px-8 sm:pb-8">
      <div data-calm="text" className="pointer-events-none max-w-72 self-end text-right text-base leading-snug font-medium text-white mix-blend-difference sm:max-w-lg sm:text-lg">{lead}</div>
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
        <h1 data-calm style={fit(title, 24)} className="pointer-events-none leading-[0.8] font-extrabold tracking-[-0.075em] whitespace-nowrap text-white mix-blend-difference"><Rise text={title} /></h1>
        {children && <div className="relative z-10 flex flex-wrap items-center gap-3">{children}</div>}
      </div>
    </section>
  );
}

/** Sign-in and other single-form pages: the whole screen is the window. */
export function Stage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main data-window className="relative flex min-h-dvh flex-col gap-10 p-5 sm:p-8 lg:flex-row lg:items-end lg:justify-between">
      <div className="absolute inset-x-5 top-5 flex justify-between text-lg font-bold tracking-tight text-white mix-blend-difference sm:inset-x-8 sm:top-8"><Link href="/" className="swipe">Blood Network</Link></div>
      <h1 data-calm className="pointer-events-none pt-24 text-[17vw] leading-[0.8] font-extrabold tracking-[-0.075em] text-white mix-blend-difference lg:pt-0 lg:text-[min(13vw,34vh)]">{title.split("\n").map((l) => <Rise key={l} text={l} />)}</h1>
      <div className="pearl card relative z-10 w-full max-w-lg self-center p-7 sm:p-10 lg:self-end">{children}</div>
    </main>
  );
}

function Menu({ user, waiting, path, out, box: ref }: { box: React.RefObject<HTMLDialogElement | null>; user: User; waiting: number; path: string; out: () => void }) {
  const [away, setAway] = useState(false);
  // Appears on the way up and at the end, leaves on the way down, so it never sits on what you are reading.
  useEffect(() => { let y = scrollY; const f = () => { const d = scrollY - y; if (Math.abs(d) < 6) return; y = scrollY; setAway(y > 260 && (d < 0 || y + innerHeight > document.body.scrollHeight - 200)); }; addEventListener("scroll", f, { passive: true }); return () => removeEventListener("scroll", f); }, []);
  const open = () => ref.current?.showModal(), shut = () => ref.current?.close();
  return (
    <>
      <button onClick={open} tabIndex={away ? 0 : -1} aria-hidden={!away} className={`fixed right-5 bottom-5 z-30 grid size-20 place-items-center rounded-full border border-ink bg-pearl font-bold text-ink shadow-2xl transition duration-300 hover:scale-110 hover:bg-alarm sm:right-8 sm:bottom-8 ${away ? "" : "pointer-events-none scale-0"}`}>Menu{waiting > 0 && <span className="absolute top-0 right-0 grid size-6 place-items-center rounded-full bg-warn text-xs" aria-label={`${waiting} waiting for approval`}>{waiting}</span>}</button>
      <dialog ref={ref} aria-label="Menu" className="menu pearl" onClick={(e) => { if (e.target === e.currentTarget) shut(); }}>
        <div className="flex min-h-full flex-col justify-between gap-8 p-5 sm:p-8">
          <div className="flex justify-between text-lg font-bold"><span>{user.org_name}</span><button className="swipe" onClick={shut}>Close</button></div>
          <nav aria-label="All pages"><ul>{[...NAV[user.role], ["/", "Front page"] as [string, string]].map(([href, label], i) => <li key={href} className="menu-line" style={{ animationDelay: `${60 + i * 35}ms` }}><Link href={href} onClick={shut} aria-current={path === href ? "page" : undefined} className="menu-link">{label}{href === "/accounts" && waiting > 0 && <span className="ml-3 align-super text-[0.3em] tracking-normal">{waiting} waiting</span>}</Link></li>)}</ul></nav>
          <button className="swipe self-start text-lg font-bold" onClick={out}>Sign out</button>
        </div>
      </dialog>
    </>
  );
}

/** Convenience only. Real authorisation happens in the API and again in PostgreSQL. */
export function Shell({ role, children }: { role: User["role"]; children: ReactNode }) {
  const [user, setUser] = useState<User | null>(() => (known?.role === role ? known : null));
  const router = useRouter(), path = usePathname();
  useEffect(() => {
    session().then((u) => { known = u; if (!u) router.replace("/login"); else if (u.role !== role) router.replace(home(u)); else setUser(u); });
  }, [role, router]);
  const [waiting, setWaiting] = useState(0), box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (user?.role !== "ADMIN") return;
    const load = () => get<{ counts: Record<string, number> }>("/auth/users?status=PENDING&limit=1").then((r) => setWaiting(r.counts.PENDING ?? 0)).catch(() => {});
    load();
    const t = setInterval(load, 15000);
    addEventListener("accounts-changed", load);
    return () => { clearInterval(t); removeEventListener("accounts-changed", load); };
  }, [user]);
  if (!user) return <main data-window className="grid min-h-dvh place-items-center"><p className="text-lg font-semibold text-white mix-blend-difference" role="status">Checking your session…</p></main>;
  const out = async () => { known = null; await logout(); router.replace("/login"); }, nav = NAV[user.role], next = nav[(nav.findIndex(([h]) => h === path) + 1) % nav.length]!;
  return (
    <Ctx.Provider value={user}>
      <header className="absolute inset-x-0 top-0 z-20 flex items-center gap-x-6 px-5 py-5 text-base text-white mix-blend-difference sm:px-8 sm:py-6">
        <Link href="/" className="swipe text-lg font-bold tracking-tight whitespace-nowrap">Blood Network</Link>
        <nav className="hidden gap-x-5 min-[1120px]:flex">{nav.length > 1 && nav.map(([href, label]) => <Link key={href} href={href} aria-current={path === href ? "page" : undefined} className="swipe font-semibold whitespace-nowrap">{label}{href === "/accounts" && waiting > 0 && <span className="pop ml-1 inline-block" aria-label={`${waiting} waiting for approval`}>({waiting})</span>}</Link>)}</nav>
        <span className="ml-auto truncate max-2xl:hidden">{user.org_name}</span>
        <button className="swipe hidden font-semibold whitespace-nowrap max-2xl:ml-auto min-[1120px]:block" onClick={out}>Sign out</button>
        <button className="swipe ml-auto font-semibold min-[1120px]:hidden" onClick={() => box.current?.showModal()}>Menu{waiting > 0 && ` (${waiting})`}</button>
      </header>
      <Menu box={box} user={user} waiting={waiting} path={path} out={out} />
      {children}
      <footer className="pearl px-5 py-10 sm:px-8 sm:py-14">
        {nav.length > 1 && <Link href={next[0]} className="group block"><span className="text-lg font-semibold">Next</span><span style={fit(next[1], 40)} className="block leading-[0.95] font-extrabold tracking-[-0.075em] whitespace-nowrap transition-transform duration-500 group-hover:translate-x-[0.08em] group-hover:-skew-x-6">{next[1]}</span></Link>}
        <p className="mt-8 max-w-xl text-dim">Synthetic data. A match means a unit is eligible to offer. Crossmatching and clinical verification are always required before transfusion.</p>
      </footer>
    </Ctx.Provider>
  );
}
/** Working area under a hero. */
export function Body({ children }: { children: ReactNode }) { return <main className="space-y-8 bg-ink px-5 py-8 sm:px-8 sm:py-10">{children}</main>; }
