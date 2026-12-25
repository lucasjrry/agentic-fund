"""BrokerAdapter protocol and paper execution adapters."""

from src.execution.alpaca_adapter import AlpacaPaperAdapter
from src.execution.config import MOCK_ACCOUNT_ID, BrokerSettings, load_broker_settings
from src.execution.errors import (
    ExecutionConfigError,
    ExecutionError,
    ExecutionScopeError,
    ExecutionVendorError,
)
from src.execution.factory import broker_from_env
from src.execution.mock_adapter import MockBrokerAdapter
from src.execution.models import (
    BrokerOrder,
    BrokerOrderStatus,
    OrderRequest,
    OrderType,
    TimeInForce,
)
from src.execution.protocol import BrokerAdapter

__all__ = [
    "AlpacaPaperAdapter",
    "BrokerAdapter",
    "BrokerOrder",
    "BrokerOrderStatus",
    "BrokerSettings",
    "ExecutionConfigError",
    "ExecutionError",
    "ExecutionScopeError",
    "ExecutionVendorError",
    "MOCK_ACCOUNT_ID",
    "MockBrokerAdapter",
    "OrderRequest",
    "OrderType",
    "TimeInForce",
    "broker_from_env",
    "load_broker_settings",
]
