import { getTrades } from "@/lib/data";
export const dynamic = "force-dynamic";
const esc = (v: unknown) => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
export async function GET() {
  const t = await getTrades();
  const cols = ["id","symbol","status","qty","entry_price","exit_price","pnl","pnl_pct","opened_at_utc","closed_at_utc","deadline_at_utc","exit_reason","source","headline","url","conviction","thesis","rationale"];
  const rows = t.map((x) => [x.id,x.symbol,x.status,x.qty,x.entryPrice,x.exitPrice,x.pnl,x.pnlPct,x.openedAt,x.closedAt,x.deadlineAt,x.exitReason,x.sourceName,x.headline,x.url,x.conviction,x.thesis,x.rationale].map(esc).join(","));
  return new Response([cols.join(","), ...rows].join("\n"), { headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="tidemark_trades.csv"' } });
}
