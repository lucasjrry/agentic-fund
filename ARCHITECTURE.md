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
- On launch, the app supports **Create New Fund**: `name`, `logo_url` (or icon identifier), initial deposit amount, `target_return_pct`, strategy mandate/thesis, risk limits, `autonomy_tier`, and `pm_mode`.
- Multiple V1 funds may share one Alpaca Paper account. Isolation is via **virtual sub-ledgers** in SQLite/DuckDB so each fund's cash, positions, and returns stay independent.

### `FundConfig` (per fund)

- Identity: `fund_id`, `owner_id`, `name`, `logo_url` / icon identifier
- Mandate: strategy thesis, `target_return_pct`
- Risk limits: max gross/net exposure, max notional per trade/desk, daily drawdown kill-switch, allowed asset classes
- Governance: `autonomy_tier`, `pm_mode`

## 2. Configurable Agent Org Chart (Role × Specialty)

An agent's **Role** is where it sits in the pipeline. Its **Specialty** is what it knows and trades. These are separate fields on `AgentDeskConfig`.

### Roles (`AgentRole`)

1. **`research_analyst`** — Pulls tool-grounded data (market bars, technicals, news, filings, macro) and emits a structured `ResearchMemo`. The memo must include Bull and Bear analysis plus invalidation criteria.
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
- Concrete V1 desks: `core_rebalancer.py`, `equities_swing.py`

## 3. Decision Pipeline & Ticket Loops

Pipeline order: **Research Analyst → AI PM → Risk Officer / RiskEngine → autonomy checkpoint → execution (when allowed)**.

- **Pitch Queue (Entry):** Analysts emit `ResearchMemo`s. The AI PM proposes new trades via `TradeTicket` (ticker, side, size, target entry, stop-loss, take-profit, horizon, thesis, bull/bear/invalidation, portfolio impact, confidence, cited tool outputs, risk checks).
  - PM actions: `APPROVE`, `RESIZE_AND_APPROVE`, `SNOOZE`, `REJECT` (optional note logged to `PMFeedback`).
- **Position Review Queue (Lifecycle):** Open positions belong to their owning agent/fund and carry a `ThesisJournal`. Scheduled reviews compare live price/news against the original entry thesis and emit `LifecycleTicket` actions: `HOLD` (silent log), `TRIM`, `ADD`, `ADJUST_STOP`, or `CLOSE`.

Orchestration is a stateful pause/resume graph (LangGraph or an equivalent explicit state machine). Human approval is a checkpoint **before** `execute_order`.

## 4. Configurable Autonomy Spectrum

Each `FundConfig` carries an `autonomy_tier`:

| Tier | Behavior |
| --- | --- |
| `tier_1_full_approval` (default) | Every `TradeTicket` and `LifecycleTicket` pauses at the PM Blotter. Nothing executes without an explicit human click. |
| `tier_2_guardrailed_auto` | Small/low-risk trades and routine `HOLD` / `ADJUST_STOP` actions auto-execute within pre-set deterministic caps. Large positions, new tickers, and limit edge cases escalate to the PM Blotter. |
| `tier_3_full_autonomy` | Once Analyst → AI PM → deterministic `RiskEngine` all pass, orders route straight to `execution/` and log to the ledger for post-trade review. |

Autonomy never bypasses the RiskEngine, kill-switch, paper-only default, or append-only ledger.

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
4. **Closed-Loop Memory.** Store closed-trade outcomes and human `PMFeedback` (rejections, resizes, reasons) scoped to `fund_id` / `agent_id`, and retrieve relevant past lessons on future runs.

## 7. Skill-Level Presentation Layer (`pm_mode`)

`pm_mode` is a pure presentation layer over identical underlying schemas:

- `apprentice`: plain-English thesis breakdown, metric explanations, bull/bear/invalidation, inline glossary, sanity-check prompts, ex-post debriefs.
- `standard`: concise thesis + risk metrics with an expandable deep-dive.
- `veteran`: compact institutional blotter layout.

## 8. Execution & Safety Boundary

- Agents never hold broker credentials or call execution APIs. All orders go through `execution/BrokerAdapter`.
- The `BrokerAdapter` protocol includes `account_id` / `user_id` for future multi-user OAuth / Broker API extensibility.
- Every ticket must pass the deterministic `RiskEngine` before reaching the blotter or `execution/`.
- Never execute LLM-generated Python at runtime.
- Paper-first: Alpaca Paper API default, idempotency keys required, kill-switch enforced.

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
│   ├── firm/                      # RiskEngine, exposure aggregator, kill-switch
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

1. Fund Selector / Create Fund Wizard
2. Blotter (Home)
3. Fund Org Chart & Autonomy Settings
4. Ledger & Performance (TWR vs. Target)
5. Positions & Thesis Journal
