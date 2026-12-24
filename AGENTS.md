# Agent Operating Rules — Multi-Fund, Multi-Agent OS

This repository is a **paper-first, multi-fund operating system**. One human operator (V1) can create multiple funds. Each fund has its own capital ledger, agent org chart, positions, thesis journal, and HITL decision pipeline. Agents research and propose; they never move money.

Read `ARCHITECTURE.md` for the system model and `STATUS.md` for the current sprint ticket. Do not start feature work that is not the current ticket.

## Non-Negotiable Guardrails

1. **No broker credentials in agent code.** Agents never hold API keys and never call execution APIs. All orders go through `execution/BrokerAdapter`. The protocol includes `account_id` / `user_id` so later multi-user OAuth and broker-API work does not require a rewrite.
2. **Deterministic RiskEngine gate.** Every `TradeTicket` and `LifecycleTicket` must pass `src/firm/risk_engine.py` before it can reach the PM Blotter or `execution/`. LLM output is never a substitute for this check.
3. **No runtime LLM code execution.** Never `eval`, `exec`, or otherwise run LLM-generated Python (or other executable code) at runtime.
4. **Paper-first.** Default broker is the Alpaca Paper API. Every order carries an idempotency key. The kill-switch is always enforced. Live keys are out of scope for V1.
5. **Append-only ledger.** Never mutate a fund's cash balance or position size as a stored float. Cash, cost basis, and realized/unrealized P&L are always derived from immutable `ledger_events` (`DEPOSIT`, `WITHDRAWAL`, `FILL`, `FEE`, `DIVIDEND`).

## Identity & Scoping

- Top-level container is `FundConfig`.
- Hierarchy: `Workspace (owner_id, defaulted for the single V1 user)` → `Fund (fund_id)` → `{Org Chart / Agents, Capital Ledger, Positions & ThesisJournal, Decision Pipeline}`.
- Every database table and domain object carries `fund_id` and `owner_id` (V1 default). Do not introduce unscoped global state.
- In V1, multiple funds may share one Alpaca Paper account. Isolation is via virtual sub-ledgers in SQLite/DuckDB: each fund's cash, positions, and returns are tracked independently.

## Agent Intelligence Principles

Agents must behave as grounded decision-makers, not thin LLM wrappers.

1. **Tool-First, Grounded Reasoning.** Agents never guess prices, ratios, or volatility from training memory. Every numeric claim in a `ResearchMemo` or `TradeTicket` must cite deterministic tool output (market bars, technicals, news, filings, macro, or local ledger/position math).
2. **Structured Debate (Bull vs. Bear).** Before an AI PM pitches a trade, Bull and Bear analyst perspectives must be generated and reconciled, with explicit invalidation criteria. A `ResearchMemo` without both sides is incomplete.
3. **Model Routing.** Reserve stronger reasoning models for trade pitches, thesis synthesis, and post-mortems. Use faster/cheaper models for routine `HOLD` checks and news triage.
4. **Closed-Loop Memory.** Store closed-trade outcomes and human `PMFeedback` (rejections, resizes, reasons) scoped to `fund_id` / `agent_id`. Retrieve relevant past lessons on future runs.

## Roles vs. Specialties

Keep **Role** (pipeline seat) separate from **Specialty** (what the agent knows and trades).

| Role | Responsibility |
| --- | --- |
| `research_analyst` | Pull tool-grounded data and emit a structured `ResearchMemo` with Bull and Bear analysis. |
| `portfolio_manager` | Synthesize memos, current holdings, and `target_return_pct` into sizing, entries, and lifecycle actions (`TradeTicket` / `LifecycleTicket`). |
| `risk_officer` | Evaluate proposals against deterministic limits plus correlation/tail-risk concentration. Emit `RiskCheckResult` (`Approve` / `Veto` / `Resize`) with a plain-English explanation. |

Specialty knobs live on `AgentDeskConfig`: product/asset category, strategy style, holding horizon (`tactical` \| `swing` \| `core`), risk appetite (`1-5`), virtual sub-book budget (`%` of fund capital), and free-text mandate.

## Autonomy & Human Checkpoints

Each `FundConfig.autonomy_tier` controls execution:

- `tier_1_full_approval` (default): every ticket pauses at the PM Blotter. Nothing executes without an explicit human click.
- `tier_2_guardrailed_auto`: small/low-risk trades and routine `HOLD` / `ADJUST_STOP` actions may auto-execute inside pre-set deterministic caps. Large positions, new tickers, and limit edge cases escalate to the blotter.
- `tier_3_full_autonomy`: after Analyst → AI PM → deterministic `RiskEngine` all pass, orders route to `execution/` and log to the ledger for post-trade review.

Orchestration must remain a stateful pause/resume graph (LangGraph or an equivalent explicit state machine). Human approval is a checkpoint **before** `execute_order`. Even in `tier_3_full_autonomy`, the RiskEngine gate and kill-switch still apply.

## Presentation Layer (`pm_mode`)

`pm_mode` (`apprentice` \| `standard` \| `veteran`) is a pure presentation layer over identical schemas. Do not fork ticket or memo shapes per mode.

- `apprentice`: plain-English thesis breakdown, metric explanations, bull/bear/invalidation, inline glossary, sanity-check prompts, ex-post debriefs.
- `standard`: concise thesis + risk metrics with expandable deep-dive.
- `veteran`: compact institutional blotter layout.

## Implementation Constraints

- Python project is `uv`-managed. Schemas are Pydantic v2 in `src/schemas/`.
- Persistence is SQLite for the operational store and DuckDB for analytics. Ledger math lives in `src/memory/`, not in UI or agent prompts.
- Track Time-Weighted Return (TWR) alongside Total P&L and progress toward `target_return_pct` so mid-stream deposits and withdrawals do not distort return percentages.
- Reconciliation against Alpaca Portfolio History is a later verification step; do not block V1 slices on it.
- Sprint tracking lives in `STATUS.md`.
- Do not write application code until the current `STATUS.md` ticket is in progress. The next coding ticket after spec review is `S0-01`.
