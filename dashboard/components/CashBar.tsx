import { pctPlain, usd } from "@/lib/format";

/** Horizontal cash vs invested bar. Invested = equity minus cash, so the two always add up to the account value. */
export default function CashBar({ equity, cash }: { equity: number | null; cash: number | null }) {
  if (equity == null || cash == null || equity <= 0) return <div className="faint small">Cash and holdings appear after the first portfolio snapshot.</div>;
  const invested = Math.max(0, equity - cash), investedFrac = invested / equity;
  return (
    <div>
      <div className="split-bar" role="img" aria-label={`${pctPlain(investedFrac, 0)} invested, ${pctPlain(1 - investedFrac, 0)} cash`}>
        <div style={{ width: `${investedFrac * 100}%` }} /><div style={{ width: `${(1 - investedFrac) * 100}%` }} />
      </div>
      <div className="legend">
        <span><i className="dot" style={{ background: "var(--teal)" }} />Invested <b>{usd(invested, 0)}</b> · {pctPlain(investedFrac, 0)}</span>
        <span><i className="dot" style={{ background: "color-mix(in srgb, var(--teal) 28%, var(--card))" }} />Cash <b>{usd(cash, 0)}</b> · {pctPlain(1 - investedFrac, 0)}</span>
      </div>
    </div>
  );
}
