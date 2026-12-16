export const TZ = process.env.NEXT_PUBLIC_TZ_DISPLAY || "Asia/Kolkata";

export const usd = (n: number | null | undefined, d = 2) =>
  n == null || Number.isNaN(n) ? "—" : (n < 0 ? "-" : "") + "$" + Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
export const usdSigned = (n: number | null | undefined, d = 2) => (n == null ? "—" : (n >= 0 ? "+" : "") + usd(n, d));
export const pct = (x: number | null | undefined, d = 2) => (x == null || Number.isNaN(x) ? "—" : (x >= 0 ? "+" : "") + (x * 100).toFixed(d) + "%");
export const pctPlain = (x: number | null | undefined, d = 1) => (x == null ? "—" : (x * 100).toFixed(d) + "%");
export const num = (n: number | null | undefined, d = 0) => (n == null ? "—" : n.toLocaleString("en-US", { maximumFractionDigits: d }));

export function when(iso: string | Date | null | undefined, opts: Intl.DateTimeFormatOptions = {}, tz = TZ) {
  if (!iso) return "—";
  const d = typeof iso === "string" ? new Date(iso) : iso;
  return d.toLocaleString("en-GB", { timeZone: tz, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, ...opts });
}
export const whenET = (iso: string | Date | null | undefined) => (iso ? when(iso, { weekday: "short" }, "America/New_York") + " ET" : "—");
export const whenIST = (iso: string | Date | null | undefined) => (iso ? when(iso, { weekday: "short" }, "Asia/Kolkata") + " IST" : "—");
export const dayKey = (iso: string, tz = TZ) => new Date(iso).toLocaleDateString("en-CA", { timeZone: tz });

export const pnlClass = (n: number | null | undefined) => (n == null || n === 0 ? "text-muted" : n > 0 ? "text-up" : "text-down");

export function ago(iso: string | null | undefined, nowMs = Date.now()) {
  if (!iso) return "never";
  const s = Math.max(0, Math.round((nowMs - new Date(iso).getTime()) / 1000));
  if (s < 90) return `${s}s ago`;
  if (s < 5400) return `${Math.round(s / 60)}m ago`;
  if (s < 172800) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function reasonLabel(r: string | null | undefined) {
  if (!r) return "—";
  return r.replace(/^R(\d)_/, "R$1: ").replace(/^R_/, "").replace(/_/g, " ");
}
