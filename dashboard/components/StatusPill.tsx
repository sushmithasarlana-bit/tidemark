import type { Header } from "@/lib/data";

export function statusOf(h: Header, now = Date.now()) {
  const age = h.lastHeartbeat ? (now - new Date(h.lastHeartbeat).getTime()) / 60000 : Infinity;
  if (age > 10) return { cls: "crit", label: h.lastHeartbeat ? `No heartbeat ${Math.round(age)}m` : "No heartbeat yet" };
  if (h.halted) return { cls: "halt", label: "Halted" };
  if (h.marketOpen === false) return { cls: "closed", label: "Market closed" };
  return { cls: "run", label: "Running" };
}

export default function StatusPill({ h, showDry = false }: { h: Header; showDry?: boolean }) {
  const s = statusOf(h);
  return (
    <span style={{ display: "inline-flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
      <span className={`pill ${s.cls}`} title="Derived from the engine heartbeat (every 5 minutes) and the trading_halted rule"><i />{s.label}</span>
      {showDry && h.dryRun && <span className="badge" title="DRY_RUN is on: decisions are made and logged, no orders are sent">Dry run</span>}
    </span>
  );
}
