import { cache } from "react";
import { q } from "./db";

export const INCEPTION = Number(process.env.INCEPTION_EQUITY || 100000);
const iso = (d: any) => (d ? new Date(d).toISOString() : null);
const f = (x: any) => (x == null ? null : Number(x));

// ------------------------------------------------------------------ rules
export async function getRules(): Promise<{ values: Record<string, any>; version: number }> {
  const rows = await q<{ key: string; value: any; version: number }>(
    `SELECT DISTINCT ON (key) key, value, version FROM rules WHERE effective_from <= now() AND key NOT LIKE 'text.%' ORDER BY key, version DESC`,
  );
  const values: Record<string, any> = {};
  let version = 0;
  for (const r of rows) {
    values[r.key] = r.value;
    version = Math.max(version, r.version);
  }
  return { values, version };
}

// ------------------------------------------------------------------ header strip
export type Header = {
  equity: number | null; cash: number | null; asOf: string | null;
  dayChange: number | null; dayChangePct: number | null; toDate: number | null; toDatePct: number | null;
  openPositions: number; completed: number; opened: number; target: number;
  halted: boolean; marketOpen: boolean | null; lastHeartbeat: string | null; rulesVersion: number; dryRun: boolean | null;
  sessionsRemaining: number | null; requiredPerSession: number | null; behindPace: boolean | null;
};

export const getHeader = cache(async (): Promise<Header> => {
  const [snap] = await q(`SELECT ts, equity, cash FROM portfolio_snaps ORDER BY ts DESC LIMIT 1`);
  const [base] = await q(
    `SELECT equity FROM portfolio_snaps WHERE ts < (date_trunc('day', now() AT TIME ZONE 'America/New_York') AT TIME ZONE 'America/New_York') ORDER BY ts DESC LIMIT 1`,
  );
  const [hb] = await q(`SELECT started_at, metrics FROM runs WHERE job_name='heartbeat' ORDER BY started_at DESC LIMIT 1`);
  const [cnt] = await q(
    `SELECT count(*) FILTER (WHERE status='open') AS open, count(*) FILTER (WHERE status='closed') AS closed, count(*) AS total FROM trades`,
  );
  const rules = await getRules();
  const equity = snap ? Number(snap.equity) : hb?.metrics?.equity ?? null;
  const baseEq = base ? Number(base.equity) : INCEPTION;
  const m = hb?.metrics || {};
  return {
    equity, cash: snap ? Number(snap.cash) : hb?.metrics?.cash ?? null, asOf: iso(snap?.ts ?? hb?.started_at),
    dayChange: equity == null ? null : equity - baseEq, dayChangePct: equity == null ? null : equity / baseEq - 1,
    toDate: equity == null ? null : equity - INCEPTION, toDatePct: equity == null ? null : equity / INCEPTION - 1,
    openPositions: Number(cnt?.open ?? 0), completed: Number(cnt?.closed ?? 0), opened: Number(cnt?.total ?? 0),
    target: Number(rules.values.target_trade_count ?? 20), halted: !!rules.values.trading_halted,
    marketOpen: m.market_open ?? null, lastHeartbeat: iso(hb?.started_at), rulesVersion: rules.version, dryRun: m.dry_run ?? null,
    sessionsRemaining: m.sessions_remaining ?? null, requiredPerSession: m.required_per_session ?? null, behindPace: m.behind_pace ?? null,
  };
});

// ------------------------------------------------------------------ equity curve
export type CurvePoint = { t: number; equity: number | null; spy: number | null };
export type Marker = { t: number; kind: "trade_open" | "trade_close" | "amendment"; label: string; pnl?: number | null; detail?: string };

export async function getCurve(): Promise<{ points: CurvePoint[]; markers: Marker[] }> {
  const snaps = await q(`SELECT ts, equity, benchmark_spy FROM portfolio_snaps ORDER BY ts LIMIT 6000`);
  const firstSpy = snaps.find((s) => s.benchmark_spy != null)?.benchmark_spy;
  const points = snaps.map((s) => ({
    t: new Date(s.ts).getTime(),
    equity: (Number(s.equity) / INCEPTION) * 100,
    spy: firstSpy && s.benchmark_spy != null ? (Number(s.benchmark_spy) / Number(firstSpy)) * 100 : null,
  }));
  const trades = await q(`SELECT symbol, opened_at, closed_at, pnl, exit_reason FROM trades ORDER BY opened_at`);
  const markers: Marker[] = [];
  for (const t of trades) {
    markers.push({ t: new Date(t.opened_at).getTime(), kind: "trade_open", label: `${t.symbol} opened` });
    if (t.closed_at) markers.push({ t: new Date(t.closed_at).getTime(), kind: "trade_close", label: `${t.symbol} closed (${t.exit_reason})`, pnl: f(t.pnl) });
  }
  const am = await q(`SELECT effective_from, created_at, interpretation, diff, rules_version FROM rule_amendments WHERE applied ORDER BY created_at`);
  for (const a of am) {
    const keys = Object.keys(a.diff || {}).join(", ");
    markers.push({ t: new Date(a.effective_from ?? a.created_at).getTime(), kind: "amendment", label: `Rules v${a.rules_version}: ${keys}`, detail: a.interpretation });
  }
  return { points, markers };
}

// ------------------------------------------------------------------ trades with provenance
export type TradeRow = {
  id: number; symbol: string; status: string; qty: number; entryPrice: number; exitPrice: number | null; stop: number | null; target: number | null;
  openedAt: string; closedAt: string | null; deadlineAt: string; deadlineNote: string | null; exitReason: string | null; pnl: number | null; pnlPct: number | null;
  thesisPlayedOut: boolean | null; rationale: string; rulesVersion: number | null;
  headline: string | null; url: string | null; publishedAt: string | null; sourceName: string | null; sourceTier: string | null; sourceId: number | null;
  minutesToAct: number | null; materiality: number | null; novelty: number | null; sourceWeight: number | null; corroboration: number | null;
  conviction: number | null; thesis: string | null; checks: { name: string; passed: boolean; detail: string }[] | null; decisionRulesVersion: number | null;
  marketValue: number | null;
};

export const getTrades = cache(async (): Promise<TradeRow[]> => {
  const rows = await q(`
    SELECT t.*, c.materiality, c.novelty, c.source_weight, c.corroboration_count, c.conviction, c.thesis,
           n.headline, n.url, n.published_at, n.source_id AS news_source_id, s.name AS source_name, s.tier AS source_tier,
           d.rules_version AS decision_rules_version, d.checks
    FROM trades t
    LEFT JOIN candidates c ON c.id = t.candidate_id
    LEFT JOIN news_items n ON n.id = t.entry_news_item_id
    LEFT JOIN sources s ON s.id = n.source_id
    LEFT JOIN decisions d ON d.id = t.decision_id
    ORDER BY t.opened_at DESC LIMIT 500`);
  const [snap] = await q(`SELECT positions FROM portfolio_snaps ORDER BY ts DESC LIMIT 1`);
  const pos: Record<string, any> = {};
  for (const p of (snap?.positions as any[]) || []) pos[p.symbol] = p;
  return rows.map((r) => ({
    id: r.id, symbol: r.symbol, status: r.status, qty: Number(r.qty), entryPrice: Number(r.entry_price), exitPrice: f(r.exit_price),
    stop: f(r.stop_price), target: f(r.target_price), openedAt: iso(r.opened_at)!, closedAt: iso(r.closed_at), deadlineAt: iso(r.deadline_at)!,
    deadlineNote: r.deadline_note, exitReason: r.exit_reason, pnl: f(r.pnl), pnlPct: f(r.pnl_pct), thesisPlayedOut: r.thesis_played_out,
    rationale: r.rationale, rulesVersion: r.rules_version, headline: r.headline, url: r.url, publishedAt: iso(r.published_at),
    sourceName: r.source_name, sourceTier: r.source_tier, sourceId: r.news_source_id,
    minutesToAct: r.published_at ? Math.round((new Date(r.opened_at).getTime() - new Date(r.published_at).getTime()) / 60000) : null,
    materiality: f(r.materiality), novelty: f(r.novelty), sourceWeight: f(r.source_weight), corroboration: r.corroboration_count,
    conviction: f(r.conviction), thesis: r.thesis, checks: r.checks, decisionRulesVersion: r.decision_rules_version,
    marketValue: r.status === "open" ? (pos[r.symbol]?.value != null ? Number(pos[r.symbol].value) : Number(r.qty) * Number(r.entry_price)) : null,
  }));
});

// ------------------------------------------------------------------ no-trade ledger
export type LedgerRow = {
  id: number; symbol: string | null; headline: string | null; url: string | null; conviction: number; reason: string | null; status: string;
  direction: string; shadowPnlPct: number | null; shadowScoredAt: string | null; createdAt: string; source: string | null;
};
export async function getLedger(): Promise<LedgerRow[]> {
  const rows = await q(`
    SELECT c.id, c.symbol, c.conviction, c.reject_reason, c.status, c.direction, c.shadow_pnl_pct, c.shadow_scored_at, c.created_at,
           n.headline, n.url, s.name AS source
    FROM candidates c LEFT JOIN news_items n ON n.id = c.news_item_id LEFT JOIN sources s ON s.id = c.source_id
    WHERE c.status IN ('rejected','expired') ORDER BY c.created_at DESC LIMIT 400`);
  return rows.map((r) => ({ id: r.id, symbol: r.symbol, headline: r.headline, url: r.url, conviction: Number(r.conviction), reason: r.reject_reason ?? "expired",
    status: r.status, direction: r.direction, shadowPnlPct: f(r.shadow_pnl_pct), shadowScoredAt: iso(r.shadow_scored_at),
    createdAt: iso(r.created_at)!, source: r.source }));
}

// ------------------------------------------------------------------ source league
export type SourceRow = {
  id: number; name: string; tier: string; weight: number; trades: number; closed: number; wins: number; avgPnl: number | null; shadowN: number;
  history: { t: number; w: number; shadow: boolean }[];
};
export async function getSources(): Promise<SourceRow[]> {
  const rows = await q(`
    SELECT s.id, s.name, s.tier, s.weight,
      (SELECT count(*) FROM trades t WHERE t.source_id = s.id) AS trades,
      (SELECT count(*) FROM trades t WHERE t.source_id = s.id AND t.status = 'closed') AS closed,
      (SELECT count(*) FROM trades t WHERE t.source_id = s.id AND t.status = 'closed' AND t.pnl > 0) AS wins,
      (SELECT avg(t.pnl_pct) FROM trades t WHERE t.source_id = s.id AND t.status = 'closed') AS avg_pnl,
      (SELECT count(*) FROM source_score_history h WHERE h.source_id = s.id AND h.is_shadow) AS shadow_n
    FROM sources s ORDER BY s.weight DESC`);
  const hist = await q(`SELECT source_id, ts, old_w, new_w, is_shadow FROM source_score_history ORDER BY ts`);
  const by: Record<number, SourceRow["history"]> = {};
  for (const h of hist) (by[h.source_id] ||= []).push({ t: new Date(h.ts).getTime(), w: Number(h.new_w), shadow: h.is_shadow });
  return rows.map((r) => ({ id: r.id, name: r.name, tier: r.tier, weight: Number(r.weight), trades: Number(r.trades), closed: Number(r.closed), wins: Number(r.wins),
    avgPnl: f(r.avg_pnl), shadowN: Number(r.shadow_n), history: by[r.id] || [] }));
}

// ------------------------------------------------------------------ amendments
export type Amendment = {
  id: number; createdAt: string; effectiveFrom: string | null; applied: boolean; version: number | null; interpretation: string | null;
  excerpt: string | null; diff: Record<string, { from: any; to: any }>; reply: string | null; fromAddr: string | null; tradeIds: number[];
};
export async function getAmendments(): Promise<Amendment[]> {
  const rows = await q(`SELECT a.*, e.from_addr FROM rule_amendments a LEFT JOIN emails_in e ON e.id = a.email_id ORDER BY a.created_at DESC LIMIT 50`);
  const under = await q(`SELECT d.rules_version, array_agg(t.id ORDER BY t.id) AS ids FROM decisions d JOIN trades t ON t.decision_id = d.id GROUP BY d.rules_version`);
  const map: Record<number, number[]> = {};
  for (const u of under) map[u.rules_version] = u.ids;
  return rows.map((r) => ({ id: r.id, createdAt: iso(r.created_at)!, effectiveFrom: iso(r.effective_from), applied: r.applied, version: r.rules_version,
    interpretation: r.interpretation, excerpt: r.raw_excerpt, diff: r.diff || {}, reply: r.reply_body, fromAddr: r.from_addr, tradeIds: r.rules_version ? map[r.rules_version] || [] : [] }));
}

// ------------------------------------------------------------------ cost
export type CostData = { byDay: Record<string, any>[]; kinds: string[]; total: number; perDecision: number | null; pnl: number; label: string; cumulative: { day: string; usd: number }[] };
export async function getCost(): Promise<CostData> {
  const tz = process.env.NEXT_PUBLIC_TZ_DISPLAY || "Asia/Kolkata";
  const rows = await q(`SELECT (created_at AT TIME ZONE $1)::date AS day, kind, sum(usd) AS usd FROM cost_events GROUP BY 1, 2 ORDER BY 1`, [tz]);
  const days: Record<string, Record<string, any>> = {};
  const kinds = new Set<string>();
  for (const r of rows) {
    const d = new Date(r.day).toISOString().slice(0, 10);
    (days[d] ||= { day: d })[r.kind] = Number(r.usd);
    kinds.add(r.kind);
  }
  const byDay = Object.values(days);
  const total = rows.reduce((s, r) => s + Number(r.usd), 0);
  const [dec] = await q(`SELECT count(*) AS n FROM decisions`);
  const [p] = await q(`SELECT coalesce(sum(pnl),0) AS pnl FROM trades WHERE status='closed'`);
  const pnl = Number(p.pnl);
  let run = 0;
  const cumulative = byDay.map((d) => { run += [...kinds].reduce((s, k) => s + (d[k] || 0), 0); return { day: d.day, usd: run }; });
  return { byDay, kinds: [...kinds], total, perDecision: Number(dec.n) ? total / Number(dec.n) : null, pnl,
    label: pnl <= 0 ? (total > 0 ? "cost exceeded gains" : "no gains yet") : `${((total / pnl) * 100).toFixed(1)}% of realised gains`, cumulative };
}

// ------------------------------------------------------------------ operations
export async function getRuns() {
  const rows = await q(`SELECT id, job_name, started_at, finished_at, status, error FROM runs WHERE job_name <> 'heartbeat' ORDER BY started_at DESC LIMIT 80`);
  return rows.map((r) => ({ id: r.id, job: r.job_name, startedAt: iso(r.started_at)!, durationMs: r.finished_at ? new Date(r.finished_at).getTime() - new Date(r.started_at).getTime() : null, status: r.status, error: r.error }));
}
export async function getRiskEvents() {
  const rows = await q(`SELECT id, ts, type, CASE WHEN type='unauthorised_directive' THEN jsonb_build_object('note','sender and subject kept in the database only') ELSE detail::jsonb END AS detail,
                        action_taken FROM risk_events ORDER BY ts DESC LIMIT 60`);
  return rows.map((r) => ({ id: r.id, ts: iso(r.ts)!, type: r.type, detail: r.detail, action: r.action_taken }));
}
export async function getFunnel() {
  const rows = await q(`SELECT key, value FROM kv_state WHERE key LIKE 'funnel:%' ORDER BY key DESC LIMIT 6`);
  const [d] = await q(`SELECT count(*) FILTER (WHERE action='enter') AS entered, count(*) AS decisions FROM decisions`);
  return { days: rows.map((r) => ({ day: String(r.key).slice(7), ...(r.value as Record<string, number>) })), entered: Number(d.entered), decisions: Number(d.decisions) };
}

// ------------------------------------------------------------------ client statement & summary
/** The `families` table holds the client accounts (the table name predates the "client" wording). */
export async function getClientByToken(token: string) {
  const [fam] = await q(`SELECT id, name, units FROM families WHERE token = $1`, [token]);
  if (!fam) return null;
  const [tot] = await q(`SELECT sum(units) AS total FROM families`);
  return { id: fam.id as number, name: fam.name as string, units: Number(fam.units), totalUnits: Number(tot.total) };
}
export async function getEquitySeries(): Promise<{ t: number; equity: number }[]> {
  const rows = await q(`SELECT ts, equity FROM portfolio_snaps ORDER BY ts LIMIT 6000`);
  return rows.map((r) => ({ t: new Date(r.ts).getTime(), equity: Number(r.equity) }));
}
export async function getTradeStats() {
  const [r] = await q(`SELECT count(*) FILTER (WHERE status='closed') AS closed, count(*) FILTER (WHERE status='closed' AND pnl > 0) AS wins, max(pnl) FILTER (WHERE status='closed') AS best FROM trades`);
  const [b] = await q(`SELECT symbol, pnl, pnl_pct FROM trades WHERE status='closed' ORDER BY pnl DESC LIMIT 1`);
  return { closed: Number(r.closed), wins: Number(r.wins), best: b ? { symbol: b.symbol as string, pnl: Number(b.pnl), pct: Number(b.pnl_pct) } : null };
}
export async function getTradedToday(): Promise<{ opened: number; reasons: { reason: string; n: number }[]; scored: number }> {
  const [o] = await q(`SELECT count(*) AS n FROM trades WHERE opened_at >= (date_trunc('day', now() AT TIME ZONE 'America/New_York') AT TIME ZONE 'America/New_York')`);
  const rs = await q(`SELECT coalesce(reject_reason,'expired') AS reason, count(*) AS n FROM candidates WHERE status IN ('rejected','expired') AND created_at >= now() - interval '24 hours' GROUP BY 1 ORDER BY 2 DESC LIMIT 4`);
  const [sc] = await q(`SELECT count(*) AS n FROM candidates WHERE created_at >= now() - interval '24 hours'`);
  return { opened: Number(o.n), reasons: rs.map((x) => ({ reason: x.reason, n: Number(x.n) })), scored: Number(sc.n) };
}
