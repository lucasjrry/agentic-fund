from __future__ import annotations

import os
from dataclasses import dataclass

from src.execution.errors import ExecutionConfigError
from src.schemas.common import V1_OWNER_ID

MOCK_ACCOUNT_ID = "mock-paper"
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True)
class BrokerSettings:
    alpaca_api_key: str
    alpaca_api_secret: str
    user_id: str = V1_OWNER_ID
    use_mock: bool = True


def load_broker_settings(environ: dict[str, str] | None = None) -> BrokerSettings:
    env = environ if environ is not None else os.environ
    _refuse_live_trading(env)
    api_key = env.get("ALPACA_API_KEY", "").strip()
    api_secret = env.get("ALPACA_API_SECRET", "").strip()
    user_id = env.get("BROKER_USER_ID", V1_OWNER_ID).strip() or V1_OWNER_ID
    if not api_key and not api_secret:
        return BrokerSettings(
            alpaca_api_key="",
            alpaca_api_secret="",
            user_id=user_id,
            use_mock=True,
        )
    missing = [
        name
        for name, value in (
            ("ALPACA_API_KEY", api_key),
            ("ALPACA_API_SECRET", api_secret),
        )
        if not value
    ]
    if missing:
        raise ExecutionConfigError("incomplete Alpaca paper credentials: " + ", ".join(missing))
    return BrokerSettings(
        alpaca_api_key=api_key,
        alpaca_api_secret=api_secret,
        user_id=user_id,
        use_mock=False,
    )


def _refuse_live_trading(env: dict[str, str]) -> None:
    paper_flag = env.get("ALPACA_PAPER", "").strip().lower()
    if paper_flag in _FALSE_VALUES:
        raise ExecutionConfigError("live trading is out of scope; ALPACA_PAPER must stay enabled")
    base_url = env.get("APCA_API_BASE_URL", "").strip().lower()
    if base_url and "paper" not in base_url:
        raise ExecutionConfigError("live trading is out of scope; paper API URL required")
