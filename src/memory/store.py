from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from src.memory.errors import FundNotFoundError, LedgerError, ScopeError, StoreError
from src.memory.ledger import cash_balance, derive_positions, replay_ledger
from src.schemas.desk import AgentDeskConfig
from src.schemas.fund import FundConfig
from src.schemas.ledger import LedgerEvent, LedgerEventType
from src.schemas.outlook import MarketOutlook
from src.schemas.portfolio import ClosedTradeReview, PMFeedback, Position, ThesisJournal
from src.schemas.research import ResearchMemo
from src.schemas.tickets import LifecycleTicket, TradeTicket

_SCHEMA = """
CREATE TABLE IF NOT EXISTS funds (
    fund_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_memos (
    memo_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trade_tickets (
    ticket_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lifecycle_tickets (
    ticket_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ledger_events (
    event_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    idempotency_key TEXT,
    payload TEXT NOT NULL,
    UNIQUE (fund_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS thesis_journal (
    journal_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (fund_id, agent_id, ticker)
);

CREATE TABLE IF NOT EXISTS pm_feedback (
    feedback_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS closed_trade_reviews (
    review_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    closed_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS closed_trade_reviews_no_update
BEFORE UPDATE ON closed_trade_reviews
BEGIN
    SELECT RAISE(ABORT, 'closed_trade_reviews is append-only');
END;

CREATE TRIGGER IF NOT EXISTS closed_trade_reviews_no_delete
BEFORE DELETE ON closed_trade_reviews
BEGIN
    SELECT RAISE(ABORT, 'closed_trade_reviews is append-only');
END;

CREATE TABLE IF NOT EXISTS market_outlooks (
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (fund_id, agent_id)
);

CREATE TABLE IF NOT EXISTS workspace_sessions (
    owner_id TEXT PRIMARY KEY,
    is_open INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS orchestration_checkpoints (
    ticket_id TEXT PRIMARY KEY,
    fund_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS ledger_events_no_update
BEFORE UPDATE ON ledger_events
BEGIN
    SELECT RAISE(ABORT, 'ledger_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS ledger_events_no_delete
BEFORE DELETE ON ledger_events
BEGIN
    SELECT RAISE(ABORT, 'ledger_events is append-only');
END;
"""


class SqliteStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def create_fund(
        self,
        fund: FundConfig,
        initial_deposit: Decimal,
        *,
        idempotency_key: str | None = None,
    ) -> LedgerEvent:
        if initial_deposit <= 0:
            raise LedgerError("initial deposit must be positive")
        if self._fund_row(fund.fund_id) is not None:
            raise LedgerError(f"fund {fund.fund_id} already exists")

        deposit = LedgerEvent(
            fund_id=fund.fund_id,
            owner_id=fund.owner_id,
            event_type=LedgerEventType.DEPOSIT,
            cash_amount=initial_deposit,
            idempotency_key=idempotency_key or f"fund-open-{fund.fund_id}",
        )
        with self._conn:
            self._conn.execute(
                "INSERT INTO funds (fund_id, owner_id, payload) VALUES (?, ?, ?)",
                (str(fund.fund_id), fund.owner_id, _dump(fund)),
            )
            self._insert_ledger_event(deposit)
        return deposit

    def get_fund(self, fund_id: UUID, owner_id: str) -> FundConfig | None:
        row = self._require_fund_scope(fund_id, owner_id, missing_ok=True)
        if row is None:
            return None
        return FundConfig.model_validate_json(row["payload"])

    def list_funds(self, owner_id: str) -> list[FundConfig]:
        rows = self._conn.execute(
            "SELECT payload FROM funds WHERE owner_id = ? ORDER BY fund_id",
            (owner_id,),
        ).fetchall()
        return [FundConfig.model_validate_json(row["payload"]) for row in rows]

    def update_fund(self, fund: FundConfig) -> FundConfig:
        self._require_fund_scope(fund.fund_id, fund.owner_id)
        with self._conn:
            self._conn.execute(
                "UPDATE funds SET payload = ? WHERE fund_id = ? AND owner_id = ?",
                (_dump(fund), str(fund.fund_id), fund.owner_id),
            )
        return fund

    def save_agent(self, desk: AgentDeskConfig) -> AgentDeskConfig:
        self._require_matching_fund(desk.fund_id, desk.owner_id)
        existing = self._conn.execute(
            "SELECT fund_id, owner_id FROM agents WHERE agent_id = ?",
            (str(desk.agent_id),),
        ).fetchone()
        if existing is not None and (
            existing["fund_id"] != str(desk.fund_id) or existing["owner_id"] != desk.owner_id
        ):
            raise ScopeError("agent_id is already bound to another fund")
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO agents (agent_id, fund_id, owner_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    fund_id = excluded.fund_id,
                    owner_id = excluded.owner_id,
                    payload = excluded.payload
                """,
                (str(desk.agent_id), str(desk.fund_id), desk.owner_id, _dump(desk)),
            )
        return desk

    def get_agent(self, fund_id: UUID, owner_id: str, agent_id: UUID) -> AgentDeskConfig | None:
        self._require_fund_scope(fund_id, owner_id)
        row = self._conn.execute(
            """
            SELECT payload FROM agents
            WHERE agent_id = ? AND fund_id = ? AND owner_id = ?
            """,
            (str(agent_id), str(fund_id), owner_id),
        ).fetchone()
        if row is None:
            return None
        return AgentDeskConfig.model_validate_json(row["payload"])

    def list_agents(self, fund_id: UUID, owner_id: str) -> list[AgentDeskConfig]:
        self._require_fund_scope(fund_id, owner_id)
        rows = self._conn.execute(
            "SELECT payload FROM agents WHERE fund_id = ? AND owner_id = ? ORDER BY agent_id",
            (str(fund_id), owner_id),
        ).fetchall()
        return [AgentDeskConfig.model_validate_json(row["payload"]) for row in rows]

    def save_memo(self, memo: ResearchMemo) -> ResearchMemo:
        self._require_matching_fund(memo.fund_id, memo.owner_id)
        self._require_agent(memo.fund_id, memo.owner_id, memo.agent_id)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO research_memos (memo_id, fund_id, owner_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(memo_id) DO UPDATE SET payload = excluded.payload
                """,
                (str(memo.memo_id), str(memo.fund_id), memo.owner_id, _dump(memo)),
            )
        return memo

    def get_memo(self, fund_id: UUID, owner_id: str, memo_id: UUID) -> ResearchMemo | None:
        return self._get_scoped_payload(
            "research_memos",
            "memo_id",
            memo_id,
            fund_id,
            owner_id,
            ResearchMemo,
        )

    def save_trade_ticket(self, ticket: TradeTicket) -> TradeTicket:
        self._require_matching_fund(ticket.fund_id, ticket.owner_id)
        self._require_agent(ticket.fund_id, ticket.owner_id, ticket.agent_id)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO trade_tickets (ticket_id, fund_id, owner_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ticket_id) DO UPDATE SET payload = excluded.payload
                """,
                (str(ticket.ticket_id), str(ticket.fund_id), ticket.owner_id, _dump(ticket)),
            )
        return ticket

    def get_trade_ticket(self, fund_id: UUID, owner_id: str, ticket_id: UUID) -> TradeTicket | None:
        return self._get_scoped_payload(
            "trade_tickets",
            "ticket_id",
            ticket_id,
            fund_id,
            owner_id,
            TradeTicket,
        )

    def list_trade_tickets(self, fund_id: UUID, owner_id: str) -> list[TradeTicket]:
        return self._list_scoped_payloads(
            "trade_tickets", fund_id, owner_id, TradeTicket, "ticket_id"
        )

    def save_lifecycle_ticket(self, ticket: LifecycleTicket) -> LifecycleTicket:
        self._require_matching_fund(ticket.fund_id, ticket.owner_id)
        self._require_agent(ticket.fund_id, ticket.owner_id, ticket.agent_id)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO lifecycle_tickets (ticket_id, fund_id, owner_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ticket_id) DO UPDATE SET payload = excluded.payload
                """,
                (str(ticket.ticket_id), str(ticket.fund_id), ticket.owner_id, _dump(ticket)),
            )
        return ticket

    def get_lifecycle_ticket(
        self, fund_id: UUID, owner_id: str, ticket_id: UUID
    ) -> LifecycleTicket | None:
        return self._get_scoped_payload(
            "lifecycle_tickets",
            "ticket_id",
            ticket_id,
            fund_id,
            owner_id,
            LifecycleTicket,
        )

    def list_lifecycle_tickets(self, fund_id: UUID, owner_id: str) -> list[LifecycleTicket]:
        return self._list_scoped_payloads(
            "lifecycle_tickets", fund_id, owner_id, LifecycleTicket, "ticket_id"
        )

    def append_ledger_event(self, event: LedgerEvent) -> LedgerEvent:
        self._require_matching_fund(event.fund_id, event.owner_id)
        if event.event_type == LedgerEventType.FILL:
            assert event.agent_id is not None
            self._require_agent(event.fund_id, event.owner_id, event.agent_id)

        if event.idempotency_key is not None:
            existing = self._event_by_idempotency(event.fund_id, event.idempotency_key)
            if existing is not None:
                return existing

        current = self.list_ledger_events(event.fund_id, event.owner_id)
        replay_ledger(
            [*current, event],
            fund_id=event.fund_id,
            owner_id=event.owner_id,
        )
        with self._conn:
            self._insert_ledger_event(event)
        return event

    def list_ledger_events(self, fund_id: UUID, owner_id: str) -> list[LedgerEvent]:
        self._require_fund_scope(fund_id, owner_id)
        rows = self._conn.execute(
            """
            SELECT payload FROM ledger_events
            WHERE fund_id = ? AND owner_id = ?
            ORDER BY occurred_at, rowid
            """,
            (str(fund_id), owner_id),
        ).fetchall()
        return [LedgerEvent.model_validate_json(row["payload"]) for row in rows]

    def cash_balance(self, fund_id: UUID, owner_id: str) -> Decimal:
        return cash_balance(self.list_ledger_events(fund_id, owner_id))

    def positions(
        self,
        fund_id: UUID,
        owner_id: str,
        *,
        marks: Mapping[str, Decimal] | None = None,
    ) -> list[Position]:
        return derive_positions(
            self.list_ledger_events(fund_id, owner_id),
            fund_id=fund_id,
            owner_id=owner_id,
            marks=marks,
        )

    def save_thesis_journal(self, journal: ThesisJournal) -> ThesisJournal:
        self._require_matching_fund(journal.fund_id, journal.owner_id)
        self._require_agent(journal.fund_id, journal.owner_id, journal.agent_id)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO thesis_journal (
                    journal_id, fund_id, owner_id, agent_id, ticker, payload
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(fund_id, agent_id, ticker) DO UPDATE SET
                    journal_id = excluded.journal_id,
                    owner_id = excluded.owner_id,
                    payload = excluded.payload
                """,
                (
                    str(journal.journal_id),
                    str(journal.fund_id),
                    journal.owner_id,
                    str(journal.agent_id),
                    journal.ticker,
                    _dump(journal),
                ),
            )
        return journal

    def get_thesis_journal(
        self,
        fund_id: UUID,
        owner_id: str,
        agent_id: UUID,
        ticker: str,
    ) -> ThesisJournal | None:
        self._require_fund_scope(fund_id, owner_id)
        row = self._conn.execute(
            """
            SELECT payload FROM thesis_journal
            WHERE fund_id = ? AND owner_id = ? AND agent_id = ? AND ticker = ?
            """,
            (str(fund_id), owner_id, str(agent_id), ticker),
        ).fetchone()
        if row is None:
            return None
        return ThesisJournal.model_validate_json(row["payload"])

    def list_thesis_journals(
        self,
        fund_id: UUID,
        owner_id: str,
        agent_id: UUID,
    ) -> list[ThesisJournal]:
        self._require_fund_scope(fund_id, owner_id)
        self._require_agent(fund_id, owner_id, agent_id)
        rows = self._conn.execute(
            """
            SELECT payload FROM thesis_journal
            WHERE fund_id = ? AND owner_id = ? AND agent_id = ?
            ORDER BY ticker
            """,
            (str(fund_id), owner_id, str(agent_id)),
        ).fetchall()
        return [ThesisJournal.model_validate_json(row["payload"]) for row in rows]

    def save_pm_feedback(self, feedback: PMFeedback) -> PMFeedback:
        self._require_matching_fund(feedback.fund_id, feedback.owner_id)
        self._require_agent(feedback.fund_id, feedback.owner_id, feedback.agent_id)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO pm_feedback (feedback_id, fund_id, owner_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(feedback_id) DO UPDATE SET payload = excluded.payload
                """,
                (
                    str(feedback.feedback_id),
                    str(feedback.fund_id),
                    feedback.owner_id,
                    _dump(feedback),
                ),
            )
        return feedback

    def list_pm_feedback(self, fund_id: UUID, owner_id: str) -> list[PMFeedback]:
        return self._list_scoped_payloads(
            "pm_feedback", fund_id, owner_id, PMFeedback, "feedback_id"
        )

    def list_pm_feedback_for_agent(
        self,
        fund_id: UUID,
        owner_id: str,
        agent_id: UUID,
    ) -> list[PMFeedback]:
        return [
            item for item in self.list_pm_feedback(fund_id, owner_id) if item.agent_id == agent_id
        ]

    def save_closed_trade_review(self, review: ClosedTradeReview) -> ClosedTradeReview:
        self._require_matching_fund(review.fund_id, review.owner_id)
        self._require_agent(review.fund_id, review.owner_id, review.agent_id)
        try:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO closed_trade_reviews (
                        review_id, fund_id, owner_id, agent_id, ticker, closed_at, payload
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(review.review_id),
                        str(review.fund_id),
                        review.owner_id,
                        str(review.agent_id),
                        review.ticker,
                        review.closed_at.isoformat(),
                        _dump(review),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreError("closed trade review could not be appended") from exc
        return review

    def list_closed_trade_reviews(
        self,
        fund_id: UUID,
        owner_id: str,
        agent_id: UUID,
        ticker: str | None = None,
    ) -> list[ClosedTradeReview]:
        self._require_fund_scope(fund_id, owner_id)
        self._require_agent(fund_id, owner_id, agent_id)
        if ticker is None:
            rows = self._conn.execute(
                """
                SELECT payload FROM closed_trade_reviews
                WHERE fund_id = ? AND owner_id = ? AND agent_id = ?
                ORDER BY closed_at, review_id
                """,
                (str(fund_id), owner_id, str(agent_id)),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT payload FROM closed_trade_reviews
                WHERE fund_id = ? AND owner_id = ? AND agent_id = ? AND ticker = ?
                ORDER BY closed_at, review_id
                """,
                (str(fund_id), owner_id, str(agent_id), ticker.strip().upper()),
            ).fetchall()
        return [ClosedTradeReview.model_validate_json(row["payload"]) for row in rows]

    def save_market_outlook(self, outlook: MarketOutlook) -> MarketOutlook:
        self._require_matching_fund(outlook.fund_id, outlook.owner_id)
        self._require_agent(outlook.fund_id, outlook.owner_id, outlook.agent_id)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO market_outlooks (fund_id, owner_id, agent_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(fund_id, agent_id) DO UPDATE SET
                    owner_id = excluded.owner_id,
                    payload = excluded.payload
                """,
                (
                    str(outlook.fund_id),
                    outlook.owner_id,
                    str(outlook.agent_id),
                    _dump(outlook),
                ),
            )
        return outlook

    def get_market_outlook(
        self,
        fund_id: UUID,
        owner_id: str,
        agent_id: UUID,
    ) -> MarketOutlook | None:
        self._require_fund_scope(fund_id, owner_id)
        row = self._conn.execute(
            """
            SELECT payload FROM market_outlooks
            WHERE fund_id = ? AND owner_id = ? AND agent_id = ?
            """,
            (str(fund_id), owner_id, str(agent_id)),
        ).fetchone()
        if row is None:
            return None
        return MarketOutlook.model_validate_json(row["payload"])

    def set_session_open(self, owner_id: str, is_open: bool) -> bool:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO workspace_sessions (owner_id, is_open)
                VALUES (?, ?)
                ON CONFLICT(owner_id) DO UPDATE SET is_open = excluded.is_open
                """,
                (owner_id, 1 if is_open else 0),
            )
        return is_open

    def is_session_open(self, owner_id: str) -> bool:
        row = self._conn.execute(
            "SELECT is_open FROM workspace_sessions WHERE owner_id = ?",
            (owner_id,),
        ).fetchone()
        if row is None:
            return True
        return bool(row["is_open"])

    def save_checkpoint(self, checkpoint: object) -> object:
        payload = checkpoint.model_dump(mode="json")  # type: ignore[attr-defined]
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO orchestration_checkpoints (ticket_id, fund_id, owner_id, payload)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ticket_id) DO UPDATE SET
                    fund_id = excluded.fund_id,
                    owner_id = excluded.owner_id,
                    payload = excluded.payload
                """,
                (
                    str(payload["ticket_id"]),
                    str(payload["fund_id"]),
                    payload["owner_id"],
                    json.dumps(payload),
                ),
            )
        return checkpoint

    def get_checkpoint(self, ticket_id: UUID, fund_id: UUID, owner_id: str):
        from src.orchestration.models import TicketCheckpoint

        self._require_fund_scope(fund_id, owner_id)
        row = self._conn.execute(
            """
            SELECT payload FROM orchestration_checkpoints
            WHERE ticket_id = ? AND fund_id = ? AND owner_id = ?
            """,
            (str(ticket_id), str(fund_id), owner_id),
        ).fetchone()
        if row is None:
            return None
        return TicketCheckpoint.model_validate_json(row["payload"])

    def list_checkpoints(self, fund_id: UUID, owner_id: str):
        from src.orchestration.models import TicketCheckpoint

        self._require_fund_scope(fund_id, owner_id)
        rows = self._conn.execute(
            """
            SELECT payload FROM orchestration_checkpoints
            WHERE fund_id = ? AND owner_id = ?
            ORDER BY ticket_id
            """,
            (str(fund_id), owner_id),
        ).fetchall()
        return [TicketCheckpoint.model_validate_json(row["payload"]) for row in rows]

    def _insert_ledger_event(self, event: LedgerEvent) -> None:
        try:
            self._conn.execute(
                """
                INSERT INTO ledger_events (
                    event_id, fund_id, owner_id, occurred_at, idempotency_key, payload
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event.event_id),
                    str(event.fund_id),
                    event.owner_id,
                    event.occurred_at.isoformat(),
                    event.idempotency_key,
                    _dump(event),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise LedgerError("ledger event could not be appended") from exc

    def _event_by_idempotency(self, fund_id: UUID, idempotency_key: str) -> LedgerEvent | None:
        row = self._conn.execute(
            """
            SELECT payload FROM ledger_events
            WHERE fund_id = ? AND idempotency_key = ?
            """,
            (str(fund_id), idempotency_key),
        ).fetchone()
        if row is None:
            return None
        return LedgerEvent.model_validate_json(row["payload"])

    def _require_matching_fund(self, fund_id: UUID, owner_id: str) -> FundConfig:
        fund = self.get_fund(fund_id, owner_id)
        if fund is None:
            raise FundNotFoundError(f"fund {fund_id} was not found")
        return fund

    def _require_agent(self, fund_id: UUID, owner_id: str, agent_id: UUID) -> AgentDeskConfig:
        desk = self.get_agent(fund_id, owner_id, agent_id)
        if desk is None:
            raise ScopeError(f"agent {agent_id} does not belong to fund {fund_id}")
        return desk

    def _require_fund_scope(
        self,
        fund_id: UUID,
        owner_id: str,
        *,
        missing_ok: bool = False,
    ) -> sqlite3.Row | None:
        row = self._fund_row(fund_id)
        if row is None:
            if missing_ok:
                return None
            raise FundNotFoundError(f"fund {fund_id} was not found")
        if row["owner_id"] != owner_id:
            raise ScopeError("owner_id does not match the stored fund")
        return row

    def _fund_row(self, fund_id: UUID) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT fund_id, owner_id, payload FROM funds WHERE fund_id = ?",
            (str(fund_id),),
        ).fetchone()

    def _get_scoped_payload(
        self,
        table: str,
        id_column: str,
        object_id: UUID,
        fund_id: UUID,
        owner_id: str,
        model: type,
    ):
        self._require_fund_scope(fund_id, owner_id)
        row = self._conn.execute(
            f"""
            SELECT payload FROM {table}
            WHERE {id_column} = ? AND fund_id = ? AND owner_id = ?
            """,
            (str(object_id), str(fund_id), owner_id),
        ).fetchone()
        if row is None:
            return None
        return model.model_validate_json(row["payload"])

    def _list_scoped_payloads(
        self,
        table: str,
        fund_id: UUID,
        owner_id: str,
        model: type,
        order_column: str,
    ) -> list:
        self._require_fund_scope(fund_id, owner_id)
        rows = self._conn.execute(
            f"""
            SELECT payload FROM {table}
            WHERE fund_id = ? AND owner_id = ?
            ORDER BY {order_column}
            """,
            (str(fund_id), owner_id),
        ).fetchall()
        return [model.model_validate_json(row["payload"]) for row in rows]


def _dump(model: object) -> str:
    payload = model.model_dump(mode="json")  # type: ignore[attr-defined]
    return json.dumps(payload)
