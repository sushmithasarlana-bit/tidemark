"use client";
import { useEffect, useMemo, useState } from "react";

const ITEMS: [string, string, string][] = [
  ["Console · Trades", "/console", "Operator"], ["Console · Positions", "/console/positions", "Operator"], ["Console · Rules and amendments", "/console/rules", "Operator"],
  ["Console · Sources", "/console/sources", "Operator"], ["Console · Costs", "/console/costs", "Operator"], ["Console · Operations", "/console/operations", "Operator"],
  ["Review pack (printable)", "/console/review", "Operator"], ["Export trades CSV", "/api/export/trades", "Download"],
  ["Principal summary", "/summary", "Principal"], ["Home", "/", ""],
];

export default function Palette() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const hits = useMemo(() => ITEMS.filter(([l]) => l.toLowerCase().includes(q.toLowerCase())), [q]);

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); setQ(""); setSel(0); }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  if (!open) return null;
  const go = (href: string) => { setOpen(false); window.location.href = href; };
  return (
    <div className="pal" onClick={() => setOpen(false)} role="dialog" aria-modal="true" aria-label="Command palette">
      <div className="pal-box" onClick={(e) => e.stopPropagation()}>
        <input autoFocus placeholder="Jump to…" aria-label="Search pages" value={q}
          onChange={(e) => { setQ(e.target.value); setSel(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, hits.length - 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
            if (e.key === "Enter" && hits[sel]) go(hits[sel][1]);
          }} />
        <div className="pal-list" role="listbox">
          {hits.map(([l, h, who], i) => <a key={h} href={h} role="option" aria-selected={i === sel}>{l}<small>{who}</small></a>)}
          {!hits.length && <div className="faint small" style={{ padding: 10 }}>No match</div>}
        </div>
      </div>
    </div>
  );
}
