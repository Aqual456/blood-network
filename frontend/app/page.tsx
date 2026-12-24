import Link from "next/link";
import { Journey, Magnetic, RaceGame, Ribbon, Rise } from "@/components/play";
import { Mark } from "@/components/shell";

const FACTS = [["0", "double bookings in 1,000 hospitals racing for 200 bags"], ["23", "edge cases that attack the live system on demand"], ["0", "emergency alerts lost when a service goes down"]] as const;
export default function Home() {
  return (
    <main className="overflow-x-clip">
      <section data-window className="relative h-dvh min-h-[620px] overflow-hidden">
        <header className="absolute inset-x-0 top-0 z-10 flex items-center justify-between gap-4 p-5 text-white mix-blend-difference sm:p-8"><span className="flex items-center gap-2 text-lg font-bold tracking-tight whitespace-nowrap">Blood Network</span><nav className="flex gap-5 text-base font-semibold whitespace-nowrap"><Link href="/login" className="swipe">Sign in</Link><Link href="/signup" className="swipe">Sign up</Link></nav></header>
        <h1 data-calm className="pointer-events-none absolute bottom-5 left-4 z-10 text-[19.5vw] leading-[0.79] font-extrabold tracking-[-0.075em] text-white mix-blend-difference sm:bottom-8 sm:left-7 lg:text-[15.4vw]"><Rise text="One bag." /><Rise text="One life." /></h1>
        <p data-calm="text" className="pointer-events-none absolute top-24 right-5 z-10 max-w-64 text-right text-lg leading-snug font-medium text-white mix-blend-difference sm:right-8 sm:max-w-80 sm:text-2xl">When every hospital reaches for the same blood, exactly one gets it.</p>
      </section>
      <Ribbon className="border-y border-line bg-ink py-5 text-6xl font-extrabold tracking-[-0.05em] sm:text-8xl" items={["Ask", "Match", "Hold", "Move", "Every second counts"]} />
      <Journey />
      <section className="bg-ink"><div className="mx-auto max-w-[1500px] px-5 py-28 sm:px-8"><h2 className="mb-12 max-w-5xl text-[13vw] leading-[0.86] font-extrabold tracking-[-0.065em] lg:text-[8.5vw]">Try to break it.</h2><RaceGame /></div></section>
      <section className="border-t border-line bg-ink"><ul>{FACTS.map(([n, t], i) => <li key={i} className="fact group border-b border-line"><div className="mx-auto flex max-w-[1500px] items-center gap-6 px-5 py-8 sm:gap-14 sm:px-8"><b className="w-[1.35em] text-[22vw] leading-[0.8] font-extrabold tracking-[-0.07em] tabular-nums lg:text-[13vw]">{n}</b><p className="max-w-md text-xl font-semibold tracking-tight sm:text-3xl">{t}</p></div></li>)}</ul><p className="mx-auto max-w-[1500px] px-5 py-5 text-dim sm:px-8">Measured in tests of this project. See the performance report for conditions.</p></section>
      <section className="relative overflow-hidden bg-pearl text-ink"><div className="mx-auto flex min-h-[92dvh] max-w-[1500px] flex-col justify-between gap-16 px-5 py-14 sm:px-8"><h2 className="text-[21vw] leading-[0.8] font-extrabold tracking-[-0.075em] lg:text-[17vw]">Join the network</h2>
        <div className="flex flex-wrap items-end justify-between gap-8"><div className="flex flex-wrap gap-4"><Magnetic href="/signup" className="grid size-44 place-items-center rounded-full bg-ink text-center text-xl leading-tight font-bold text-pearl">Create an account</Magnetic><Magnetic href="/login" className="grid size-44 place-items-center rounded-full border-2 border-ink text-xl font-bold">Sign in</Magnetic></div>
          <p className="max-w-md text-[#4b4842]"><span className="mb-3 flex items-center gap-2 font-bold text-ink"><Mark />Blood Network</span>Engineering demonstration with synthetic data. A match means a unit is eligible to offer. Crossmatching and clinical verification are always required before transfusion.</p></div></div></section>
    </main>
  );
}
