import Card from "@/components/Card";
import EmptyState from "@/components/EmptyState";
import { safe } from "@/lib/db";
import { getAmendments, getRules } from "@/lib/data";
import { when } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Rules" };

const show = (v: unknown) => (typeof v === "object" && v !== null ? JSON.stringify(v) : String(v));

export default async function Rules() {
  const [rules, amend] = await Promise.all([safe(getRules, { values: {}, version: 0 }), safe(getAmendments, [])]);
  const entries = Object.entries(rules.data.values).sort(([a], [b]) => a.localeCompare(b));
  return (
    <div className="stack-lg">
      <div className="page-head"><div><div className="eyebrow">Operator console</div><h1>Rules</h1><p>The ruleset in force{rules.data.version ? ` (version ${rules.data.version})` : ""} and every change the operator has emailed in. The rules table is append-only.</p></div></div>
      <Card title="Rules in force" source="The latest effective row for each key in the rules table." error={rules.error}>
        {!entries.length ? <EmptyState kind="ledger" title="No rules loaded">The seed ruleset is written when the engine first boots.</EmptyState> : (
          <div className="table-wrap"><table><thead><tr><th>Rule</th><th className="num">Value</th></tr></thead><tbody>
            {entries.map(([k, v]) => (<tr key={k}><td className="mono">{k}</td><td className="num">{show(v)}</td></tr>))}
          </tbody></table></div>
        )}
      </Card>
      <Card title={`Amendments · v${rules.data.version} in force`} source="rule_amendments, with the email excerpt that triggered each." error={amend.error}>
        {!amend.data.length ? <EmptyState kind="ledger" title="No amendments">The seed rules R1 to R8 are in force, unchanged.</EmptyState> : (
          <ol className="steps" style={{ borderTop: 0, padding: 0 }}>
            {amend.data.map((a) => (
              <li key={a.id} className={a.applied ? "done" : ""}>
                <h3>{when(a.createdAt)} IST · {a.applied ? <span className="chip pass">applied → v{a.version}</span> : <span className="chip hold">not applied</span>} {a.fromAddr && <span className="faint" style={{ fontWeight: 400 }}>from {a.fromAddr}</span>}</h3>
                <p>{a.interpretation ?? "—"}</p>
                {Object.entries(a.diff).map(([k, d]) => <div key={k} className="kv"><span>{k} <b>{JSON.stringify(d.from)} → {JSON.stringify(d.to)}</b></span></div>)}
                {a.effectiveFrom && <div className="faint small">Effective from {when(a.effectiveFrom)} IST</div>}
                {a.excerpt && <div className="faint small">Email excerpt: “{a.excerpt.slice(0, 220)}”</div>}
                {a.tradeIds.length > 0 && <div className="faint small">Trades under v{a.version}: {a.tradeIds.map((i) => `#${i}`).join(", ")}</div>}
              </li>
            ))}
          </ol>
        )}
      </Card>
    </div>
  );
}
