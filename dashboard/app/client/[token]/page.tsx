import Link from "next/link";
import { notFound } from "next/navigation";
import AnimatedNumber from "@/components/AnimatedNumber";
import Card from "@/components/Card";
import EmptyState from "@/components/EmptyState";
import EquityChart from "@/components/EquityChart";
import LiveRefresh from "@/components/LiveRefresh";
import Logo from "@/components/Logo";
import PrintButton from "@/components/PrintButton";
import ThemeToggle from "@/components/ThemeToggle";
import { safe } from "@/lib/db";
import { getClientByToken, getCurve, getHeader, getTradedToday, getTrades, INCEPTION } from "@/lib/data";
import { pct, pnlClass, reasonLabel, usd, usdSigned, when, whenIST } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Client statement", robots: { index: false, follow: false } };

export default async function ClientStatement({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const client = await safe(() => getClientByToken(token), null);
  if (client.error) return <main className="sheet"><div className="card"><EmptyState kind="wave" title="We could not reach the data right now">Please try again shortly.</EmptyState></div></main>;
  if (!client.data) notFound();
  const C = client.data;
  const [h, curve, trades, today] = await Promise.all([safe(getHeader, null as any), safe(getCurve, { points: [], markers: [] }), safe(getTrades, []), safe(getTradedToday, { opened: 0, reasons: [], scored: 0 })]);
  const share = C.units / C.totalUnits;
  const value = h.data?.equity != null ? h.data.equity * share : null;
  const cost = INCEPTION * share;
  const pnl = value == null ? null : value - cost;
  const points = curve.data.points.map((p) => ({ ...p, equity: p.equity == null ? null : p.equity * (INCEPTION / 100) * share }));
  const closed = trades.data.filter((t) => t.status === "closed");
  const ledger = closed.slice(0, 40);
  const realisedShare = closed.reduce((s, t) => s + (t.pnl ?? 0) * share, 0);
  return (
    <>
      <LiveRefresh everyMs={60000} />
      <main className="sheet">
        <header className="sheet-top">
          <Link href="/" className="brandmark"><Logo size={28} />Tidemark</Link>
          <span className="noprint" style={{ display: "flex", gap: 10 }}><PrintButton label="Print statement" /><ThemeToggle /></span>
        </header>
        <section>
          <div className="eyebrow">Client statement · paper account</div>
          <h1 className="statement-title" style={{ marginTop: 6 }}>{C.name}</h1>
          <div className="faint" style={{ marginTop: 6 }}>{(share * 100).toFixed(1)}% of the Tidemark Fund · {C.units.toLocaleString()} of {C.totalUnits.toLocaleString()} units · as of {whenIST(h.data?.asOf ?? new Date())}</div>
        </section>
        <div className="cols-2">
          <Card title="Your share today">
            <div className="hero-figure" style={{ fontSize: "clamp(44px, 8vw, 68px)" }}><AnimatedNumber value={value} kind="usd0" /></div>
            <div className="faint small" style={{ marginTop: 10 }} title="Your units multiplied by the account equity, divided by total units">Your units ÷ total units × account equity</div>
          </Card>
          <Card title="Profit and loss">
            <div className={`mono ${pnlClass(pnl)}`} style={{ fontSize: 30, fontWeight: 500 }}>{usdSigned(pnl)}</div>
            <div className={`mono ${pnlClass(pnl)}`} style={{ marginTop: 2 }}>{value == null ? "—" : pct(value / cost - 1)} <span className="faint">since the start</span></div>
            <div className="kv" style={{ marginTop: 12 }}><span>Opening value <b>{usd(cost, 0)}</b></span><span>Realised <b className={pnlClass(realisedShare)}>{usdSigned(realisedShare)}</b></span></div>
          </Card>
        </div>
        <Card title="Your account against the run" error={curve.error}><EquityChart points={points} mode="usd" height={220} /></Card>
        <Card title="Today">
          {today.data.opened > 0 ? <p style={{ margin: 0 }}>{today.data.opened} position(s) opened today.</p> : (
            <p style={{ margin: 0 }}><b>Nothing traded today, and here is why.</b> The engine only trades when a specific news event clears its quality bar, and a day with no trades is an acceptable result. In the last 24 hours it reviewed {today.data.scored} candidate(s){today.data.reasons.length ? `; the main reasons it passed: ${today.data.reasons.map((r) => `${reasonLabel(r.reason)} (${r.n})`).join(", ")}.` : "."}</p>)}
        </Card>
        <Card title="Ledger of completed trades" source="Each trade's profit or loss, scaled to your share of the fund." error={trades.error}>
          {!ledger.length ? <EmptyState kind="ledger" title="No trades have been completed yet">Each closed trade will be listed here with your share of its result.</EmptyState> : (
            <div className="table-wrap"><table>
              <thead><tr><th>Closed</th><th>Position</th><th>Outcome</th><th className="num">Trade P&amp;L</th><th className="num">Your share</th></tr></thead>
              <tbody>{ledger.map((t) => (<tr key={t.id}><td className="faint">{when(t.closedAt)}</td><td><b className="mono">{t.symbol}</b><div className="faint small">{t.headline}</div></td><td><span className="chip">{reasonLabel(t.exitReason)}</span></td><td className={`num ${pnlClass(t.pnl)}`}>{usdSigned(t.pnl)}</td><td className={`num ${pnlClass(t.pnl)}`}>{usdSigned((t.pnl ?? 0) * share)}</td></tr>))}</tbody>
              <tfoot><tr><td colSpan={4}>Realised to date, your share</td><td className={`num ${pnlClass(realisedShare)}`}>{usdSigned(realisedShare)}</td></tr></tfoot>
            </table></div>
          )}
        </Card>
        <p className="foot-note">This is a simulated account. Past results of a short test do not predict future results.</p>
      </main>
    </>
  );
}
