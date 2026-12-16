import Card from "@/components/Card";
import PrintButton from "@/components/PrintButton";
import { safe } from "@/lib/db";
import { getAmendments, getCost, getHeader, getLedger, getSources, getTrades } from "@/lib/data";
import { pct, pctPlain, reasonLabel, usd, usdSigned, whenIST } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Review pack" };

/** Printable review pack. Use the button, or the browser's Print and Save as PDF. */
export default async function Review() {
  const [h, t, l, s, a, c] = await Promise.all([safe(getHeader, null as any), safe(getTrades, []), safe(getLedger, []), safe(getSources, []), safe(getAmendments, []), safe(getCost, null as any)]);
  const closed = t.data.filter((x) => x.status === "closed");
  const wins = closed.filter((x) => (x.pnl ?? 0) > 0).length;
  return (
    <div className="stack-lg" style={{ maxWidth: 900 }}>
      <div className="page-head">
        <div><div className="eyebrow">Operator console</div><h1>Review pack</h1><p>Generated {whenIST(new Date())}. A $100,000 paper account: prices are real, the money is not.</p></div>
        <PrintButton />
      </div>
      {h.data && <p style={{ margin: 0, fontSize: 16 }}>Equity <b>{usd(h.data.equity)}</b> ({usdSigned(h.data.toDate)}, {pct(h.data.toDatePct)} since start) · {h.data.completed} completed round trips of {h.data.target} targeted · {closed.length ? `win rate ${pctPlain(wins / closed.length, 0)}` : "no closed trades yet"} · rules v{h.data.rulesVersion}.</p>}
      <section className="stack">
        <h2 style={{ fontFamily: "var(--font-fraunces), Georgia, serif", fontWeight: 500, fontSize: 22 }}>Every trade and why</h2>
        {!t.data.length ? <p>No trades. A quiet run is an acceptable outcome (R6); {l.data.length} candidates were considered and declined.</p> : t.data.map((x) => (
          <article key={x.id} className="card" style={{ padding: "16px 20px" }}>
            <b className="mono">{x.symbol}</b> · {x.qty} @ {usd(x.entryPrice)} · {x.status === "open" ? "open" : `${usdSigned(x.pnl)} (${pct(x.pnlPct)}), ${reasonLabel(x.exitReason)}`}<br />
            News: {x.headline} {x.url && <span className="faint small">({x.url})</span>}<br />
            Source: {x.sourceName} ({x.sourceTier}), conviction {x.conviction?.toFixed(3)} · rules v{x.decisionRulesVersion ?? x.rulesVersion}<br />
            <span className="faint">{x.rationale}</span>
          </article>
        ))}
      </section>
      <Card title="Rule amendments">{!a.data.length ? <p style={{ margin: 0 }}>None.</p> : a.data.map((x) => <p key={x.id} style={{ margin: "0 0 6px" }}>{whenIST(x.createdAt)}: {x.interpretation} {x.applied ? `(applied, v${x.version})` : "(not applied)"}</p>)}</Card>
      <Card title="Sources"><div className="table-wrap"><table><tbody>{s.data.map((x) => <tr key={x.id}><td>{x.name}</td><td>{x.tier}</td><td className="num">{x.weight.toFixed(3)}</td><td className="num">{x.closed} closed</td></tr>)}</tbody></table></div></Card>
      <Card title="Cost"><p style={{ margin: 0 }}>{c.data ? `${usd(c.data.total, 4)} total: ${c.data.label}` : "unavailable"}</p></Card>
      <p className="faint small">Limitations: IEX-only market data, paper fills assume no slippage, and a five-day sample cannot establish skill.</p>
    </div>
  );
}
