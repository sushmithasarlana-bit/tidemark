import Card from "@/components/Card";
import EmptyState from "@/components/EmptyState";
import { safe } from "@/lib/db";
import { getFunnel, getRiskEvents, getRuns } from "@/lib/data";
import { num, when, whenIST } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Operations" };

export default async function Operations() {
  const [runs, risks, funnel] = await Promise.all([safe(getRuns, []), safe(getRiskEvents, []), safe(getFunnel, { days: [], entered: 0, decisions: 0 })]);
  const cols = funnel.data.days.length ? Object.keys(funnel.data.days[0]).filter((k) => k !== "day") : [];
  return (
    <div className="stack-lg">
      <div className="page-head"><div><div className="eyebrow">Operator console</div><h1>Operations</h1><p>Scheduled jobs, guardian actions and the decision funnel. All times are IST unless labelled ET.</p></div></div>
      <Card title="Decision funnel" source="kv_state funnel:<date> counters written by each cycle, plus the decisions table." error={funnel.error}>
        {!funnel.data.days.length ? <EmptyState kind="chart" title="No cycle has run yet">Counts for each stage (harvested, scored, entered) appear after the first intraday cycle.</EmptyState> : (
          <div className="table-wrap"><table><thead><tr><th>Day</th>{cols.map((k) => <th key={k} className="num">{k.replace(/_/g, " ")}</th>)}</tr></thead><tbody>
            {funnel.data.days.map((d: any) => (<tr key={d.day}><td className="mono">{d.day}</td>{cols.map((k) => <td key={k} className="num">{num(d[k])}</td>)}</tr>))}
          </tbody></table></div>
        )}
      </Card>
      <div className="cols-2">
        <Card title="Risk events" source="risk_events: guardian actions, pacing and unauthorised mail." error={risks.error}>
          {!risks.data.length ? <EmptyState kind="ledger" title="None recorded">The guardian has not had to step in.</EmptyState> : (
            <div className="table-wrap" style={{ maxHeight: 360, overflowY: "auto" }}><table><tbody>{risks.data.slice(0, 20).map((r) => (<tr key={r.id}><td className="faint">{when(r.ts)}</td><td><span className="chip hold">{r.type}</span></td><td className="faint small">{JSON.stringify(r.detail).slice(0, 110)}</td></tr>))}</tbody></table></div>
          )}
        </Card>
        <Card title="Recent jobs" source="runs: one row per job execution." error={runs.error}>
          {!runs.data.length ? <EmptyState kind="wave" title="No jobs have run yet">Each scheduled job is logged here with its duration and result.</EmptyState> : (
            <div className="table-wrap" style={{ maxHeight: 360, overflowY: "auto" }}><table><tbody>{runs.data.slice(0, 30).map((r) => (<tr key={r.id}><td className="faint">{whenIST(r.startedAt)}</td><td className="mono">{r.job}</td><td><span className={`chip ${r.status === "ok" || r.status === "success" ? "pass" : r.status === "skipped" ? "" : "fail"}`}>{r.status}</span></td><td className="num faint">{r.durationMs == null ? "…" : `${(r.durationMs / 1000).toFixed(1)}s`}</td><td className="faint small">{r.error?.slice(0, 80)}</td></tr>))}</tbody></table></div>
          )}
        </Card>
      </div>
    </div>
  );
}
