from enum import StrEnum
from uuid import UUID

from pydantic import Field

from src.schemas.common import OwnerId, SchemaModel


class CheckpointState(StrEnum):
    PAUSED_FOR_PM = "paused_for_pm"
    READY_TO_EXECUTE = "ready_to_execute"
    SUBMITTED = "submitted"
    FILLED = "filled"
    FAILED = "failed"


class TicketCheckpoint(SchemaModel):
    ticket_id: UUID
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    state: CheckpointState
    client_order_id: str | None = None
    broker_order_id: str | None = None
    detail: str = Field(min_length=1)
