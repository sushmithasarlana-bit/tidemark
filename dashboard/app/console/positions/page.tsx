import Card from "@/components/Card";
import EmptyState from "@/components/EmptyState";
import { EMPTY_HEADER } from "@/components/SideStatus";
import { safe } from "@/lib/db";
import { getHeader, getRules, getTrades } from "@/lib/data";
import { pctPlain, usd, whenET, whenIST } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Positions" };

export default async function Positions() {
  const [h, trades, rules] = await Promise.all([safe(getHeader, EMPTY_HEADER), safe(getTrades, []), safe(getRules, { values: {}, version: 0 })]);
  const H = h.data, V = rules.data.values;
  const open = trades.data.filter((t) => t.status === "open").sort((a, b) => +new Date(a.deadlineAt) - +new Date(b.deadlineAt));
  const maxPos = Number(V.max_position_pct ?? 0.1), floor = Number(V.cash_floor_pct ?? 0.05), maxOpen = Number(V.max_position_count ?? 0);
  const eq = H.equity;
  const biggest = eq ? open.reduce((m, t) => Math.max(m, (t.marketValue ?? 0) / eq), 0) : 0;
  const cashPct = eq && H.cash != null ? H.cash / eq : null;
  const bars: { name: string; value: string; limit: string; frac: number; kind: "" | "warn" | "bad" }[] = [];
  if (eq) {
    bars.push({ name: "Largest position (R3)", value: pctPlain(biggest), limit: `limit ${pctPlain(maxPos, 0)}`, frac: biggest / maxPos, kind: biggest > maxPos ? "bad" : biggest > maxPos * 0.85 ? "warn" : "" });
    if (cashPct != null) bars.push({ name: "Cash against the floor (R4)", value: pctPlain(cashPct), limit: `floor ${pctPlain(floor, 0)}`, frac: Math.min(1, floor / Math.max(cashPct, 1e-9)), kind: cashPct < floor ? "bad" : cashPct < floor * 1.5 ? "warn" : "" });
  }
  if (maxOpen) bars.push({ name: "Open positions", value: `${open.length}`, limit: `max ${maxOpen}`, frac: open.length / maxOpen, kind: open.length >= maxOpen ? "warn" : "" });
  const next = open[0];
  return (
    <div className="stack-lg">
      <div className="page-head"><div><div className="eyebrow">Operator console</div><h1>Positions</h1><p>What is held right now, and how close each limit is.</p></div></div>
      <Card title="Open positions" source="Open trades, valued from the latest portfolio snapshot (entry value when a snapshot lacks the symbol)." error={trades.error}>
        {!open.length ? <EmptyState kind="boat" title="Nothing is held right now">Positions appear here when an entry order fills, with the time each one must be closed by.</EmptyState> : (
          <div className="table-wrap"><table><thead><tr><th>Symbol</th><th className="num">Qty</th><th className="num">Entry</th><th className="num">Value</th><th className="num">Weight</th><th className="num">Stop</th><th className="num">Target</th><th>Must close by</th></tr></thead><tbody>
            {open.map((t) => (<tr key={t.id}><td className="mono"><b>{t.symbol}</b></td><td className="num">{t.qty}</td><td className="num">{usd(t.entryPrice)}</td><td className="num">{usd(t.marketValue)}</td><td className="num">{eq && t.marketValue != null ? pctPlain(t.marketValue / eq) : "—"}</td><td className="num">{usd(t.stop)}</td><td className="num">{usd(t.target)}</td><td>{whenET(t.deadlineAt)} <span className="faint small">({whenIST(t.deadlineAt)})</span></td></tr>))}
          </tbody></table></div>
        )}
      </Card>
      <div className="cols-2">
        <Card title="Constraint monitor" source="Latest portfolio snapshot and the rules in force, computed when this page loaded.">
          {!eq ? <EmptyState kind="chart" title="No portfolio snapshot yet">The monitor fills in after the engine records its first snapshot.</EmptyState> : (
            <div className="stack">
              {bars.map((r) => (<div key={r.name}><div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}><span>{r.name}</span><span className="mono">{r.value} <span className="faint">{r.limit}</span></span></div><div className={`meter ${r.kind}`} style={{ marginTop: 6 }}><div style={{ width: `${Math.min(100, r.frac * 100)}%` }} /></div></div>))}
              <div className="faint">Next forced exit (R2): {next ? <b className="mono" style={{ color: "var(--ink)", fontWeight: 500 }}>{next.symbol} · {whenET(next.deadlineAt)}</b> : "no open positions"}</div>
            </div>
          )}
        </Card>
        <Card title="Pace to the trade target" source="Engine heartbeat: sessions remaining from the Alpaca calendar; required per session is (target − opened) ÷ sessions.">
          <div className="mono" style={{ fontSize: 26 }}>{H.opened} / {H.target} <span className="faint small">opened</span></div>
          <div className="meter" style={{ margin: "10px 0 12px" }}><div style={{ width: `${Math.min(100, (H.opened / Math.max(H.target, 1)) * 100)}%` }} /></div>
          {H.sessionsRemaining == null ? <div className="faint">Pacing appears after the first heartbeat.</div> : <div>{H.sessionsRemaining} session(s) left · needs <b className="mono" style={{ fontWeight: 500 }}>{H.requiredPerSession?.toFixed(1)}</b> per session {H.behindPace ? <span className="chip hold">behind pace: search widened, conviction bar unchanged</span> : <span className="chip pass">on pace</span>}</div>}
          <p className="faint small" style={{ marginBottom: 0 }}>R6: a trade without a good reason is worse than no trade. Missing the target is acceptable; lowering the bar is not.</p>
        </Card>
      </div>
    </div>
  );
}
