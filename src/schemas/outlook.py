from enum import StrEnum
from uuid import UUID

from pydantic import Field, field_validator

from src.schemas.common import AwareDatetime, OwnerId, SchemaModel, new_id, utc_now
from src.schemas.research import ToolCitation


class TapeState(StrEnum):
    CONSTRUCTIVE = "constructive"
    MIXED = "mixed"
    DEFENSIVE = "defensive"


class MarketOutlook(SchemaModel):
    """High-level market state retained by the research analyst."""

    outlook_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    as_of: AwareDatetime = Field(default_factory=utc_now)
    tape: TapeState
    areas_of_interest: list[str] = Field(default_factory=list)
    areas_to_deemphasize: list[str] = Field(default_factory=list)
    relative_strength_notes: str = Field(min_length=1)
    watchlist: list[str] = Field(default_factory=list)
    cited_tools: list[ToolCitation] = Field(min_length=1)
    changed_since_last: str = Field(min_length=1)
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @field_validator("watchlist")
    @classmethod
    def uppercase_watchlist(cls, value: list[str]) -> list[str]:
        cleaned = []
        for ticker in value:
            symbol = ticker.strip().upper()
            if not symbol:
                raise ValueError("ticker must be non-empty")
            cleaned.append(symbol)
        return cleaned
