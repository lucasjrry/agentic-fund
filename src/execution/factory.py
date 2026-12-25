from src.execution.alpaca_adapter import AlpacaPaperAdapter, AlpacaTradingClient
from src.execution.config import BrokerSettings, load_broker_settings
from src.execution.mock_adapter import MockBrokerAdapter
from src.execution.protocol import BrokerAdapter


def broker_from_env(
    environ: dict[str, str] | None = None,
    *,
    client: AlpacaTradingClient | None = None,
    settings: BrokerSettings | None = None,
) -> BrokerAdapter:
    """Return Alpaca Paper when both keys exist; otherwise the mock adapter."""

    resolved = settings or load_broker_settings(environ)
    if resolved.use_mock:
        return MockBrokerAdapter(user_id=resolved.user_id)
    return AlpacaPaperAdapter(
        resolved.alpaca_api_key,
        resolved.alpaca_api_secret,
        user_id=resolved.user_id,
        client=client,
    )
