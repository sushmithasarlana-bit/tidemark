import Link from "next/link";
import AnimatedNumber from "@/components/AnimatedNumber";
import Card from "@/components/Card";
import CashBar from "@/components/CashBar";
import EquityChart from "@/components/EquityChart";
import LiveRefresh from "@/components/LiveRefresh";
import Logo from "@/components/Logo";
import ProgressRing from "@/components/ProgressRing";
import StatusPill from "@/components/StatusPill";
import ThemeToggle from "@/components/ThemeToggle";
import { EMPTY_HEADER } from "@/components/SideStatus";
import { safe } from "@/lib/db";
import { getEquitySeries, getHeader, getTradeStats, INCEPTION, type Header } from "@/lib/data";
import { pct, pctPlain, pnlClass, usd, usdSigned } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Summary" };

/** Deterministic sentence. No model is involved, so no number in it can be invented. */
function summary(h: Header, wins: number, closed: number) {
  if (h.equity == null) return "No data has reached the dashboard yet.";
  const dir = (h.toDate ?? 0) >= 0 ? "ahead of" : "behind";
  const t = `The portfolio is ${usd(Math.abs(h.toDate ?? 0), 0)} ${dir} its ${usd(INCEPTION, 0)} start (${pct(h.toDatePct)}). `;
  const trades = closed ? `${closed} trade${closed === 1 ? "" : "s"} completed, ${wins} profitable. ` : "No trades have completed yet. ";
  return t + trades + (h.halted ? "Trading is currently halted. " : h.openPositions ? `${h.openPositions} position${h.openPositions === 1 ? "" : "s"} open. ` : "Nothing is held right now. ");
}

export default async function Summary() {
  const [h, series, st] = await Promise.all([safe(getHeader, EMPTY_HEADER), safe(getEquitySeries, []), safe(getTradeStats, { closed: 0, wins: 0, best: null as any })]);
  const H = h.data;
  const points = series.data.map((p) => ({ t: p.t, equity: p.equity, spy: null }));
  return (
    <>
      <LiveRefresh everyMs={30000} />
      <main className="sheet">
        <header className="sheet-top">
          <Link href="/" className="brandmark"><Logo size={28} />Tidemark</Link>
          <span style={{ display: "flex", alignItems: "center", gap: 10 }}><StatusPill h={H} /><ThemeToggle /></span>
        </header>
        {h.error && <div className="notice">Data is temporarily unavailable.</div>}
        <section>
          <div className="eyebrow">Portfolio value</div>
          <div className="hero-figure" style={{ marginTop: 8 }}><AnimatedNumber value={H.equity} kind="usd0" /></div>
          <div className={`mono ${pnlClass(H.toDate)}`} style={{ fontSize: 22, marginTop: 10 }}>{usdSigned(H.toDate, 0)} <span className="faint" style={{ fontSize: 15 }}>{pct(H.toDatePct)} since start</span></div>
        </section>
        <p className="sentence" style={{ margin: 0 }}>{summary(H, st.data.wins, st.data.closed)}</p>
        <div className="cols-2">
          <Card title="Trades completed">
            <div className="ring-wrap">
              <ProgressRing value={H.completed} goal={H.target} />
              <div><div className="num-big">{H.completed}<span className="faint" style={{ fontSize: 20 }}> / {H.target}</span></div><div className="faint">goal</div><div className="faint small" style={{ marginTop: 6 }}>{st.data.closed ? `${pctPlain(st.data.wins / st.data.closed, 0)} profitable` : "none completed yet"}</div></div>
            </div>
          </Card>
          <Card title="Cash and invested">
            <CashBar equity={H.equity} cash={H.cash} />
            <div className="faint small" style={{ marginTop: 14 }}>{H.openPositions} position{H.openPositions === 1 ? "" : "s"} held · today <span className={pnlClass(H.dayChange)}>{usdSigned(H.dayChange, 0)}</span> ({pct(H.dayChangePct)})</div>
          </Card>
        </div>
        <Card title="Portfolio value over time" error={series.error}>
          <EquityChart points={points} mode="usd" height={260} />
        </Card>
        <p className="foot-note">Paper account: prices are real, the money is not. Refreshes every 30 seconds.</p>
      </main>
    </>
  );
}
