from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

V1_OWNER_ID = "local-operator"


def utc_now() -> datetime:
    return datetime.now(UTC)


def require_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


AwareDatetime = Annotated[datetime, AfterValidator(require_aware_utc)]
OwnerId = Annotated[str, Field(default=V1_OWNER_ID, min_length=1)]


class SchemaModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FrozenSchemaModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def new_id() -> UUID:
    return uuid4()
