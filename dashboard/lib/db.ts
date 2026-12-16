import { Pool } from "pg";

const g = globalThis as unknown as { __tidemarkPool?: Pool };

function make(): Pool {
  return new Pool({
    connectionString: process.env.DATABASE_URL,
    max: 4,
    idleTimeoutMillis: 20_000,
    connectionTimeoutMillis: 8_000,
    statement_timeout: 8_000,
  });
}

export const pool: Pool = g.__tidemarkPool ?? (g.__tidemarkPool = make());

export async function q<T = Record<string, any>>(sql: string, params: unknown[] = []): Promise<T[]> {
  const r = await pool.query(sql, params as any[]);
  return r.rows as T[];
}

/** A panel that cannot load must say so; it must never invent a number. */
export async function safe<T>(fn: () => Promise<T>, fallback: T): Promise<{ data: T; error: string | null }> {
  try {
    return { data: await fn(), error: null };
  } catch (e: any) {
    return { data: fallback, error: String(e?.message ?? e).slice(0, 200) };
  }
}
