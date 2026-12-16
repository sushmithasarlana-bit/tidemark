import StatusPill from "./StatusPill";
import { safe } from "@/lib/db";
import { getHeader, type Header } from "@/lib/data";
import { ago } from "@/lib/format";

export const EMPTY_HEADER: Header = { equity: null, cash: null, asOf: null, dayChange: null, dayChangePct: null, toDate: null, toDatePct: null, openPositions: 0, completed: 0, opened: 0, target: 20, halted: false, marketOpen: null, lastHeartbeat: null, rulesVersion: 0, dryRun: null, sessionsRemaining: null, requiredPerSession: null, behindPace: null };

/** The status block at the foot of the sidebar: running or halted, dry-run badge, last heartbeat, rules version. */
export async function SideStatus() {
  const h = await safe(getHeader, EMPTY_HEADER);
  const H = h.data;
  return (
    <div className="status-block" aria-label="Engine status">
      <StatusPill h={H} showDry />
      <div className="row"><span>Last heartbeat</span><b>{ago(H.lastHeartbeat)}</b></div>
      <div className="row"><span>Rules version</span><b>{H.rulesVersion ? `v${H.rulesVersion}` : "—"}</b></div>
      {h.error && <div className="small" style={{ color: "var(--warn-ink)" }}>Database unreachable</div>}
    </div>
  );
}

/** Compact version for phones, shown in the top strip. */
export async function TopStatus() {
  const h = await safe(getHeader, EMPTY_HEADER);
  return <StatusPill h={h.data} showDry />;
}

export function SideStatusFallback() {
  return <div className="status-block" aria-busy="true"><div className="skel" style={{ height: 22, width: "70%" }} /><div className="skel" style={{ height: 14 }} /><div className="skel" style={{ height: 14 }} /></div>;
}
