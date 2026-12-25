# Project Status — `agentic-fund`

**Phase:** V1 Foundation — Data, Risk Engine & Ledger Core
**Current Ticket:** `S1-04` (workspace-level risk check for shared Alpaca Paper account)
**Execution Mode:** Paper Trading (Mock / Alpaca Paper — no live keys)
**Product Model:** Multi-Fund, Multi-Agent OS (V1 single user, `owner_id` defaulted; `fund_id` on every object)

## Sprint Backlog (Vertical Slices)

### Sprint 1: Data, Risk Engine & Ledger Core
- [x] **S1-01:** Deterministic fund-level `RiskEngine` (`src/firm/risk_engine.py`) respecting `FundConfig` limits, the daily drawdown kill-switch, and pytest coverage.
- [x] **S1-02:** SQLite repository (`src/memory/store.py`) with `fund_id`/`owner_id` scoping for funds, agents, tickets, immutable `ledger_events`, derived positions, `thesis_journal`, and `pm_feedback`, plus ledger-derived cash/TWR calculation helpers.
- [x] **S1-03:** Swappable `MarketDataProvider` in `src/data/` (`get_bars()`, `get_snapshot()`, `get_news()`, `get_earnings()`). V1 sources: Alpaca Basic (historical OHLCV + IEX snapshots; SIP is 15-min delayed) and Finnhub free (company news + earnings dates). Local DuckDB/Parquet cache with staleness checks so agents share one fetch per cycle.
- [ ] **S1-04:** Workspace-level risk check across funds sharing one Alpaca Paper account: block conflicting/wash orders on the same ticker and reject tickets that would exceed real buying power. Accept a supplied account snapshot (mock in tests). Pytest coverage on top of the fund-level `RiskEngine`.

### Sprint 2: Execution, 2 Starter Agents, Learning & Autonomy
- [ ] **S2-01:** `BrokerAdapter` protocol (`account_id` for future multi-user support) + mock/Alpaca Paper adapter (`src/execution/alpaca_adapter.py`) with `client_order_id` idempotency and broker-side stop-loss/bracket orders.
- [ ] **S2-02:** Base `research_analyst` → `portfolio_manager` → `risk_officer` pipeline (`src/desks/base.py`) with structured Bull/Bear debate. V1 desks only: `core_rebalancer` (drift + inverse-vol) and `equities_swing` (tool-grounded news/bars pitches + `HOLD` / `TRIM` / `ADD` / `ADJUST_STOP` / `CLOSE`). Every ticket carries `decision_trace` (`Data Pulled` → `Bull Case` → `Bear Case` → `AI PM Synthesis` → `Risk Officer Check` → `PM Action`) and a `dedup_key` / cooldown.
- [ ] **S2-03:** Closed-loop feedback memory (no fine-tuning): persist `PMFeedback` and closed-trade `ThesisJournal` post-mortems scoped to `fund_id` / `agent_id`; retrieve relevant lessons as context on later runs. Archetype tools stay hard-coded; mandate and sliders stay user-tuned.
- [ ] **S2-04:** Autonomy router and pause/resume checkpointing for `tier_1_full_approval` (default), `tier_2_guardrailed_auto`, and `tier_3_full_autonomy`, plus per-desk `run_policy` (`session_only` | `always_on`) with scheduled background cycles (pre-market briefing, post-close `LifecycleReview`). Human approval remains a checkpoint before `execute_order`.

### Sprint 3: API & Fund OS UI
- [ ] **S3-01:** FastAPI routes for Create/Manage Fund (including 2–3 starter blueprints), Deposit/Withdraw via `LedgerEvent`, Hire/Configure Agents (`run_policy` and specialty sliders), Ticket Approve/Reject/Resize, Ledger/TWR analytics, Positions/`ThesisJournal`, and workspace risk results.
- [ ] **S3-02:** Next.js/Tailwind frontend (`web/`) with five views: Fund Selector / Create Fund Wizard (blueprints), Blotter (Global + Per-Fund, urgency-grouped, Decision Trace drawer), Fund Org Chart & Autonomy/`run_policy` Settings, Ledger & Performance (TWR vs. Target), Positions & Thesis Journal. Close Session / Exit modal groups desks into *Stopping on exit* vs *Will keep running in background*; browser `beforeunload` when active `session_only` desks exist.
- [ ] **S3-03:** Wire `pm_mode` (`apprentice` | `standard` | `veteran`) across Blotter and Fund views over identical schemas.

## Locked V1 Decisions
- Hierarchy: `Workspace (owner_id)` → `Fund (fund_id: FundConfig)` → `{Agent Org Chart, Immutable Capital Ledger, Positions & ThesisJournal, Decision Pipeline}`. Every table and schema carries `fund_id` and `owner_id`.
- Multiple V1 funds share one Alpaca Paper account via virtual sub-ledgers. Workspace risk blocks cross-fund wash/conflict orders and shared buying-power breaches.
- Stack: Python 3.11+, `uv`, `ruff`, `pytest`, FastAPI, uvicorn, Pydantic v2, SQLite (state, ledger, tickets, positions, feedback), DuckDB/Parquet (market bars and analytics), Alpaca Paper API (`alpaca-py`), Next.js/React/TypeScript/Tailwind (`web/`).
- Agents never hold broker keys or call execution APIs. All orders go through `src/execution/BrokerAdapter` with `account_id`.
- Every `TradeTicket` and `LifecycleTicket` passes deterministic `RiskEngine` (`src/firm/risk_engine.py`) before the blotter or execution.
- Never execute LLM-generated code at runtime.
- Cash, cost basis, P&L, and TWR are derived only from append-only `ledger_events` (`DEPOSIT`, `WITHDRAWAL`, `FILL`, `FEE`, `DIVIDEND`). Never mutate cash or position balances directly.
- Orders carry `client_order_id` idempotency keys and support broker-side stop-loss/bracket orders.
- Market data V1 is $0/mo: Alpaca Basic + Finnhub, cached in DuckDB/Parquet with staleness checks.
- Role (`research_analyst` → `portfolio_manager` → `risk_officer`) is separate from Specialty (product type, strategy style, horizon, risk tier 1–5, sub-book budget %, free-text mandate). V1 ships only `core_rebalancer` and `equities_swing`.
- Current data supports US-listed equities and ETFs. V1 desks should propose `swing` (`equities_swing`) and `core` (`core_rebalancer`) trades. `tactical`/intraday is a poor fit until a later data upgrade. Details live in `ARCHITECTURE.md` §2.2.
- High-level market state (`MarketOutlook`: tape, sector/industry tilts, watchlist) is owned by the `research_analyst` and deferred to desk work. Valuation claims need fundamentals. Details live in `ARCHITECTURE.md` §2.3–2.4.
- Learning is three-layer with no fine-tuning: hard-coded archetype tools/math, user-tuned mandate/sliders, closed-loop `PMFeedback` + `ThesisJournal` memory.
- Default autonomy is `tier_1_full_approval`. Per-desk `run_policy` is `session_only` or `always_on`.
- `pm_mode` is presentation-only over identical schemas.
- FILL events carry `agent_id` and `side`; positions are derived on read, with no positions table.
- TWR and unrealized P&L use caller-supplied marks.

## S1-03 Implementation Notes
- `MarketDataProvider` lives in `src/data/`. Desks should import the cached composite, not Alpaca or Finnhub directly.
- `get_earnings()` was added beside the three methods named in the original ticket so earnings dates stay a first-class tool output.
- Cache is scoped by `owner_id`, not `fund_id`. Market prices are shared facts across funds in the same workspace.
- Bars use SIP when `end` is at least 15 minutes old; otherwise IEX. Snapshots always use IEX on Alpaca Basic.
- Default TTLs: snapshots 60s, intraday bars 5m, daily bars 12h, news 15m, earnings 6h.
- `snapshot_marks()` returns `Decimal` prices that later tickets can pass into risk snapshots and TWR.
- Tests stay offline. Live keys are optional and documented in `.env.example`.

## Next Steps
1. **S1-04:** Implement workspace-level risk on top of the fund-level `RiskEngine`. Use a supplied account snapshot so tests do not need `BrokerAdapter` yet.
2. **S2-01:** Add `BrokerAdapter` with mock + Alpaca Paper, `client_order_id`, and bracket/stop orders. After this lands, workspace buying-power checks can read a live paper-account snapshot.
3. **S2-02:** Build the Analyst → AI PM → Risk Officer pipeline and the two V1 desks. Ground every numeric claim in `src/data/` tool output and attach `decision_trace` + `dedup_key`. The `research_analyst` should also retain a high-level `MarketOutlook`; do not build a separate outlook service.
4. **S2-03:** Retrieve `PMFeedback` and closed-trade `ThesisJournal` lessons on later runs. No fine-tuning.
5. **S2-04:** Add autonomy routing and per-desk `run_policy`, with pause/resume before `execute_order`.
6. **S3-01 → S3-03:** Expose the Fund OS through FastAPI, then the five UI views, exit confirmation, and `pm_mode`.
7. Wire `snapshot_marks()` into risk/TWR callers when desks or the API need live marks. Do not block S1-04 on that wiring.
8. Keep `MarketOutlook`, sector/industry views, watchlists, and any fundamentals adapter inside the `research_analyst`. Defer that work to `S2-02`. Do not block S1-04.

## Open Questions
- **S1-04 wash/conflict definition:** Does a conflict mean opposite-side orders on the same ticker across funds, same-side stacking that breaches shared buying power, or both? Should pending blotter tickets count, or only approved/open orders?
- **S1-04 buying-power inputs:** Which account snapshot fields are required before `BrokerAdapter` exists (`cash`, `buying_power`, open orders)?
- **Mark source for TWR and risk:** Prefer IEX snapshot last trade, delayed SIP daily close, or let the caller choose per use case?
- **S2-01 missing keys:** If Alpaca paper keys are absent, should local runs default to the mock adapter automatically?
- **S2-02 model routing:** Which LLM vendor and model IDs should V1 use for pitches vs routine `HOLD` checks?
- **Finnhub free window:** Is ~1 month of earnings history enough for `equities_swing`, or should S2-02 restrict earnings lookback to that window?
- **Vendor retries:** Should S2-02 add retry/backoff for Alpaca 200/min and Finnhub 60/min limits, or keep S1-03 fail-fast behavior?
- **Live smoke test:** Who will supply local Alpaca paper + Finnhub keys for an optional non-CI smoke test of the live adapters?
- **Fundamentals source:** Confirm whether Finnhub free Basic Financials (`/stock/metric`) is usable with our key. Prefer SEC EDGAR for as-reported statements either way.
- **MarketOutlook cadence:** Refresh post-close only, or also pre-open? Keep this open until the research agent and desk scheduling are designed.

## Deferred / Future Phases

### Phase 2+ (Infra & Memory)
- Migrate SQLite state/feedback store to Dockerized PostgreSQL + `pgvector` for semantic feedback retrieval and multi-user concurrency.
- Reconcile virtual sub-ledgers against Alpaca Portfolio History after the ledger loop is stable.

### Phase 3 (Quant Math & Multi-Asset)
- Upgrade `core_rebalancer` from drift/inverse-vol to Ledoit-Wolf covariance shrinkage, Hierarchical Risk Parity (HRP), and CVaR optimization with domestic/global constraints and turnover costs.
- Add an Options Hedging Desk (protective puts/collars).
- Upgrade market data to Alpaca Algo Trader Plus (real-time SIP + OPRA options) when needed.

### Phase 4 (Multi-User & Multi-Broker)
- Onboard external users via Alpaca Connect (OAuth 2.0) or embedded Alpaca Broker API.
- Add a multi-broker aggregator adapter (e.g., SnapTrade/Plaid for Schwab, Fidelity, IBKR, Robinhood) behind `BrokerAdapter`.

### Deferred product choices
- Whether `HOLD` reviews appear as visible open-trade updates or stay silent logs.
- Whether rotation ideas are approved as one package or as child tickets.
- Whether quiet-day pre-open/post-close briefs always appear.
- Richer review-inbox design beyond trade tickets and lifecycle tickets.
- Standalone market-outlook or fundamentals subsystems. Keep tape, sector/industry views, watchlists, and later valuation work inside the `research_analyst`.

### Optional Future Feature Ideas
- Natural-language Strategy Compiler: LLM compiles plain-English rules into inspectable JSON/YAML strategy configs + slider backtests.
- Gamified Historical Market Replay Arena ("Agent vs. Human") scored on Sharpe/Sortino and drawdown discipline.
- Yahoo Finance / `yfinance` as a fundamentals or price source. No official API; terms restrict automated collection.

## Completed Sprints

### Sprint 0: Skeleton & Contracts
- [x] **S0-01:** Initialize `pyproject.toml` via `uv` (`fastapi`, `uvicorn`, `pydantic>=2`, `duckdb`, `pytest`, `ruff`), `src/` and `tests/` layout, `/health` endpoint.
- [x] **S0-02:** Core Pydantic v2 schemas in `src/schemas/`: `FundConfig`, `AutonomyTier`, `PMMode`, `AgentDeskConfig`, `AgentRole`, `ResearchMemo`, `TradeTicket`, `LifecycleTicket`, `RiskCheckResult`, `LedgerEvent`, `Position`, `ThesisJournal`, `PMFeedback` + validation tests.
