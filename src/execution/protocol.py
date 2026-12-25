from decimal import Decimal
from typing import Protocol

from src.execution.models import BrokerOrder, OrderRequest
from src.firm.workspace_snapshot import AccountSnapshot


class BrokerAdapter(Protocol):
    """Paper-broker contract. Callers pass account_id and user_id on every request."""

    def get_account_snapshot(self, *, account_id: str, user_id: str) -> AccountSnapshot: ...

    def submit_order(self, request: OrderRequest) -> BrokerOrder: ...

    def get_order_by_client_id(
        self,
        *,
        account_id: str,
        user_id: str,
        client_order_id: str,
    ) -> BrokerOrder: ...

    def cancel_order(
        self,
        *,
        account_id: str,
        user_id: str,
        order_id: str,
    ) -> BrokerOrder: ...

    def replace_stop(
        self,
        *,
        account_id: str,
        user_id: str,
        order_id: str,
        stop_price: Decimal,
        client_order_id: str,
    ) -> BrokerOrder: ...
