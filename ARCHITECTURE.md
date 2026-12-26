# System Architecture

Paper-first **Multi-Fund, Multi-Agent Operating System**. V1 is built for one human operator and is schema-ready for later multi-user use. Sprint work is tracked in `STATUS.md`.

## 1. Multi-Fund Hierarchy

**`FundConfig`** is the top-level container.

```text
Workspace (owner_id; V1 defaults to a single user)
  └── Fund (fund_id)
        ├── Org Chart / Agents
        ├── Capital Ledger (append-only ledger_events)
        ├── Positions & ThesisJournal
        └── Decision Pipeline (tickets, risk, HITL / autonomy)
```

- Every database table and domain object carries `fund_id` and `owner_id` so the system can scale to multi-user without schema rewrites.
- V1 `owner_id` is a defaulted constant for the single operator. `Workspace` is implicit in V1; `FundConfig` is the first persisted container.
- On launch, the app supports **Create New Fund**: `name`, `logo_url` (or icon identifier), initial deposit amount, `target_return_pct`, strategy mandate/thesis, risk limits, `autonomy_tier`, and `pm_mode`. The Create Fund Wizard offers 2–3 starter blueprints for cold-start onboarding.
- Multiple V1 funds may share one Alpaca Paper account. Isolation is via **virtual sub-ledgers** in SQLite/DuckDB so each fund's cash, positions, and returns stay independent.
- A **workspace-level risk check** prevents funds on the shared paper account from issuing conflicting/wash orders on the same ticker or exceeding real buying power.

### `FundConfig` (per fund)

- Identity: `fund_id`, `owner_id`, `name`, `logo_url` / icon identifier
- Mandate: strategy thesis, `target_return_pct`
- Risk limits: max gross/net exposure, max notional per trade/desk, daily drawdown kill-switch, allowed asset classes
- Governance: `autonomy_tier`, `pm_mode`

## 2. Configurable Agent Org Chart (Role × Specialty)

An agent's **Role** is where it sits in the pipeline. Its **Specialty** is what it knows and trades. These are separate fields on `AgentDeskConfig`.

### Roles (`AgentRole`)

1. **`research_analyst`** — Pulls tool-grounded data (market bars, technicals, news, filings, macro) and emits a structured `ResearchMemo`. The memo must include Bull and Bear analysis plus invalidation criteria. This role also owns high-level market-state research: tape, sector/industry tilts, and watchlist notes.
2. **`portfolio_manager`** — Synthesizes `ResearchMemo`s, current fund holdings, and `target_return_pct` to propose sizing, entries, and lifecycle actions (`TradeTicket` / `LifecycleTicket`).
3. **`risk_officer`** — Evaluates proposals against deterministic limits plus correlation/tail-risk concentration. Emits `RiskCheckResult`: `Approve` / `Veto` / `Resize`, with a plain-English explanation.

The deterministic `RiskEngine` (`src/firm/risk_engine.py`) is the hard gate. The risk officer's narrative does not replace it.

### Specialties / Tuning Knobs (`AgentDeskConfig`)

- Product / asset category (e.g., US Equities, ETFs/Macro; Options/Hedging in Phase 3)
- Strategy style (Momentum, Value/Fundamental, Event-Driven/Catalyst, Risk-Optimal Rebalancing)
- Holding horizon: `tactical` \| `swing` \| `core`
- Risk appetite: `1-5`
- Virtual sub-book budget (`%` of fund capital)
- Free-text mandate
- Per-desk `run_policy`: `session_only` (runs only while the app/desk session is active) or `always_on` (scheduled background cycles such as pre-market briefing and post-close `LifecycleReview`)
- Concrete V1 desks only: `core_rebalancer.py` (drift + inverse-vol), `equities_swing.py` (tool-grounded pitches and lifecycle reviews)

## 2.1 Market Data Layer (`$0/mo` V1)

Agents never guess prices or news. A swappable `MarketDataProvider` in `src/data/` exposes `get_bars()`, `get_snapshot()`, `get_news()`, and `get_earnings()`.

- **Alpaca Basic (Free):** historical OHLCV bars and IEX real-time snapshots (SIP is 15-min delayed).
- **Finnhub (Free):** company news and earnings dates.
- Local **DuckDB / Parquet cache** with staleness checks so multiple agents do not redundantly hit external APIs on the same cycle. This cache is a freshness layer: expired keys are refetched and overwritten.
- **Append-only retention archive** (`src/data/archive.py`): persist daily bars, news, and earnings locally so desks can look back after vendor windows expire, especially Finnhub free earnings and news. The TTL cache stays the live-fetch layer. Retention is indefinite for fetched names. V1 retains the traded/watchlist universe; snapshots and intraday bars stay cache-only.

Paid upgrades (Alpaca Algo Trader Plus, real-time SIP, OPRA) stay out of V1.

## 2.2 V1 Trade Universe and Horizons

V1 desks live in `src/desks/`: `core_rebalancer` and `equities_swing`. The current data layer constrains what those desks can ground.

**Supported universe:** US-listed equities and ETFs. Alpaca Basic serves stock bars and stock snapshots. V1 has no options, futures, crypto, or FX feed.

**Available tool outputs:**
- OHLCV bars at `1Min`, `5Min`, `15Min`, `1Hour`, and `1Day`. History can use delayed SIP once the window is at least 15 minutes old.
- IEX snapshot last trade, bid, and ask. This is a single-exchange print: usable for paper marks and stops, weaker for precise intraday entries.
- Finnhub company news and earnings dates. Free-tier earnings coverage is about one month, which fits near-term swing research.

**V1 proposals:**

| Desk | Asset | Horizon | Trade types |
| --- | --- | --- | --- |
| `core_rebalancer` | US equities / ETFs | `core` | Drift and inverse-vol rebalance checks |
| `equities_swing` | US equities | `swing` | Thesis pitches, then `HOLD` / `TRIM` / `ADD` / `ADJUST_STOP` / `CLOSE` |

The schema allows `tactical` \| `swing` \| `core`, and tickets already carry side, size, entry, stop, take-profit, and horizon. Risk checks currently key off the fund's allowed asset classes, with tests defaulting to `US Equities`.

**Horizon fit for the current data:**
- `swing`: best match. Daily bars, delayed SIP history, news, and nearby earnings dates can support multi-day equity theses.
- `core`: also a good match for ETF/equity rebalancing off daily bars and snapshots.
- `tactical` / intraday: bar timeframes exist, but free IEX snapshots and 15-minute delayed SIP make true tactical trading a poor fit until a later data upgrade.

## 2.3 Market Outlook

High-level **market state** belongs to the `research_analyst`. It is research output and retained memory, not a separate service and not a trade ticket.

When the research agent is built, a retained `MarketOutlook` should cover:
- overall tape: constructive, mixed, or defensive
- areas of interest vs areas to de-emphasize
- industries showing relative strength or growth
- a short watchlist
- as-of time, cited tool outputs, and what changed since the last outlook

Current V1 data can ground the tape and sector/industry view with liquid proxies such as `SPY`, `QQQ`, `IWM`, `XLK`, `XLF`, `XLE`, `XLV`, and `XLI`. Finnhub news and earnings dates can add catalyst color for watchlist names.

Valuation claims such as “this company is undervalued” require fundamentals. The research agent must not invent ratios from training memory. Until a fundamentals source is wired, outlooks should stay with price, relative strength, news, and earnings dates.

Deferred for now: blotter treatment of `HOLD` updates, rotation-package approval, quiet-day pre-open/post-close briefs, and a standalone market-outlook subsystem outside the research agent.

## 2.4 Fundamentals Sources

There is no official Yahoo Finance API. Yahoo’s developer site lists Fantasy Sports and Sign In With Yahoo only. Unofficial clients such as `yfinance` scrape Yahoo endpoints, and Yahoo’s terms restrict automated collection. Do not use Yahoo/yfinance as a product data source.

Viable fundamentals paths:
- **SEC EDGAR companyfacts** (`data.sec.gov`): official, free, no API key. XBRL facts from 10-K/10-Q filings: revenue, earnings, assets, EPS. Requires a declared User-Agent and fair-access rate limits (about 10 requests/second). Best source for as-reported US fundamentals.
- **Finnhub free:** Company Profile 2 (`/stock/profile2`) for industry. Basic Financials (`/stock/metric`) documents P/E, margins, and related ratios and is not marked premium on the API docs; confirm with a live free key before relying on it. Full standardized financial statements are paid.
- **Alpha Vantage free:** income statement, balance sheet, cash flow, and earnings history, but only about 25 requests/day. Company Overview ratios are premium. Too tight for a multi-name desk cycle.

Recommended later path: keep Alpaca + Finnhub for prices/news/earnings dates; let the `research_analyst` call any later fundamentals adapter; add SEC EDGAR for statement-level fundamentals; add Finnhub basic metrics only after a live-key check.

## 3. Decision Pipeline & Ticket Loops

Pipeline order: **Research Analyst → AI PM → Risk Officer / RiskEngine → autonomy checkpoint → execution (when allowed)**.

- **Pitch Queue (Entry):** Analysts emit `ResearchMemo`s. The AI PM proposes new trades via `TradeTicket` (ticker, side, size, target entry, stop-loss, take-profit, horizon, thesis, bull/bear/invalidation, portfolio impact, confidence, cited tool outputs, risk checks).
  - PM actions: `APPROVE`, `RESIZE_AND_APPROVE`, `SNOOZE`, `REJECT` (optional note logged to `PMFeedback`).
- **Position Review Queue (Lifecycle):** Open positions belong to their owning agent/fund and carry a `ThesisJournal`. Scheduled reviews compare live price/news against the original entry thesis and emit `LifecycleTicket` actions: `HOLD` (silent log), `TRIM`, `ADD`, `ADJUST_STOP`, or `CLOSE`.
- Every ticket includes a `decision_trace` (`Data Pulled` → `Bull Case` → `Bear Case` → `AI PM Synthesis` → `Risk Officer Check` → `PM Action`) and a `dedup_key` / cooldown so desks do not spam the blotter.

Orchestration is an explicit Python pause/resume state machine in `src/orchestration/`. Human approval is a checkpoint **before** `execute_order`. After approval or an autonomy auto-clear, orchestration maps the ticket onto `BrokerAdapter`, submits with `client_order_id`, and posts an append-only `FILL` when the paper order fills.

## 4. Configurable Autonomy Spectrum

Each `FundConfig` carries an `autonomy_tier`:

| Tier | Behavior |
| --- | --- |
| `tier_1_full_approval` (default) | Every `TradeTicket` and `LifecycleTicket` pauses at the PM Blotter. Nothing executes without an explicit human click. |
| `tier_2_guardrailed_auto` | Small/low-risk trades and routine `HOLD` / `ADJUST_STOP` actions auto-execute within pre-set deterministic caps. Large positions, new tickers, and limit edge cases escalate to the PM Blotter. V1 auto notional cap: `min(fund.max_notional_per_trade * 0.25, 2500)`. |
| `tier_3_full_autonomy` | Once Analyst → AI PM → deterministic `RiskEngine` all pass, orders route straight to `execution/` and log to the ledger for post-trade review. |

Autonomy never bypasses the RiskEngine, kill-switch, paper-only default, or append-only ledger. Fund and workspace risk re-run immediately before submit.

Each desk also carries a `run_policy`:

| Policy | Behavior |
| --- | --- |
| `session_only` | Runs only while the app/desk session is active; pauses on exit. |
| `always_on` | May run callable pre-market and post-close cycles even when the UI is closed. A background daemon is still out of scope for S2-04. |

On **Close Session / Exit**, the UI groups desks into *Stopping on exit* vs *Will keep running in background*, and the browser shows a `beforeunload` warning when any `session_only` desk is active.

## 5. Deposits, Target Returns & Immutable Ledger

**`LedgerEvent`** is a first-class schema and table (`ledger_events`).

Event types: `DEPOSIT`, `WITHDRAWAL`, `FILL`, `FEE`, `DIVIDEND`.

**Hard invariant:** never mutate a fund's cash balance or position size float directly. Always derive cash, cost basis, and realized/unrealized P&L from the append-only ledger.

- Initial fund creation records a `DEPOSIT`.
- Track **Time-Weighted Return (TWR)** alongside Total P&L and progress toward `target_return_pct` so mid-stream deposits/withdrawals do not distort return percentages.
- Reconciliation against Alpaca Portfolio History is a future verification step.

## 6. Agent Intelligence Principles

1. **Tool-First, Grounded Reasoning.** Agents must never guess prices, ratios, or volatility from training memory. Every numeric claim in a `ResearchMemo` or `TradeTicket` must cite deterministic tool output.
2. **Structured Debate (Bull vs. Bear).** Before an AI PM pitches a trade, Bull and Bear analyst perspectives must be generated and reconciled, with explicit invalidation criteria.
3. **Model Routing.** Reserve stronger reasoning models for trade pitches, thesis synthesis, and post-mortems. Use faster/cheaper models for routine `HOLD` checks and news triage.
4. **Closed-Loop Memory.** Store closed-trade outcomes and human `PMFeedback` (rejections, resizes, reasons) scoped to `fund_id` / `agent_id`, and retrieve relevant past lessons on future runs. V1 retrieval is deterministic SQLite ranking, not `pgvector`. Lessons are context for later memos and tickets; they do not replace archetype math or the RiskEngine.

Agent learning is three-layer with **no fine-tuning**:

1. **Archetype (hard-coded):** deterministic toolset and math.
2. **Mandate & sliders (user-tuned):** risk tier, horizon, universe, budget %, free-text mandate.
3. **Closed-loop feedback memory:** `PMFeedback` and closed-trade `ThesisJournal` post-mortems retrieved as context on later runs.

## 7. Skill-Level Presentation Layer (`pm_mode`)

`pm_mode` is a pure presentation layer over identical underlying schemas:

- `apprentice`: plain-English thesis breakdown, metric explanations, bull/bear/invalidation, inline glossary, sanity-check prompts, ex-post debriefs.
- `standard`: concise thesis + risk metrics with an expandable deep-dive.
- `veteran`: compact institutional blotter layout.

## 8. Execution & Safety Boundary

- Agents never hold broker credentials or call execution APIs. All orders go through `execution/BrokerAdapter`.
- The `BrokerAdapter` protocol includes `account_id` / `user_id` for future multi-user OAuth / Broker API extensibility.
- Every ticket must pass the deterministic `RiskEngine` before reaching the blotter or `execution/`. Orchestration re-runs fund and workspace risk immediately before `execute_order`.
- Never execute LLM-generated Python at runtime.
- Paper-first: Alpaca Paper API default, `client_order_id` idempotency keys required, broker-side stop-loss/bracket orders supported, kill-switch enforced.
- Workspace-level risk sits above fund-level `RiskEngine` when multiple virtual funds share one paper account.

## 9. Target Directory Layout

```text
├── AGENTS.md
├── ARCHITECTURE.md
├── STATUS.md
├── pyproject.toml                 # uv-managed Python project
├── src/
│   ├── schemas/                   # Shared Pydantic v2 contracts
│   │   ├── fund.py                # FundConfig, AutonomyTier, PMMode
│   │   ├── desk.py                # AgentDeskConfig, AgentRole
│   │   ├── research.py            # ResearchMemo
│   │   ├── tickets.py             # TradeTicket, LifecycleTicket, RiskCheckResult
│   │   ├── ledger.py              # LedgerEvent
│   │   └── portfolio.py           # Position, ThesisJournal, PMFeedback
│   ├── data/                      # MarketDataProvider, Alpaca Basic, Finnhub, DuckDB/Parquet cache
│   ├── firm/                      # RiskEngine, workspace risk, exposure aggregator, kill-switch
│   ├── desks/                     # Base agent interfaces + concrete fund desks
│   │   ├── base.py                # Research Analyst → AI PM → Risk Officer
│   │   ├── core_rebalancer.py
│   │   └── equities_swing.py
│   ├── orchestration/             # Autonomy router + pause/resume checkpoints
│   ├── memory/                    # SQLite repo, DuckDB analytics, ledger/TWR helpers, feedback retrieval
│   ├── execution/                 # BrokerAdapter protocol + Alpaca Paper adapter
│   └── api/                       # FastAPI routes serving the frontend
├── tests/                         # Pytest suite (focus: RiskEngine, ledger math, schema validation)
└── web/                           # Next.js / React / Tailwind frontend
```

Frontend views (`web/`):

1. Fund Selector / Create Fund Wizard (2–3 starter blueprints)
2. Blotter (Global + Per-Fund, urgency-grouped, Decision Trace drawer)
3. Fund Org Chart & Autonomy / `run_policy` Settings
4. Ledger & Performance (TWR vs. Target)
5. Positions & Thesis Journal
