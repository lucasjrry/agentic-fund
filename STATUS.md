# Project Status — `agentic-fund`

**Phase:** V1 Foundation — First Desks, Execution & Autonomy
**Current Ticket:** `S2-01` (BrokerAdapter protocol and mock/Alpaca Paper adapter)
**Execution Mode:** Paper Trading (Mock / Alpaca Paper — no live keys)
**Product Model:** Multi-Fund, Multi-Agent OS (V1 single user, `owner_id` defaulted; `fund_id` on every object)

## Sprint Backlog (Vertical Slices)

### Sprint 2: First Desks, Execution & Autonomy
- [ ] **S2-01:** `BrokerAdapter` protocol (with `account_id` parameter for future multi-user support) + mock/Alpaca Paper adapter (`src/execution/alpaca_adapter.py`) with idempotency keys.
- [ ] **S2-02:** Base agent interfaces (`src/desks/base.py`) implementing the `Research Analyst` → `AI PM` → `Risk Officer` pipeline with structured Bull/Bear debate, plus first concrete fund desks (`core_rebalancer.py` and `equities_swing.py`).
- [ ] **S2-03:** Autonomy router & pause/resume checkpointing matching `tier_1_full_approval`, `tier_2_guardrailed_auto`, and `tier_3_full_autonomy`.

### Sprint 3: API & Blotter UI
- [ ] **S3-01:** FastAPI routes for Create/Manage Fund, Deposit/Withdraw (via `LedgerEvent`), Hire/Configure Agents, Ticket Approval/Rejection/Resize, Ledger/TWR analytics, and Positions/`ThesisJournal`.
- [ ] **S3-02:** Next.js/Tailwind frontend (`web/`) with views: Fund Selector / Create Fund Wizard, Blotter (Home), Fund Org Chart & Autonomy Settings, Ledger & Performance (TWR vs. Target), Positions & Thesis Journal.
- [ ] **S3-03:** Wire `pm_mode` (`apprentice` \| `standard` \| `veteran`) toggle across the Blotter and Fund views.

## Spec Decisions Locked for V1
- Top-level container is `FundConfig`.
- Multiple funds may share one Alpaca Paper account via virtual sub-ledgers.
- Cash, cost basis, and P&L are derived only from append-only `ledger_events`.
- FILL events carry `agent_id` and `side`; positions are derived on read, with no positions table.
- TWR and unrealized P&L use caller-supplied marks.
- Default autonomy is `tier_1_full_approval`.
- `pm_mode` is presentation-only over identical schemas.

## Deferred to Later Phases
- Upgrading `core_rebalancer` from simple inverse-vol/drift checks to Ledoit-Wolf shrinkage, HRP, and CVaR with domestic/global constraints (Phase 3).
- Adding an Options Hedging Desk (protective puts/collars) once the equity lifecycle loop is stable (Phase 3).
- Migrating local SQLite feedback store to Dockerized PostgreSQL + `pgvector` if needed (Phase 2+).
- True multi-user workspaces, per-user broker OAuth, and distinct Alpaca accounts per owner (post-V1; schema already carries `owner_id` / `account_id`).
- Reconciliation of virtual sub-ledgers against Alpaca Portfolio History (verification step after the ledger loop is stable).

## Completed Sprints

### Sprint 0: Skeleton & Contracts
- [x] **S0-01:** Initialize `pyproject.toml` via `uv` (`fastapi`, `uvicorn`, `pydantic>=2`, `duckdb`, `pytest`, `ruff`), `src/` and `tests/` layout, `/health` endpoint.
- [x] **S0-02:** Core Pydantic v2 schemas in `src/schemas/`: `FundConfig`, `AutonomyTier`, `PMMode`, `AgentDeskConfig`, `AgentRole`, `ResearchMemo`, `TradeTicket`, `LifecycleTicket`, `RiskCheckResult`, `LedgerEvent`, `Position`, `ThesisJournal`, `PMFeedback` + validation tests.

### Sprint 1: Risk Engine & Storage Core
- [x] **S1-01:** Deterministic `RiskEngine` (`src/firm/risk_engine.py`) respecting `FundConfig` limits, the daily drawdown kill-switch, and pytest coverage.
- [x] **S1-02:** SQLite repository (`src/memory/store.py`) with `fund_id`/`owner_id` scoping for funds, agents, tickets, immutable `ledger_events`, derived positions, `thesis_journal`, and `pm_feedback`, plus ledger-derived cash/TWR calculation helpers.
