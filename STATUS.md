# Project Status — `agentic-fund`

**Phase:** V1 Foundation — Execution, Starter Agents, Learning & Autonomy
**Current Ticket:** `S2-06` (structured memory mechanics on top of the S2-03 V1 loop)
**Execution Mode:** Paper Trading (Mock / Alpaca Paper — no live keys)
**Product Model:** Multi-Fund, Multi-Agent OS (V1 single user, `owner_id` defaulted; `fund_id` on every object)

## Sprint Backlog (Vertical Slices)

### Sprint 2: Execution, 2 Starter Agents, Learning & Autonomy
- [x] **S2-01:** `BrokerAdapter` protocol (`account_id` for future multi-user support) + mock/Alpaca Paper adapter (`src/execution/alpaca_adapter.py`) with `client_order_id` idempotency and broker-side stop-loss/bracket orders.
- [x] **S2-02:** Base `research_analyst` → `portfolio_manager` → `risk_officer` pipeline (`src/desks/base.py`) with structured Bull/Bear debate. V1 desks only: `core_rebalancer` (drift + inverse-vol) and `equities_swing` (tool-grounded news/bars pitches + `HOLD` / `TRIM` / `ADD` / `ADJUST_STOP` / `CLOSE`). Every ticket carries `decision_trace` (`Data Pulled` → `Bull Case` → `Bear Case` → `AI PM Synthesis` → `Risk Officer Check` → `PM Action`) and a `dedup_key` / cooldown.
- [x] **S2-03:** Basic closed-loop memory V1 (no fine-tuning). Give desks memory scoped to `(fund_id, agent_id)` so later Analyst (Bull/Bear) and AI PM runs retrieve past human PM actions and closed-trade outcomes as context. Write path: persist `PMFeedback` on approve/reject/resize and record closed-trade outcomes in `ThesisJournal` scoped by `fund_id`, `agent_id`, and `ticker`. Read path (`src/memory/feedback.py`): simple SQLite retrieval of recent feedback and closed-trade notes for `(fund_id, agent_id)`. Format retrieved lessons into a compact **"Past Lessons & PM Preferences"** block for both Analyst and AI PM prompts, and log injected lesson IDs in `decision_trace`. Archetype tools stay hard-coded; mandate and sliders stay user-tuned.
- [x] **S2-04:** Autonomy router and pause/resume checkpointing for `tier_1_full_approval` (default), `tier_2_guardrailed_auto`, and `tier_3_full_autonomy`, plus per-desk `run_policy` (`session_only` | `always_on`) with scheduled background cycles (pre-market briefing, post-close `LifecycleReview`). Human approval remains a checkpoint before `execute_order`.
- [x] **S2-05:** Market-data retention archive in `src/data/`. Keep the existing DuckDB/Parquet TTL cache for live fetches. Add a separate append-only local history, scoped by `owner_id`, that merges daily bars by ticker/timeframe/timestamp and persists news and earnings as they are fetched. Desks and the `research_analyst` should be able to look back beyond vendor windows (especially Finnhub free earnings/news) for grounded trade choices. Do not treat the TTL cache as the archive. V1 retains the traded/watchlist universe; full-market 1-minute or tick history stays out of scope.
- [ ] **S2-06:** Structured memory mechanics (no fine-tuning), separate from the S2-03 V1 loop. Contrastive episodic memory: store wins as positive exemplars (approved tickets that closed profitably) and losses as negative exemplars (rejected/resized tickets or losing closed trades with reason/failure mode), and return a balanced slice on retrieval. Human preference distillation: add structured `(ticker, action, tag, reason)` metadata on `PMFeedback` and consolidate recurring rejection reasons into a concise per-desk **"PM Style Card"** (5–10 bullet preferences). Grounded reflection: on trade close, store a 1–2 sentence lesson anchored to the original `ThesisJournal` entry (entry thesis, invalidation, target vs realized P&L/outcome) with provenance (`ticket_id`, `ticker`, timestamp, outcome tag). Admission control and staleness decay: upgrade `src/memory/feedback.py` ranking to prefer exact `ticker` matches, then recent `reject`/`resize` feedback and closed-trade lessons; cap injected items (for example 5–8) and apply recency weighting so stale notes do not drown out live market data. Future `pgvector` semantic retrieval stays deferred to Phase 2+.

### Sprint 3: API & Fund OS UI
- [ ] **S3-01:** FastAPI routes for Create/Manage Fund (including 2–3 starter blueprints), Deposit/Withdraw via `LedgerEvent`, Hire/Configure Agents (`run_policy` and specialty sliders), Ticket Approve/Reject/Resize, Ledger/TWR analytics, Positions/`ThesisJournal`, and workspace risk results.
- [ ] **S3-02:** Next.js/Tailwind frontend (`web/`) with five views: Fund Selector / Create Fund Wizard (blueprints), Blotter (Global + Per-Fund, urgency-grouped, Decision Trace drawer), Fund Org Chart & Autonomy/`run_policy` Settings, Ledger & Performance (TWR vs. Target), Positions & Thesis Journal. Close Session / Exit modal groups desks into *Stopping on exit* vs *Will keep running in background*; browser `beforeunload` when active `session_only` desks exist.
- [ ] **S3-03:** Wire `pm_mode` (`apprentice` | `standard` | `veteran`) across Blotter and Fund views over identical schemas.

## Locked V1 Decisions
- Hierarchy: `Workspace (owner_id)` → `Fund (fund_id: FundConfig)` → `{Agent Org Chart, Immutable Capital Ledger, Positions & ThesisJournal, Decision Pipeline}`. Every table and schema carries `fund_id` and `owner_id`.
- Multiple V1 funds share one Alpaca Paper account via virtual sub-ledgers. Workspace risk blocks cross-fund wash/conflict orders and shared buying-power breaches.
- S1-04 conflict rule: opposite-side size-changing activity on the same ticker is vetoed, including another desk on the same fund. Same-side stacking is allowed and gated only by shared buying power. Held positions without a working order are not a conflict.
- S1-04 in-flight set: `pending_risk`, `pending_pm`, and `approved` tickets count, plus supplied open broker orders. `rejected`, `snoozed`, `cancelled`, and `executed` do not.
- S1-04 account snapshot requires `cash`, `buying_power`, and `open_orders`. Buys consume `buying_power` after reserved in-flight buys. Pending sells do not free buying power.
- Stack: Python 3.11+, `uv`, `ruff`, `pytest`, FastAPI, uvicorn, Pydantic v2, SQLite (state, ledger, tickets, positions, feedback), DuckDB/Parquet (market bars and analytics), Alpaca Paper API (`alpaca-py`), Next.js/React/TypeScript/Tailwind (`web/`).
- Agents never hold broker keys or call execution APIs. All orders go through `src/execution/BrokerAdapter` with `account_id`.
- Every `TradeTicket` and `LifecycleTicket` passes deterministic `RiskEngine` (`src/firm/risk_engine.py`) and, on the shared paper account, the workspace wrappers before the blotter or execution.
- Never execute LLM-generated code at runtime.
- Cash, cost basis, P&L, and TWR are derived only from append-only `ledger_events` (`DEPOSIT`, `WITHDRAWAL`, `FILL`, `FEE`, `DIVIDEND`). Never mutate cash or position balances directly.
- Orders carry `client_order_id` idempotency keys and support broker-side stop-loss/bracket orders.
- If both Alpaca paper keys are absent, `broker_from_env()` falls back to the mock adapter. A single missing key is a config error. Live trading stays refused.
- Market data V1 is $0/mo: Alpaca Basic + Finnhub, cached in DuckDB/Parquet with staleness checks.
- The S1-03 cache is a freshness layer, not a history archive. S2-05 keeps daily bars, news, and earnings indefinitely for fetched names in a separate owner-scoped archive.
- Role (`research_analyst` → `portfolio_manager` → `risk_officer`) is separate from Specialty (product type, strategy style, horizon, risk tier 1–5, sub-book budget %, free-text mandate). V1 ships only `core_rebalancer` and `equities_swing`.
- Current data supports US-listed equities and ETFs. V1 desks should propose `swing` (`equities_swing`) and `core` (`core_rebalancer`) trades. `tactical`/intraday is a poor fit until a later data upgrade. Details live in `ARCHITECTURE.md` §2.2.
- High-level market state (`MarketOutlook`: tape, sector/industry tilts, watchlist) is owned by the `research_analyst`. Valuation claims need fundamentals. Details live in `ARCHITECTURE.md` §2.3–2.4.
- S2-02 reasoning uses a `Reasoner` protocol and deterministic `FakeReasoner`. Live LLM vendors stay deferred. After fund and workspace risk, the S2-04 autonomy router decides `pending_pm` vs auto-approve.
- Learning is three-layer with no fine-tuning: hard-coded archetype tools/math, user-tuned mandate/sliders, closed-loop `PMFeedback` + `ThesisJournal` memory.
- S2-03 retrieval is deterministic SQLite ranking scoped by `fund_id` / `agent_id`. Lessons are context only; a prior `REJECT` does not auto-veto a later ticket.
- Default autonomy is `tier_1_full_approval`. Per-desk `run_policy` is `session_only` or `always_on`. S2-04 scheduling is callable-only: `run_pre_market_cycle()` and `run_post_close_cycle()`. No background daemon yet.
- S2-04 tier-2 auto notional cap is `min(fund.max_notional_per_trade * 0.25, 2500)`. New tickers, larger notionals, and other limit-edge cases escalate to the blotter.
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

## S1-04 Implementation Notes
- Fund-level `evaluate_trade` / `evaluate_lifecycle` stay unchanged. Callers that share the paper account should use `evaluate_trade_workspace` / `evaluate_lifecycle_workspace`.
- The wrapper runs the fund gate first. A fund `Veto` short-circuits. A fund `Resize` is re-checked at the resized quantity, and the tighter workspace result wins.
- `HOLD` and `ADJUST_STOP` skip conflict and buying-power math after the fund check; they still verify workspace identity.
- Opposite-side conflicts and buying-power reservations include in-flight trade tickets, lifecycle `ADD` / `TRIM` / `CLOSE`, and supplied open orders. The ticket under evaluation is excluded by `ticket_id`. A sell open order that does not exceed the workspace long is treated as a protective exit.
- Account snapshots are caller-supplied. S1-04 does not call `BrokerAdapter`. Callers must not list the same reservation as both a ticket and an open order.
- `build_workspace_snapshot()` collects tickets across every fund for an `owner_id`. `SqliteStore.list_lifecycle_tickets()` was added for that assembly.
- Tests stay offline and use a mock account snapshot.

## S2-01 Implementation Notes
- `BrokerAdapter` lives in `src/execution/`. Callers pass `account_id` and `user_id` on every request. Agents never import the factory or read broker keys.
- `broker_from_env()` uses Alpaca Paper when both `ALPACA_API_KEY` and `ALPACA_API_SECRET` are set. If both are empty, it returns `MockBrokerAdapter`. One missing key raises `ExecutionConfigError`.
- Submit requires `client_order_id`. Resubmitting the same id returns the existing order.
- Trade entries can carry broker-side brackets (`stop_loss` + `take_profit`). `replace_stop()` updates a working stop for later `ADJUST_STOP`.
- `get_account_snapshot()` maps cash, buying power, and working orders into the S1-04 `AccountSnapshot`. Held bracket legs are omitted until they become working orders.
- The adapter does not re-run `RiskEngine` or workspace risk, write ledger `FILL` events, or mark tickets executed. Those stay with later pipeline and autonomy tickets.
- Tests stay offline with the mock adapter and an injected fake Alpaca client.

## S2-02 Implementation Notes
- `src/desks/base.py` runs one Analyst → AI PM → Risk Officer cycle. `run_desk_cycle()` dispatches `core_rebalancer` or `equities_swing` from the desk horizon.
- Desks receive injected `MarketDataProvider`, `Reasoner`, store, and `AccountSnapshot`. They never import broker keys, Alpaca, or Finnhub.
- `FakeReasoner` writes narrative only. Numeric claims must match tool citations or deterministic desk math.
- Tickets now require `decision_trace` and `dedup_key`. A matching key inside the 24-hour cooldown is skipped.
- `MarketOutlook` is persisted per `fund_id` / `agent_id`. Outlook proxies are `SPY`, `QQQ`, `IWM`, and sector ETFs. No valuation ratios.
- After workspace risk, the autonomy router may leave a ticket at `pending_pm` or mark it `approved`. Vetoes are stored as `rejected`. Desks still do not call `BrokerAdapter` or write `FILL` events.
- `equities_swing` research lookbacks are 365 days of daily bars, 90 days of news, and 365 days of earnings. Vendor calls stay fail-fast.
- Tests stay offline with mock market data, the fake reasoner, and a supplied account snapshot.

## S2-03 Implementation Notes
- `record_pm_action()` persists `PMFeedback` and moves a `pending_pm` ticket to `approved`, `rejected`, or `snoozed`. When the caller supplies a `BrokerAdapter`, account identity, and marks, approval resumes into `execute_order`.
- Live `ThesisJournal` rows stay the current thesis. Closed outcomes append to `closed_trade_reviews` so a later re-entry on the same ticker does not erase the lesson.
- `retrieve_lessons()` ranks same-ticker notes first, then recent rejects, resizes, and closed losses. Retrieval never crosses `fund_id` or `agent_id`.
- Desk research cites `feedback_memory` and `FakeReasoner` may quote retrieved lessons. Numeric claims still have to match citations.
- Tests stay offline and cover PM reject/resize, append-only closed reviews, scoped ranking, and a later desk cycle that cites prior feedback.

## S2-04 Implementation Notes
- Orchestration is an explicit Python state machine in `src/orchestration/`. There is no LangGraph dependency.
- `AgentDeskConfig.run_policy` defaults to `session_only`. `start_session()` / `end_session()` persist workspace session state. A missing session row is treated as open. `always_on` desks may still run callable cycles after `end_session()`.
- Default `tier_1_full_approval` leaves risk-passed tickets at `pending_pm`. `resume_ticket()` and `record_pm_action()` can continue into execute after approve/resize when the caller supplies the broker.
- Tier 2 auto-executes only held-ticker actions inside `min(fund.max_notional_per_trade * 0.25, 2500)`, plus routine `HOLD` / `ADJUST_STOP`. New tickers escalate.
- Tier 3 marks risk-passed tickets `approved` and may execute immediately. Kill-switch and a fresh fund/workspace risk pass still apply before submit.
- `execute_approved_ticket()` maps tickets onto `BrokerAdapter` with `client_order_id` derived from `ticket_id`. Filled orders append an idempotent `FILL`. Working orders stay `approved` until `sync_fills()`.
- Trade entries submit as limit orders with stop/take-profit brackets. `HOLD` writes no broker order. `ADJUST_STOP` calls `replace_stop()` when a working stop exists.
- A sell open order that does not exceed the workspace long is treated as a protective exit, so a later `ADD` is not vetoed by its own bracket stop.
- Scheduling is callable-only. There is no background daemon, FastAPI blotter, or UI exit modal in this ticket.
- Tests stay offline with `MockBrokerAdapter` and mock market data.

## S2-05 Implementation Notes
- `MarketDataArchive` lives beside the TTL cache under `data/market/archive/`. The cache catalog remains the freshness layer.
- Successful daily-bar, news, and earnings fetches merge into the archive. Requested windows return the union of live/cache rows and archived history.
- Daily bars merge by ticker/timeframe/timestamp. News merges by ticker plus URL, or ticker + headline + `published_at` when URL is empty. Earnings merge by ticker + `report_date`, and later fetches may fill actuals.
- Snapshots and intraday bars stay cache-only. Retention is indefinite for names that have been fetched. There is no full-market backfill.
- Research lookbacks are now 365 / 90 / 365 days. `core_rebalancer` still uses a 40-day bar window for 20-day inverse-vol.
- Vendor errors stay fail-fast. Tests stay offline with mock providers.

## Next Steps
1. **S2-06:** Add structured memory mechanics on top of the S2-03 V1 loop: contrastive episodes, PM Style Cards, grounded close reflections, and admission/staleness control. Keep `pgvector` retrieval deferred.
2. **S3-01 → S3-03:** Expose the Fund OS through FastAPI, then the five UI views, exit confirmation, and `pm_mode`.
3. Wire `snapshot_marks()` into risk/TWR callers when desks or the API need live marks.
4. Workspace buying-power checks can now read `BrokerAdapter.get_account_snapshot()` instead of a hand-built account snapshot.
5. Keep `MarketOutlook`, sector/industry views, watchlists, and any fundamentals adapter inside the `research_analyst`.

## Open Questions
- **Mark source for TWR and risk:** Prefer IEX snapshot last trade, delayed SIP daily close, or let the caller choose per use case?
- **S2-02 model routing:** Which LLM vendor and model IDs should V1 use for pitches vs routine `HOLD` checks? S2-02 ships the `Reasoner` protocol and fake only.
- **Vendor retries:** Should a later ticket add retry/backoff for Alpaca 200/min and Finnhub 60/min limits, or keep S1-03 fail-fast behavior?
- **Live smoke test:** Who will supply local Alpaca paper + Finnhub keys for an optional non-CI smoke test of the live adapters?
- **Fundamentals source:** Confirm whether Finnhub free Basic Financials (`/stock/metric`) is usable with our key. Prefer SEC EDGAR for as-reported statements either way.
- **MarketOutlook cadence:** Refresh post-close only, or also pre-open? Keep this open until the research agent and desk scheduling are designed.

## Deferred / Future Phases

### Phase 2+ (Infra & Memory)
- Migrate SQLite state/feedback store to Dockerized PostgreSQL + `pgvector` for semantic feedback retrieval and multi-user concurrency. S2-06 stays on deterministic SQLite ranking; `pgvector` is not part of that ticket.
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

### Sprint 1: Data, Risk Engine & Ledger Core
- [x] **S1-01:** Deterministic fund-level `RiskEngine` (`src/firm/risk_engine.py`) respecting `FundConfig` limits, the daily drawdown kill-switch, and pytest coverage.
- [x] **S1-02:** SQLite repository (`src/memory/store.py`) with `fund_id`/`owner_id` scoping for funds, agents, tickets, immutable `ledger_events`, derived positions, `thesis_journal`, and `pm_feedback`, plus ledger-derived cash/TWR calculation helpers.
- [x] **S1-03:** Swappable `MarketDataProvider` in `src/data/` (`get_bars()`, `get_snapshot()`, `get_news()`, `get_earnings()`). V1 sources: Alpaca Basic (historical OHLCV + IEX snapshots; SIP is 15-min delayed) and Finnhub free (company news + earnings dates). Local DuckDB/Parquet cache with staleness checks so agents share one fetch per cycle.
- [x] **S1-04:** Workspace-level risk check across funds sharing one Alpaca Paper account: block conflicting/wash orders on the same ticker and reject tickets that would exceed real buying power. Accept a supplied account snapshot (mock in tests). Pytest coverage on top of the fund-level `RiskEngine`.

### Sprint 0: Skeleton & Contracts
- [x] **S0-01:** Initialize `pyproject.toml` via `uv` (`fastapi`, `uvicorn`, `pydantic>=2`, `duckdb`, `pytest`, `ruff`), `src/` and `tests/` layout, `/health` endpoint.
- [x] **S0-02:** Core Pydantic v2 schemas in `src/schemas/`: `FundConfig`, `AutonomyTier`, `PMMode`, `AgentDeskConfig`, `AgentRole`, `ResearchMemo`, `TradeTicket`, `LifecycleTicket`, `RiskCheckResult`, `LedgerEvent`, `Position`, `ThesisJournal`, `PMFeedback` + validation tests.
