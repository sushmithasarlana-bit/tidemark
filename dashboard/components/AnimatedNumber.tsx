"use client";
import { useEffect, useRef, useState } from "react";
const FMT = { usd0: (n: number) => "$" + Math.round(n).toLocaleString("en-US"), usd2: (n: number) => "$" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) };
export default function AnimatedNumber({ value, kind = "usd2", className }: { value: number | null; kind?: "usd0" | "usd2"; className?: string }) {
  const format = FMT[kind];
  const [shown, setShown] = useState<number | null>(value); const from = useRef<number | null>(value);
  useEffect(() => {
    if (value == null) { setShown(null); return; }
    const start = from.current ?? value; const t0 = performance.now(); let raf = 0;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const step = (t: number) => {
      const p = reduce ? 1 : Math.min(1, (t - t0) / 600); const v = start + (value - start) * (1 - Math.pow(1 - p, 3));
      setShown(v); if (p < 1) raf = requestAnimationFrame(step); else from.current = value;
    };
    raf = requestAnimationFrame(step); return () => cancelAnimationFrame(raf);
  }, [value]);
  return <span className={className}>{shown == null ? "—" : format(shown)}</span>;
}
