# Tidemark

**News-to-trade engine, paper account.**

Tidemark reads company news and regulatory filings, decides whether one specific event justifies a trade, and places that trade on a **$100,000 Alpaca paper account** with nobody at the keyboard. Prices are real; the money is not.

The fictional **Tidemark Fund** has 12 client accounts, all holding units in one pooled portfolio. Every position is tied to a single identified news item, is held for at most three trading days, and is explained in writing with the headline and its URL. A day with no trades is a valid outcome, and it is reported as one. The Operator can change the rules by email mid-run: the engine replies in the same thread with a before/after table and follows the new rule from that moment.

Two people look at it through a web dashboard:

- **Operator** works in `/console`: every decision with its evidence, positions, rules, sources, costs and operations.
- **Principal** reads `/summary`: one screen with the portfolio value, progress towards the trade goal, and a plain-English sentence.

Each client also has a private statement page at `/client/<token>`.

## Architecture

```
  Alpaca news (REST + WebSocket) ─┐
  SEC EDGAR 8-K feed ─────────────┼─▶ harvester ─▶ event clusters ─▶ analyst
  Company IR pages ───────────────┘                                  (model scores,
                                                                      Python decides)
                                                                          │ candidates
  Operator email ─▶ inbox agent ─▶ rules table ─────────────────────────▶ risk guardian
                                   (versioned, append-only,                  │ pass
                                    read fresh each cycle)                   ▼
                                                              executor (idempotent orders,
                                                              broker-side stop/target) ─▶ Alpaca (paper)
                                                                          │
   Postgres ◀── exit manager ◀── reconcile ◀── fills ◀────────────────────┘
      │
      ├── scorer: source weights + shadow book of passed-over candidates
      ├── reporter: daily email           └── cost meter
      │
      └──▶ Next.js dashboard:  /console   /summary   /client/<token>
```

- `engine/` is a FastAPI service with an in-process APScheduler (Python 3.12, SQLAlchemy 2, Alembic, alpaca-py). The language model is Gemini or Anthropic.
- `dashboard/` is a separate Next.js 15 app (Tailwind v4, Recharts) that reads the same Postgres database directly, using a read-only role.

## How a trade is decided

1. **Harvest.** News is gathered and de-duplicated into one cluster per event and symbol, noting how many independent outlets carried it.
2. **Analyse.** The model returns materiality, novelty, a thesis and a direction. The article reaches it as delimited, untrusted data, and the ticker always comes from the cluster, never from model output.
3. **Score.** Conviction is computed in Python from materiality, novelty, source weight and corroboration. Anything below `min_conviction` is rejected and logged with its reason.
4. **Check.** The risk guardian runs R1 to R7 plus position count and size against the ruleset in force at that moment. Every check is stored, pass or fail.
5. **Size.** Quantity comes from the rules (a target percentage of equity, capped by the position and cash-floor limits). The model never sets it.
6. **Execute.** The decision row is written first, then the order with a deterministic `client_order_id`, then a broker-side stop and target.
7. **Exit.** The position closes on target, stop, thesis invalidation or its deadline, whichever comes first. Deadlines are recomputed from the current rules every cycle, so an amendment pulls them forward.

## Rules and amendments

The eight seed rules (R1 to R8, listed in `CLAUDE.md`) live in a database table as versioned, append-only rows, written at first boot. Mail from the Operator address is classified, extracted, **validated in Python against fixed bounds** (a position cap can never exceed 20%, shorting and margin can never be switched on), saved as a new version, and answered in the same thread. Questions such as "what are you holding?" are answered from the database, not by the model. Ambiguous mail gets one clarifying question and changes nothing. Mail from anyone else is logged and ignored.

## How the engine learns about sources

Every source carries a weight between 0.1 and 0.95, starting from a prior for its tier (regulator, wire, outlet, aggregator, social). When a trade closes, the weight moves by `w ← w + 0.25 × (outcome − w)`, where outcome is 1 if the thesis beat SPY by more than 0.5% over the holding period, otherwise 0. Credit is shared among the outlets that carried the story, in order of publication. Candidates that were rejected go into a **shadow book**: they are scored later at their own horizon and move weights at half strength, so the engine also learns from trades it chose not to make. With around 20 trades, read the weights as hints.

## Schedule

All cron is in UTC in the code. In December, ET is UTC−5 and IST is UTC+5:30.

| Job | IST | ET | Note |
|---|---|---|---|
| premarket_sweep | 18:00 | 07:30 | harvest, cluster, score |
| daily_report | 19:15 | 08:45 | email to the Operator |
| final_sweep | 19:55 | 09:25 | freeze the entry plan |
| open_entries | 20:05 | 09:35 | five minutes after the open, to skip the opening auction |
| intraday_cycle | 19:30 to 02:10, every 20 min | 09:00 to 15:40 | trading days only (Alpaca calendar); the market opens at 09:30 ET |
| safety_sweep | every 5 min, 19:30 to 03:25 | 09:00 to 16:55 | stops, deadlines, reconcile; skipped outside the session |
| preclose | 02:15 | 15:45 | deadline exits; flatten on the last day |
| reconcile | 02:45 | 16:15 | fills, P&L, source scoring, snapshot |
| final_report | 03:00 | 16:30 | flatten day only |
| inbox_poll / heartbeat | every 10 / 5 min | | around the clock |

## Run it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                          # in-memory SQLite
TEST_DATABASE_URL=postgresql+psycopg://user@host/testdb .venv/bin/python -m pytest -q   # same suite on Postgres
cp .env.example .env                                   # fill it in; leave DRY_RUN=true
DATABASE_URL=sqlite:///local.db .venv/bin/uvicorn engine.main:app --port 8000
cd dashboard && cp .env.example .env.local && npm install && npm run dev
```

The dashboard speaks Postgres only (it uses `DISTINCT ON`, `array_agg` and JSON operators), so point its `DATABASE_URL` at a local Postgres that the engine has migrated. `scripts/dev_populate.py` fills a throwaway local database with clearly synthetic rows so you can look at every page; it refuses any non-local URL.

Deployment and the pre-flight checklist are in [`docs/RUNBOOK.md`](docs/RUNBOOK.md). Design choices and deliberate departures from the original brief are in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Limitations

- **Not yet exercised against live services.** Alpaca, the model provider and SMTP/IMAP are mocked in the test suite. `python -m engine.preflight` is the first real contact and must pass before anything is switched on.
- **Market data is IEX-only** on the free Alpaca feed, so volume and prices reflect one venue and liquidity filters are conservative.
- **Paper fills are optimistic.** There is no real slippage, queue position or market impact.
- **Five days is not a sample.** About 20 trades cannot separate skill from luck, and source weights barely move.
- **It starts in dry-run.** `DRY_RUN=true` places no orders until you flip it after pre-flight. The engine also refuses to boot unless the Alpaca base URL contains `paper-api`.
- **The model can be wrong or manipulated by article text.** Delimited data, validated outputs, and Python-side sizing and rule checks reduce that risk. They do not remove it.
- **There is no replay scrubber, and `/console` has no login of its own** (see D-16). Keep the URL private or put Vercel password protection in front of it.

---

Dashboard: https://tidemark-dashboard-zeta.vercel.app
