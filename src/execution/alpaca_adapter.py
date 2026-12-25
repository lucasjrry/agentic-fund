from __future__ import annotations

from decimal import Decimal
from typing import Protocol

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderClass, QueryOrderStatus
from alpaca.trading.enums import OrderSide as AlpacaOrderSide
from alpaca.trading.enums import TimeInForce as AlpacaTimeInForce
from alpaca.trading.requests import (
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    ReplaceOrderRequest,
    StopLossRequest,
    StopOrderRequest,
    TakeProfitRequest,
)

from src.execution.errors import ExecutionError, ExecutionScopeError, ExecutionVendorError
from src.execution.models import (
    BrokerOrder,
    BrokerOrderStatus,
    OrderRequest,
    OrderType,
    TimeInForce,
    as_decimal,
)
from src.firm.workspace_snapshot import AccountSnapshot, OpenOrder
from src.schemas.common import V1_OWNER_ID
from src.schemas.tickets import TradeSide

_OPEN_STATUSES = frozenset(
    {
        "new",
        "accepted",
        "pending_new",
        "pending_replace",
        "partially_filled",
        "accepted_for_bidding",
        "pending_review",
    }
)
_STATUS_MAP = {
    "new": BrokerOrderStatus.NEW,
    "accepted": BrokerOrderStatus.ACCEPTED,
    "pending_new": BrokerOrderStatus.PENDING,
    "pending_replace": BrokerOrderStatus.PENDING,
    "pending_cancel": BrokerOrderStatus.PENDING,
    "partially_filled": BrokerOrderStatus.PARTIALLY_FILLED,
    "filled": BrokerOrderStatus.FILLED,
    "canceled": BrokerOrderStatus.CANCELED,
    "cancelled": BrokerOrderStatus.CANCELED,
    "rejected": BrokerOrderStatus.REJECTED,
    "replaced": BrokerOrderStatus.REPLACED,
    "held": BrokerOrderStatus.HELD,
    "expired": BrokerOrderStatus.EXPIRED,
    "done_for_day": BrokerOrderStatus.EXPIRED,
}


class AlpacaTradingClient(Protocol):
    def get_account(self) -> object: ...

    def get_orders(self, filter: GetOrdersRequest | None = None) -> object: ...

    def get_order_by_client_id(self, client_id: str) -> object: ...

    def submit_order(self, order_data: object) -> object: ...

    def cancel_order_by_id(self, order_id: str) -> object: ...

    def replace_order_by_id(
        self,
        order_id: str,
        order_data: ReplaceOrderRequest | None = None,
    ) -> object: ...


class AlpacaPaperAdapter:
    """Alpaca Paper adapter. Live trading clients are never constructed."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        user_id: str = V1_OWNER_ID,
        client: AlpacaTradingClient | None = None,
    ) -> None:
        self.user_id = user_id
        self._client = client or TradingClient(api_key, api_secret, paper=True)
        self._account_id: str | None = None

    def get_account_snapshot(self, *, account_id: str, user_id: str) -> AccountSnapshot:
        account = self._require_account(account_id, user_id)
        cash = as_decimal(_attr(account, "cash"))
        buying_power = as_decimal(_attr(account, "buying_power"))
        if cash < 0 or buying_power < 0:
            raise ExecutionVendorError(
                "Alpaca paper account returned negative cash or buying power"
            )
        try:
            raw_orders = self._client.get_orders(
                GetOrdersRequest(status=QueryOrderStatus.OPEN, nested=True)
            )
        except Exception as exc:
            raise ExecutionVendorError("Alpaca open-order request failed") from exc
        open_orders = [
            mapped
            for raw in _as_list(raw_orders)
            for mapped in _open_orders_from_alpaca(raw, owner_id=self.user_id)
        ]
        return AccountSnapshot(
            owner_id=self.user_id,
            account_id=str(_attr(account, "id")),
            cash=cash,
            buying_power=buying_power,
            open_orders=open_orders,
        )

    def submit_order(self, request: OrderRequest) -> BrokerOrder:
        self._require_account(request.account_id, request.user_id)
        payload = _alpaca_order_request(request)
        try:
            raw = self._client.submit_order(payload)
        except Exception as exc:
            recovered = self._lookup_client_order(request.client_order_id)
            if recovered is not None:
                return recovered
            raise ExecutionVendorError("Alpaca paper order submit failed") from exc
        return _map_order(
            raw,
            account_id=request.account_id,
            user_id=self.user_id,
            fund_id=request.fund_id,
        )

    def get_order_by_client_id(
        self,
        *,
        account_id: str,
        user_id: str,
        client_order_id: str,
    ) -> BrokerOrder:
        self._require_account(account_id, user_id)
        order = self._lookup_client_order(client_order_id)
        if order is None:
            raise ExecutionError(f"no order for client_order_id {client_order_id}")
        return order

    def cancel_order(
        self,
        *,
        account_id: str,
        user_id: str,
        order_id: str,
    ) -> BrokerOrder:
        self._require_account(account_id, user_id)
        try:
            self._client.cancel_order_by_id(order_id)
            raw = self._client.get_orders(
                GetOrdersRequest(status=QueryOrderStatus.ALL, nested=True)
            )
        except Exception as exc:
            raise ExecutionVendorError("Alpaca paper cancel failed") from exc
        for item in _flatten_orders(_as_list(raw)):
            if str(_attr(item, "id")) == order_id:
                return _map_order(item, account_id=account_id, user_id=self.user_id)
        raise ExecutionVendorError(f"Alpaca cancel did not return order {order_id}")

    def replace_stop(
        self,
        *,
        account_id: str,
        user_id: str,
        order_id: str,
        stop_price: Decimal,
        client_order_id: str,
    ) -> BrokerOrder:
        self._require_account(account_id, user_id)
        existing = self._lookup_client_order(client_order_id)
        if existing is not None:
            return existing
        if stop_price <= 0:
            raise ExecutionError("stop_price must be positive")
        try:
            raw = self._client.replace_order_by_id(
                order_id,
                ReplaceOrderRequest(stop_price=float(stop_price), client_order_id=client_order_id),
            )
        except Exception as exc:
            recovered = self._lookup_client_order(client_order_id)
            if recovered is not None:
                return recovered
            raise ExecutionVendorError("Alpaca paper stop replace failed") from exc
        return _map_order(raw, account_id=account_id, user_id=self.user_id)

    def _require_account(self, account_id: str, user_id: str) -> object:
        if user_id != self.user_id:
            raise ExecutionScopeError("user_id does not match the paper adapter")
        try:
            account = self._client.get_account()
        except Exception as exc:
            raise ExecutionVendorError("Alpaca paper account request failed") from exc
        live_id = str(_attr(account, "id"))
        account_number = str(_attr(account, "account_number", live_id))
        self._account_id = live_id
        if account_id not in {live_id, account_number}:
            raise ExecutionScopeError("account_id does not match the Alpaca paper account")
        return account

    def _lookup_client_order(self, client_order_id: str) -> BrokerOrder | None:
        try:
            raw = self._client.get_order_by_client_id(client_order_id)
        except Exception:
            return None
        if raw is None:
            return None
        account_id = self._account_id or str(_attr(raw, "id"))
        return _map_order(raw, account_id=account_id, user_id=self.user_id)


def _alpaca_order_request(request: OrderRequest) -> object:
    side = AlpacaOrderSide.BUY if request.side == TradeSide.BUY else AlpacaOrderSide.SELL
    tif = (
        AlpacaTimeInForce.GTC if request.time_in_force == TimeInForce.GTC else AlpacaTimeInForce.DAY
    )
    common = {
        "symbol": request.ticker,
        "qty": request.quantity,
        "side": side,
        "time_in_force": tif,
        "client_order_id": request.client_order_id,
    }
    if request.is_bracket:
        common["order_class"] = OrderClass.BRACKET
        common["take_profit"] = TakeProfitRequest(limit_price=float(request.take_profit))
        common["stop_loss"] = StopLossRequest(stop_price=float(request.stop_loss))
    if request.order_type == OrderType.MARKET:
        return MarketOrderRequest(**common)
    if request.order_type == OrderType.STOP:
        return StopOrderRequest(stop_price=float(request.stop_price), **common)
    return LimitOrderRequest(limit_price=float(request.limit_price), **common)


def _map_order(
    raw: object,
    *,
    account_id: str,
    user_id: str,
    fund_id=None,
) -> BrokerOrder:
    status_value = str(_attr(raw, "status", "new")).lower()
    order_type_value = str(_attr(raw, "type", _attr(raw, "order_type", "limit"))).lower()
    filled_avg = _optional_decimal(_attr(raw, "filled_avg_price", None))
    legs = [
        _map_order(leg, account_id=account_id, user_id=user_id, fund_id=fund_id)
        for leg in _as_list(_attr(raw, "legs", None) or [])
    ]
    return BrokerOrder(
        order_id=str(_attr(raw, "id")),
        client_order_id=str(_attr(raw, "client_order_id")),
        account_id=account_id,
        user_id=user_id,
        fund_id=fund_id,
        ticker=str(_attr(raw, "symbol")),
        side=_map_side(_attr(raw, "side")),
        quantity=as_decimal(_attr(raw, "qty")),
        filled_quantity=as_decimal(_attr(raw, "filled_qty", 0) or 0),
        filled_avg_price=filled_avg,
        status=_STATUS_MAP.get(status_value, BrokerOrderStatus.PENDING),
        order_type=_map_order_type(order_type_value),
        limit_price=_optional_decimal(_attr(raw, "limit_price", None)),
        stop_price=_optional_decimal(_attr(raw, "stop_price", None)),
        legs=legs,
    )


def _open_orders_from_alpaca(raw: object, *, owner_id: str) -> list[OpenOrder]:
    mapped: list[OpenOrder] = []
    for item in _flatten_orders([raw]):
        status = str(_attr(item, "status", "")).lower()
        if status not in _OPEN_STATUSES:
            continue
        price = _optional_decimal(_attr(item, "limit_price", None)) or _optional_decimal(
            _attr(item, "stop_price", None)
        )
        if price is None:
            continue
        qty = as_decimal(_attr(item, "qty"))
        filled = as_decimal(_attr(item, "filled_qty", 0) or 0)
        remaining = qty - filled
        if remaining <= 0:
            continue
        mapped.append(
            OpenOrder(
                owner_id=owner_id,
                ticker=str(_attr(item, "symbol")),
                side=_map_side(_attr(item, "side")),
                quantity=remaining,
                price=price,
                order_id=str(_attr(item, "id")),
            )
        )
    return mapped


def _flatten_orders(orders: list[object]) -> list[object]:
    flat: list[object] = []
    for order in orders:
        flat.append(order)
        flat.extend(_flatten_orders(_as_list(_attr(order, "legs", None) or [])))
    return flat


def _map_side(value: object) -> TradeSide:
    text = str(value).lower()
    if text.endswith("sell"):
        return TradeSide.SELL
    return TradeSide.BUY


def _map_order_type(value: str) -> OrderType:
    if value == "market":
        return OrderType.MARKET
    if value in {"stop", "stop_limit"}:
        return OrderType.STOP
    return OrderType.LIMIT


def _optional_decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    return as_decimal(value)


def _as_list(value: object) -> list[object]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _attr(obj: object, name: str, default: object = ...):
    if isinstance(obj, dict):
        if default is ...:
            return obj[name]
        return obj.get(name, default)
    if default is ...:
        return getattr(obj, name)
    return getattr(obj, name, default)
