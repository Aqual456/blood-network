"use client";
import { useEffect, useRef, useState } from "react";

const still = () => typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A number that travels to its new value, so a change is noticed. Always lands on the exact value. */
export function Num({ value, format = (n) => Math.round(n).toLocaleString("en-IN") }: { value: number; format?: (n: number) => string }) {
  const [shown, set] = useState(value), at = useRef(value);
  useEffect(() => {
    const from = at.current, t0 = performance.now();
    if (from === value) return;
    if (still() || document.hidden) { at.current = value; set(value); return; }
    let id = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / 600), v = k === 1 ? value : from + (value - from) * (1 - (1 - k) ** 3);
      at.current = v; set(v);
      if (k < 1) id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [value]);
  return <>{format(shown)}</>;
}
