from uuid import UUID

from pydantic import Field

from src.schemas.common import AwareDatetime, OwnerId, SchemaModel, new_id, utc_now


class ToolCitation(SchemaModel):
    tool_name: str = Field(min_length=1)
    as_of: AwareDatetime
    summary: str = Field(min_length=1)


class ResearchMemo(SchemaModel):
    memo_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    ticker: str = Field(min_length=1)
    as_of: AwareDatetime
    thesis: str = Field(min_length=1)
    bull_case: str = Field(min_length=1)
    bear_case: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    cited_tools: list[ToolCitation] = Field(min_length=1)
    created_at: AwareDatetime = Field(default_factory=utc_now)
