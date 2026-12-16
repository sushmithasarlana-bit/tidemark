import Card from "@/components/Card";
import EmptyState from "@/components/EmptyState";
import Spark from "@/components/Spark";
import { safe } from "@/lib/db";
import { getSources } from "@/lib/data";
import { pct, pctPlain, pnlClass } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Sources" };

export default async function Sources() {
  const s = await safe(getSources, []);
  return (
    <div className="stack-lg">
      <div className="page-head"><div><div className="eyebrow">Operator console</div><h1>Sources</h1><p>How much each news source is trusted, and how that trust has moved with outcomes.</p></div></div>
      <Card title="Source league" source="sources.weight and source_score_history. Weights move by w += 0.25 × (outcome − w) after each closed trade; rejected candidates update at half strength." error={s.error}>
        {!s.data.length ? <EmptyState kind="ledger" title="No sources configured">Starter sources are written when the engine first boots.</EmptyState> : (
          <div className="table-wrap"><table><thead><tr><th>Source</th><th>Tier</th><th className="num">Weight</th><th>Trend</th><th className="num">Trades</th><th className="num">Win rate</th><th className="num">Avg P&amp;L</th><th className="num">Shadow updates</th></tr></thead><tbody>
            {s.data.map((r) => (<tr key={r.id}><td>{r.name}</td><td><span className="chip">{r.tier}</span></td><td className="num">{r.weight.toFixed(3)}</td><td><Spark values={r.history.map((h) => h.w)} /></td><td className="num">{r.trades}</td><td className="num">{r.closed ? pctPlain(r.wins / r.closed, 0) : "—"}</td><td className={`num ${pnlClass(r.avgPnl)}`}>{r.avgPnl == null ? "—" : pct(r.avgPnl)}</td><td className="num">{r.shadowN}</td></tr>))}
          </tbody></table></div>
        )}
        <p className="faint small" style={{ marginBottom: 0 }}>Small samples: a weight built on a handful of trades is a hint, not a finding.</p>
      </Card>
    </div>
  );
}
