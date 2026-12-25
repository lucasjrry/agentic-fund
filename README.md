# agentic-fund

A multi-fund, human-in-the-loop AI trading platform where the operator acts as PM over configurable agent org charts. Agents research and propose; they never move money.

## Core Concepts

- **Multi-fund hierarchy.** `Workspace` → `Fund` → org chart, capital ledger, positions and thesis journal, and decision pipeline. Every object is scoped by `fund_id` and `owner_id`. V1 is single-user; funds may share one Alpaca Paper account and stay isolated via virtual sub-ledgers.
- **Roles × specialties.** Pipeline seats (`research_analyst`, `portfolio_manager`, `risk_officer`) are separate from desk specialties (asset category, strategy style, holding horizon, risk appetite, sub-book budget, mandate).
- **V1 trade universe.** Current data supports US-listed equities and ETFs. Planned desks are `core_rebalancer` (`core`) and `equities_swing` (`swing`). See `ARCHITECTURE.md` §2.2.
- **Market outlook.** The `research_analyst` should retain a high-level market state and brief the PM. Fundamentals, when added, should come from official sources such as SEC EDGAR. See `ARCHITECTURE.md` §2.3–2.4.
- **Autonomy tiers 1–3.** `tier_1_full_approval` (default) pauses every ticket at the PM Blotter. `tier_2_guardrailed_auto` may auto-execute small, low-risk, and routine actions inside deterministic caps. `tier_3_full_autonomy` routes passed tickets to execution. RiskEngine, kill-switch, and paper-only defaults still apply.
- **Append-only ledger and TWR.** Cash, cost basis, and P&L are derived from immutable `ledger_events` (`DEPOSIT`, `WITHDRAWAL`, `FILL`, `FEE`, `DIVIDEND`). Time-weighted return is tracked with total P&L and progress toward `target_return_pct`.
- **`pm_mode`.** Presentation only: `apprentice` | `standard` | `veteran`. Ticket and memo schemas stay the same.

## Architecture & Guardrails

- Tool-grounded reasoning: numeric claims in memos and tickets must cite deterministic tool output.
- Structured Bull vs. Bear debate with explicit invalidation criteria before an AI PM pitches a trade.
- Deterministic `RiskEngine` gate on every `TradeTicket` and `LifecycleTicket`. LLM output does not replace this check.
- Agents never hold broker credentials or call execution APIs. Orders go through `execution/BrokerAdapter`.
- Paper-first execution via the Alpaca Paper API. Idempotency keys, kill-switch, and no live keys in V1.
- No runtime execution of LLM-generated code.

See `ARCHITECTURE.md` for the system model and `AGENTS.md` for operating rules.

## Tech Stack

| Layer | Tools |
| --- | --- |
| Language & tooling | Python 3.11+, `uv`, `ruff`, `pytest` |
| API & schemas | FastAPI, Pydantic v2 |
| Persistence | SQLite (operational), DuckDB / Parquet (analytics) |
| Broker | Alpaca Paper API |
| Frontend | Next.js, React, TypeScript, Tailwind |

## Project Status & Roadmap

V1 Foundation. Paper trading only.

Current ticket, sprint backlog, locked V1 decisions, and deferred work live in [`STATUS.md`](STATUS.md). Shared Pydantic contracts live in `src/schemas/`.

## Getting Started

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
uv run ruff check .
uv run pytest
uv run uvicorn src.api.main:app --reload
```

Then open `GET /health`. It returns `{"status":"ok","service":"agentic-fund"}`.

Market-data tests run offline with the mock provider. Live Alpaca Basic + Finnhub fetches need the keys in [`.env.example`](.env.example). Copy that file to `.env` for local use; never commit secrets. Agents still never hold broker keys or call execution APIs.

Paper execution goes through `src/execution/BrokerAdapter`. If both Alpaca keys are empty, local runs use the mock paper adapter. Live trading is disabled by default. V1 uses Alpaca Paper or the mock adapter. Do not configure live broker keys.
