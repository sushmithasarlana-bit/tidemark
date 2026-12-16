import AnimatedNumber from "@/components/AnimatedNumber";
import Card from "@/components/Card";
import EmptyState from "@/components/EmptyState";
import EquityChart from "@/components/EquityChart";
import TradeCard from "@/components/TradeCard";
import { EMPTY_HEADER } from "@/components/SideStatus";
import { safe } from "@/lib/db";
import { getCurve, getHeader, getLedger, getTrades } from "@/lib/data";
import { pct, pnlClass, reasonLabel, usdSigned, when } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Trades" };

export default async function Trades() {
  const [h, curve, trades, ledger] = await Promise.all([safe(getHeader, EMPTY_HEADER), safe(getCurve, { points: [], markers: [] }), safe(getTrades, []), safe(getLedger, [])]);
  const H = h.data;
  const scored = ledger.data.filter((r) => r.shadowPnlPct != null);
  const missed = scored.filter((r) => (r.shadowPnlPct ?? 0) > 0.005);
  return (
    <div className="stack-lg">
      <div className="page-head">
        <div><div className="eyebrow">Operator console</div><h1>Trades</h1><p>Every position, with the news, thesis and checks behind it. Open a card to read the whole decision.</p></div>
        <a className="btn noprint" href="/api/export/trades">Export CSV</a>
      </div>
      {h.error && <div className="notice">The header could not load ({h.error}). The database may be unreachable; nothing below is guessed.</div>}
      <div className="kpis">
        <div className="kpi"><div className="k">Equity</div><div className="v"><AnimatedNumber value={H.equity} kind="usd2" /></div></div>
        <div className="kpi" title="Versus the previous day's last snapshot"><div className="k">Today</div><div className={`v ${pnlClass(H.dayChange)}`}>{usdSigned(H.dayChange)}</div><div className="s">{pct(H.dayChangePct)}</div></div>
        <div className="kpi"><div className="k">Since start</div><div className={`v ${pnlClass(H.toDate)}`}>{usdSigned(H.toDate)}</div><div className="s">{pct(H.toDatePct)}</div></div>
        <div className="kpi" title="Completed round trips against the R5 target"><div className="k">Round trips</div><div className="v">{H.completed}/{H.target}</div><div className="s">{H.openPositions} open</div></div>
      </div>
      <Card title="Equity against SPY" source="portfolio_snaps.equity ÷ the starting equity, and SPY from the same snapshots, both rebased to 100. Markers come from trades and rule_amendments." error={curve.error}>
        <EquityChart points={curve.data.points} markers={curve.data.markers} />
      </Card>
      <section className="stack" aria-labelledby="timeline-h">
        <div className="card-head" style={{ marginBottom: 0 }}><h2 id="timeline-h" style={{ fontSize: 20, fontFamily: "var(--font-fraunces), Georgia, serif", fontWeight: 500 }}>Decision timelines</h2><span className="faint small">trades joined to candidates, news, sources and decisions</span></div>
        {trades.error ? <Card title="Trades" error={trades.error}><span /></Card>
          : !trades.data.length ? <div className="card"><EmptyState kind="boat" title="No trades yet">A quiet session is a valid outcome (R6). The ledger below shows what was considered and why it was passed over.</EmptyState></div>
          : trades.data.map((t, i) => <TradeCard key={t.id} t={t} defaultOpen={i === 0 && t.status === "open"} />)}
      </section>
      <Card id="ledger" title="Considered, not traded" source="Candidates that were rejected or expired. Shadow P&L is the hypothetical return at the candidate's horizon, scored from market data. It is never traded." error={ledger.error}>
        {!ledger.data.length ? <EmptyState kind="ledger" title="Nothing has been passed over yet">Rejected and expired candidates will be listed here with the rule that stopped them.</EmptyState> : <>
          <p className="faint" style={{ marginTop: 0 }}>{ledger.data.length} considered and declined · {scored.length} scored in hindsight · {missed.length} would have gained more than 0.5%. That is the cost of discipline, shown rather than hidden.</p>
          <div className="table-wrap"><table><thead><tr><th>When</th><th>Symbol</th><th>Headline</th><th>Why not</th><th className="num">Conviction</th><th className="num">Shadow</th></tr></thead><tbody>
            {ledger.data.slice(0, 60).map((r) => (<tr key={r.id}><td className="faint">{when(r.createdAt)}</td><td className="mono">{r.symbol ?? "—"}</td><td>{r.url ? <a href={r.url} target="_blank" rel="noreferrer">{r.headline}</a> : r.headline}</td><td><span className="chip">{reasonLabel(r.reason)}</span></td><td className="num">{r.conviction.toFixed(2)}</td><td className={`num ${pnlClass(r.shadowPnlPct)}`}>{r.shadowPnlPct == null ? "pending" : pct(r.shadowPnlPct)}</td></tr>))}
          </tbody></table></div>
        </>}
      </Card>
    </div>
  );
}
