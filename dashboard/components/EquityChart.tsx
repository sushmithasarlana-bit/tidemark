"use client";
import { Area, ComposedChart, Line, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useId } from "react";
import type { CurvePoint, Marker } from "@/lib/data";
import ChartTooltip from "./ChartTooltip";
import EmptyState from "./EmptyState";

const TZ = process.env.NEXT_PUBLIC_TZ_DISPLAY || "Asia/Kolkata";
const stamp = (t: number) => new Date(t).toLocaleString("en-GB", { timeZone: TZ, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });
const day = (t: number) => new Date(t).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: TZ });
const clock = (t: number) => new Date(t).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TZ });
/** One tick per calendar day (in the display timezone), so labels never repeat. */
function dayTicks(points: CurvePoint[]) {
  const ticks: number[] = []; let last = "";
  for (const p of points) { const k = new Date(p.t).toLocaleDateString("en-CA", { timeZone: TZ }); if (k !== last) { ticks.push(p.t); last = k; } }
  return ticks;
}

/**
 * mode "index": portfolio and SPY rebased to 100 (console).
 * mode "usd": the portfolio value in dollars as a gradient area (summary and client pages).
 */
export default function EquityChart({ points, markers = [], height = 280, mode = "index" }: { points: CurvePoint[]; markers?: Marker[]; height?: number; mode?: "index" | "usd" }) {
  const gid = useId().replace(/:/g, "");
  if (points.length < 2) return <EmptyState kind="chart" title="The curve needs two snapshots">The engine records a portfolio snapshot every few minutes during the session. The line appears as soon as there are two.</EmptyState>;
  const near = (t: number) => points.reduce((b, p) => (Math.abs(p.t - t) < Math.abs(b.t - t) ? p : b), points[0]);
  const col = { trade_open: "var(--teal)", trade_close: "var(--muted)", amendment: "var(--warn)" } as const;
  const usd = mode === "usd";
  const ticks = dayTicks(points);
  const multiDay = ticks.length > 1;
  return (
    <div style={{ width: "100%" }}>
      <div style={{ width: "100%", height }} role="img" aria-label={usd ? "Portfolio value over time" : "Portfolio rebased to 100, against SPY"}>
        <ResponsiveContainer>
          <ComposedChart data={points} margin={{ top: 8, right: 6, bottom: 0, left: 0 }}>
            <defs>
              <linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" style={{ stopColor: "var(--teal)", stopOpacity: 0.34 }} />
                <stop offset="100%" style={{ stopColor: "var(--teal)", stopOpacity: 0.02 }} />
              </linearGradient>
            </defs>
            <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} scale="time" ticks={multiDay ? ticks : undefined} tickFormatter={multiDay ? day : clock} tickLine={false} axisLine={false} stroke="var(--muted)" fontSize={11.5} minTickGap={48} />
            <YAxis domain={["auto", "auto"]} tickLine={false} axisLine={false} stroke="var(--muted)" fontSize={11.5} width={usd ? 66 : 42}
              tickFormatter={(v) => (usd ? "$" + Math.round(Number(v)).toLocaleString("en-US") : Number(v).toFixed(1))} />
            <Tooltip cursor={{ stroke: "var(--rule)" }} content={(p: any) => (
              <ChartTooltip {...p} title={(l) => stamp(Number(l)) + " " + TZ.split("/").pop()}
                line={(k, v) => k === "equity" ? [usd ? "Portfolio" : "Portfolio (100 = start)", usd ? "$" + v.toLocaleString("en-US", { maximumFractionDigits: 0 }) : v.toFixed(2)] : k === "spy" ? ["SPY (100 = start)", v.toFixed(2)] : null} />
            )} />
            <Area type="monotone" dataKey="equity" stroke="var(--teal)" strokeWidth={2.2} fill={`url(#${gid})`} dot={false} isAnimationActive={false} connectNulls />
            {!usd && <Line type="monotone" dataKey="spy" stroke="var(--muted)" strokeDasharray="5 4" dot={false} strokeWidth={1.5} connectNulls isAnimationActive={false} />}
            {markers.slice(-60).map((m, i) => { const p = near(m.t); return <ReferenceDot key={i} x={p.t} y={p.equity ?? (usd ? undefined : 100)} r={m.kind === "amendment" ? 5 : 3.6} fill={col[m.kind]} stroke="var(--card)" strokeWidth={1.5} ifOverflow="hidden" />; })}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      {!usd && (
        <div className="faint small" style={{ marginTop: 6, display: "flex", flexWrap: "wrap", gap: "2px 14px" }}>
          <span><i className="dot" style={{ background: "var(--teal)" }} />trade opened</span>
          <span><i className="dot" style={{ background: "var(--muted)" }} />closed</span>
          <span><i className="dot" style={{ background: "var(--warn)" }} />rules amended</span>
          <span>dashed line is SPY</span>
        </div>
      )}
    </div>
  );
}
