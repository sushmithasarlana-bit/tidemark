import Card from "@/components/Card";
import CostChart from "@/components/CostChart";
import { safe } from "@/lib/db";
import { getCost } from "@/lib/data";
import { pnlClass, usd, usdSigned } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata = { title: "Costs" };

export default async function Costs() {
  const cost = await safe(getCost, { byDay: [], kinds: [], total: 0, perDecision: null, pnl: 0, label: "", cumulative: [] });
  const C = cost.data;
  return (
    <div className="stack-lg">
      <div className="page-head"><div><div className="eyebrow">Operator console</div><h1>Costs</h1><p>What it costs to run the engine, set against what it has earned.</p></div></div>
      <div className="kpis">
        <div className="kpi"><div className="k">Total cost</div><div className="v">{usd(C.total, 4)}</div></div>
        <div className="kpi"><div className="k">Per decision</div><div className="v">{C.perDecision == null ? "—" : usd(C.perDecision, 4)}</div></div>
        <div className="kpi"><div className="k">Realised P&amp;L</div><div className={`v ${pnlClass(C.pnl)}`}>{usdSigned(C.pnl)}</div><div className="s">{C.label}</div></div>
      </div>
      <Card title="Cost by day" source="cost_events: every model call (tokens × configured price) plus prorated infrastructure. Prices are estimates set in the engine config." error={cost.error}>
        <CostChart data={C.byDay} kinds={C.kinds} />
      </Card>
    </div>
  );
}
