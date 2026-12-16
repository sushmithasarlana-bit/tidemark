import type { TradeRow } from "@/lib/data";
import { pct, pnlClass, reasonLabel, usd, usdSigned, whenET, whenIST } from "@/lib/format";
import { IconCheck, IconChevron, IconCross } from "./Icons";

/** One trade as an expandable timeline: news, thesis, risk checks, entry, exit. Everything shown was stored at decision time. */
export default function TradeCard({ t, defaultOpen = false }: { t: TradeRow; defaultOpen?: boolean }) {
  const isOpen = t.status === "open";
  const passed = t.checks?.filter((c) => c.passed).length ?? 0;
  return (
    <details className="trade" open={defaultOpen}>
      <summary>
        <span className="sym">{t.symbol}</span>
        <span className="headline">{t.headline ?? t.rationale.slice(0, 110)}</span>
        <span className={`pnl ${pnlClass(t.pnl)}`}>
          {t.pnl == null ? <span className="chip hold">Open</span> : <>{usdSigned(t.pnl)}<small>{pct(t.pnlPct)}</small></>}
        </span>
        <span className="meta">
          <span className="chip src" title={t.sourceTier ? `Source tier: ${t.sourceTier}` : undefined}>{t.sourceName ?? "Unknown source"}</span>
          {!isOpen && <span className="chip">{reasonLabel(t.exitReason)}</span>}
          {t.checks?.length ? <span className={`chip ${passed === t.checks.length ? "pass" : "fail"}`}>{passed}/{t.checks.length} checks passed</span> : null}
          <IconChevron className="chev" />
        </span>
      </summary>
      <ol className="steps">
        <li className="done">
          <h3>News</h3>
          <p>{t.url ? <a href={t.url} target="_blank" rel="noreferrer">{t.headline}</a> : t.headline ?? "—"}</p>
          <div className="kv"><span>Published <b>{t.publishedAt ? whenET(t.publishedAt) : "—"}</b></span><span>Source weight at decision <b>{t.sourceWeight?.toFixed(2) ?? "—"}</b></span><span>Corroboration <b>{t.corroboration ?? "—"}</b></span></div>
        </li>
        <li className="done">
          <h3>Thesis</h3>
          <p>{t.thesis ?? "—"}</p>
          <div className="kv"><span>Materiality <b>{t.materiality?.toFixed(2) ?? "—"}</b></span><span>Novelty <b>{t.novelty?.toFixed(2) ?? "—"}</b></span><span>Conviction <b>{t.conviction?.toFixed(3) ?? "—"}</b></span></div>
        </li>
        <li className="done">
          <h3>Risk checks <span className="faint" style={{ fontWeight: 400 }}>· ruleset v{t.decisionRulesVersion ?? t.rulesVersion ?? "?"}</span></h3>
          {t.checks?.length ? (
            <div className="chips">
              {t.checks.map((c) => (
                <span key={c.name} className={`chip ${c.passed ? "pass" : "fail"}`} title={c.detail}>
                  {c.passed ? <IconCheck /> : <IconCross />}{c.name}
                </span>
              ))}
            </div>
          ) : <p className="faint">No checks were stored for this trade.</p>}
        </li>
        <li className="done">
          <h3>Entry</h3>
          <p><span className="mono">{t.qty} @ {usd(t.entryPrice)}</span> · opened {whenIST(t.openedAt)}{t.minutesToAct != null && <span className="faint"> ({t.minutesToAct} min after publication)</span>}</p>
          <div className="kv"><span>Stop <b>{usd(t.stop)}</b></span><span>Target <b>{usd(t.target)}</b></span><span>Must close by <b>{whenET(t.deadlineAt)}</b></span></div>
          {t.deadlineNote && <p className="faint small" style={{ marginTop: 4 }}>{t.deadlineNote}</p>}
        </li>
        <li className={t.closedAt ? "done" : ""}>
          <h3>Exit</h3>
          {t.closedAt ? (
            <>
              <p>Closed {whenIST(t.closedAt)} at <span className="mono">{usd(t.exitPrice)}</span> · {reasonLabel(t.exitReason)}</p>
              <div className="kv"><span>P&amp;L <b className={pnlClass(t.pnl)}>{usdSigned(t.pnl)} ({pct(t.pnlPct)})</b></span><span>Thesis <b style={{ fontFamily: "inherit" }}>{t.thesisPlayedOut == null ? "not yet scored" : t.thesisPlayedOut ? "played out (beat SPY by more than 0.5%)" : "did not play out"}</b></span></div>
            </>
          ) : <p className="faint">Still open. It must be closed by {whenET(t.deadlineAt)}.</p>}
        </li>
      </ol>
      <div style={{ padding: "0 22px 20px 52px" }} className="faint small"><b style={{ fontWeight: 600 }}>Written rationale:</b> {t.rationale}</div>
    </details>
  );
}
