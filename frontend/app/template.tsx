"use client";
import { type ReactNode, useEffect, useState } from "react";

let visited = false;

/** Remounts on every navigation: a pearl curtain lifts off the new page.
 *  A timer removes it, not the animation: browsers pause animations in background tabs,
 *  and decoration must never cover an emergency screen. */
export default function Template({ children }: { children: ReactNode }) {
  const [show, set] = useState(() => visited);
  useEffect(() => { visited = true; const t = setTimeout(() => set(false), 700); return () => clearTimeout(t); }, []);
  return <>{children}{show && <div className="curtain" aria-hidden />}</>;
}
