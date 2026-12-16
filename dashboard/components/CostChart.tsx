"use client";
import { Bar, BarChart, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import ChartTooltip from "./ChartTooltip";
import EmptyState from "./EmptyState";

const COLORS = ["var(--teal)", "var(--warn)", "var(--up)", "var(--down)", "var(--muted)", "color-mix(in srgb, var(--teal) 40%, var(--card))"];
export default function CostChart({ data, kinds }: { data: Record<string, any>[]; kinds: string[] }) {
  if (!data.length) return <EmptyState kind="ledger" title="No cost recorded yet">Every model call and the prorated hosting line will appear here, day by day.</EmptyState>;
  return (
    <div style={{ width: "100%", height: 240 }} role="img" aria-label="Daily cost by category">
      <ResponsiveContainer>
        <BarChart data={data} margin={{ top: 6, right: 4, bottom: 0, left: 0 }}>
          <XAxis dataKey="day" tickLine={false} axisLine={false} stroke="var(--muted)" fontSize={11.5} />
          <YAxis tickLine={false} axisLine={false} stroke="var(--muted)" fontSize={11.5} width={46} tickFormatter={(v) => "$" + Number(v).toFixed(2)} />
          <Tooltip cursor={{ fill: "var(--tint)" }} content={(p: any) => <ChartTooltip {...p} title={(l) => String(l)} line={(k, v) => [k.replace(/_/g, " "), "$" + v.toFixed(4)]} />} />
          <Legend wrapperStyle={{ fontSize: 12 }} iconType="circle" iconSize={8} />
          {kinds.map((k, i) => <Bar key={k} dataKey={k} stackId="c" fill={COLORS[i % COLORS.length]} radius={i === kinds.length - 1 ? [5, 5, 0, 0] : 0} isAnimationActive={false} />)}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
