from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from src.data.models import normalize_ticker
from src.execution.config import MOCK_ACCOUNT_ID
from src.execution.errors import ExecutionError, ExecutionScopeError
from src.execution.models import (
    BrokerOrder,
    BrokerOrderStatus,
    OrderRequest,
    OrderType,
)
from src.firm.workspace_snapshot import AccountSnapshot, OpenOrder
from src.schemas.common import V1_OWNER_ID
from src.schemas.tickets import TradeSide

ZERO = Decimal("0")
DEFAULT_CASH = Decimal("100000")


class MockBrokerAdapter:
    """In-memory paper broker for offline development and tests."""

    def __init__(
        self,
        *,
        account_id: str = MOCK_ACCOUNT_ID,
        user_id: str = V1_OWNER_ID,
        cash: Decimal = DEFAULT_CASH,
        buying_power: Decimal | None = None,
        marks: dict[str, Decimal] | None = None,
    ) -> None:
        self.account_id = account_id
        self.user_id = user_id
        self.cash = cash
        self.buying_power = cash if buying_power is None else buying_power
        self._marks = {normalize_ticker(ticker): price for ticker, price in (marks or {}).items()}
        self._positions: dict[str, Decimal] = {}
        self._orders: dict[str, BrokerOrder] = {}
        self._orders_by_client_id: dict[str, str] = {}
        self._reserved_buy_notional = ZERO

    def set_mark(self, ticker: str, price: Decimal) -> None:
        if price <= ZERO:
            raise ExecutionError("mark price must be positive")
        self._marks[normalize_ticker(ticker)] = price

    def get_account_snapshot(self, *, account_id: str, user_id: str) -> AccountSnapshot:
        self._require_identity(account_id, user_id)
        open_orders = [
            mapped
            for order in self._orders.values()
            if (mapped := _to_open_order(order, owner_id=self.user_id)) is not None
        ]
        return AccountSnapshot(
            owner_id=self.user_id,
            account_id=self.account_id,
            cash=self.cash,
            buying_power=self.buying_power,
            open_orders=open_orders,
        )

    def submit_order(self, request: OrderRequest) -> BrokerOrder:
        self._require_identity(request.account_id, request.user_id)
        existing = self._orders_by_client_id.get(request.client_order_id)
        if existing is not None:
            return self._orders[existing]
        self._validate_request(request)
        order = self._build_order(request)
        self._store(order)
        if request.side == TradeSide.BUY:
            self._reserve_buy(order)
        if self._should_fill(order):
            self._fill(order.order_id)
            if request.is_bracket:
                self._activate_bracket_legs(self._orders[order.order_id])
        return self._orders[order.order_id]

    def get_order_by_client_id(
        self,
        *,
        account_id: str,
        user_id: str,
        client_order_id: str,
    ) -> BrokerOrder:
        self._require_identity(account_id, user_id)
        order_id = self._orders_by_client_id.get(client_order_id)
        if order_id is None:
            raise ExecutionError(f"no order for client_order_id {client_order_id}")
        return self._orders[order_id]

    def cancel_order(
        self,
        *,
        account_id: str,
        user_id: str,
        order_id: str,
    ) -> BrokerOrder:
        self._require_identity(account_id, user_id)
        order = self._require_order(order_id)
        if not order.is_open:
            return order
        canceled = order.model_copy(update={"status": BrokerOrderStatus.CANCELED})
        self._orders[order_id] = canceled
        if order.side == TradeSide.BUY:
            self._release_buy(order)
        for leg in order.legs:
            if leg.is_open:
                self.cancel_order(account_id=account_id, user_id=user_id, order_id=leg.order_id)
        return self._orders[order_id]

    def replace_stop(
        self,
        *,
        account_id: str,
        user_id: str,
        order_id: str,
        stop_price: Decimal,
        client_order_id: str,
    ) -> BrokerOrder:
        self._require_identity(account_id, user_id)
        existing = self._orders_by_client_id.get(client_order_id)
        if existing is not None:
            return self._orders[existing]
        if stop_price <= ZERO:
            raise ExecutionError("stop_price must be positive")
        order = self._require_order(order_id)
        if order.order_type != OrderType.STOP or not order.is_open:
            raise ExecutionError("replace_stop requires an open stop order")
        replaced = order.model_copy(update={"status": BrokerOrderStatus.REPLACED})
        self._orders[order_id] = replaced
        replacement = order.model_copy(
            update={
                "order_id": str(uuid4()),
                "client_order_id": client_order_id,
                "stop_price": stop_price,
                "status": BrokerOrderStatus.NEW,
            }
        )
        self._store(replacement)
        return replacement

    def _require_identity(self, account_id: str, user_id: str) -> None:
        if account_id != self.account_id:
            raise ExecutionScopeError("account_id does not match the mock paper account")
        if user_id != self.user_id:
            raise ExecutionScopeError("user_id does not match the mock paper account")

    def _validate_request(self, request: OrderRequest) -> None:
        if request.side == TradeSide.SELL:
            held = self._positions.get(request.ticker, ZERO)
            if request.quantity > held:
                raise ExecutionError("sell quantity exceeds the mock long position")
        if request.side == TradeSide.BUY:
            price = self._reservation_price(request)
            if request.quantity * price > self.buying_power:
                raise ExecutionError("buy exceeds mock buying power")

    def _build_order(self, request: OrderRequest) -> BrokerOrder:
        legs: list[BrokerOrder] = []
        parent_id = str(uuid4())
        if request.is_bracket:
            assert request.stop_loss is not None
            assert request.take_profit is not None
            legs = [
                BrokerOrder(
                    order_id=str(uuid4()),
                    client_order_id=f"{request.client_order_id}-sl",
                    account_id=self.account_id,
                    user_id=self.user_id,
                    fund_id=request.fund_id,
                    ticker=request.ticker,
                    side=TradeSide.SELL,
                    quantity=request.quantity,
                    status=BrokerOrderStatus.HELD,
                    order_type=OrderType.STOP,
                    stop_price=request.stop_loss,
                ),
                BrokerOrder(
                    order_id=str(uuid4()),
                    client_order_id=f"{request.client_order_id}-tp",
                    account_id=self.account_id,
                    user_id=self.user_id,
                    fund_id=request.fund_id,
                    ticker=request.ticker,
                    side=TradeSide.SELL,
                    quantity=request.quantity,
                    status=BrokerOrderStatus.HELD,
                    order_type=OrderType.LIMIT,
                    limit_price=request.take_profit,
                ),
            ]
        return BrokerOrder(
            order_id=parent_id,
            client_order_id=request.client_order_id,
            account_id=self.account_id,
            user_id=self.user_id,
            fund_id=request.fund_id,
            ticker=request.ticker,
            side=request.side,
            quantity=request.quantity,
            status=BrokerOrderStatus.NEW,
            order_type=request.order_type,
            limit_price=request.limit_price,
            stop_price=request.stop_price,
            stop_loss=request.stop_loss,
            take_profit=request.take_profit,
            legs=legs,
        )

    def _store(self, order: BrokerOrder) -> None:
        self._orders[order.order_id] = order
        self._orders_by_client_id[order.client_order_id] = order.order_id
        for leg in order.legs:
            self._store(leg)

    def _should_fill(self, order: BrokerOrder) -> bool:
        mark = self._marks.get(order.ticker)
        if order.order_type == OrderType.MARKET:
            return mark is not None
        if mark is None:
            return False
        if order.order_type == OrderType.LIMIT and order.limit_price is not None:
            if order.side == TradeSide.BUY:
                return mark <= order.limit_price
            return mark >= order.limit_price
        if order.order_type == OrderType.STOP and order.stop_price is not None:
            if order.side == TradeSide.SELL:
                return mark <= order.stop_price
            return mark >= order.stop_price
        return False

    def _fill(self, order_id: str) -> None:
        order = self._orders[order_id]
        mark = self._marks.get(order.ticker)
        if mark is None:
            raise ExecutionError(f"mock fill requires a mark for {order.ticker}")
        fill_price = mark
        if order.order_type == OrderType.LIMIT and order.limit_price is not None:
            fill_price = (
                min(mark, order.limit_price)
                if order.side == TradeSide.BUY
                else max(mark, order.limit_price)
            )
        filled = order.model_copy(
            update={
                "status": BrokerOrderStatus.FILLED,
                "filled_quantity": order.quantity,
                "filled_avg_price": fill_price,
            }
        )
        self._orders[order_id] = filled
        notional = order.quantity * fill_price
        if order.side == TradeSide.BUY:
            self._release_buy(order)
            self.cash -= notional
            self.buying_power -= notional
            self._positions[order.ticker] = self._positions.get(order.ticker, ZERO) + order.quantity
        else:
            self.cash += notional
            self.buying_power += notional
            remaining = self._positions.get(order.ticker, ZERO) - order.quantity
            if remaining <= ZERO:
                self._positions.pop(order.ticker, None)
            else:
                self._positions[order.ticker] = remaining
            self._cancel_sibling_legs(filled)

    def _activate_bracket_legs(self, parent: BrokerOrder) -> None:
        activated: list[BrokerOrder] = []
        for leg in parent.legs:
            live = leg.model_copy(update={"status": BrokerOrderStatus.NEW})
            self._orders[leg.order_id] = live
            activated.append(live)
            if self._should_fill(live):
                self._fill(live.order_id)
        self._orders[parent.order_id] = parent.model_copy(update={"legs": activated})

    def _cancel_sibling_legs(self, filled: BrokerOrder) -> None:
        for order in list(self._orders.values()):
            sibling_ids = {leg.order_id for leg in order.legs}
            if filled.order_id not in sibling_ids:
                continue
            for leg in order.legs:
                if leg.order_id != filled.order_id and self._orders[leg.order_id].is_open:
                    self.cancel_order(
                        account_id=self.account_id,
                        user_id=self.user_id,
                        order_id=leg.order_id,
                    )

    def _reserve_buy(self, order: BrokerOrder) -> None:
        notional = order.quantity * self._reservation_price_from_order(order)
        self.buying_power -= notional
        self._reserved_buy_notional += notional

    def _release_buy(self, order: BrokerOrder) -> None:
        notional = order.quantity * self._reservation_price_from_order(order)
        self.buying_power += notional
        self._reserved_buy_notional -= notional

    def _reservation_price(self, request: OrderRequest) -> Decimal:
        if request.limit_price is not None:
            return request.limit_price
        mark = self._marks.get(request.ticker)
        if mark is None:
            raise ExecutionError(f"buy reservation requires a mark for {request.ticker}")
        return mark

    def _reservation_price_from_order(self, order: BrokerOrder) -> Decimal:
        if order.limit_price is not None:
            return order.limit_price
        mark = self._marks.get(order.ticker)
        if mark is None:
            raise ExecutionError(f"buy reservation requires a mark for {order.ticker}")
        return mark

    def _require_order(self, order_id: str) -> BrokerOrder:
        order = self._orders.get(order_id)
        if order is None:
            raise ExecutionError(f"no order for order_id {order_id}")
        return order


def _to_open_order(order: BrokerOrder, *, owner_id: str) -> OpenOrder | None:
    if not order.is_open or order.status == BrokerOrderStatus.HELD:
        return None
    price = order.limit_price or order.stop_price
    if price is None:
        return None
    return OpenOrder(
        owner_id=owner_id,
        ticker=order.ticker,
        side=order.side,
        quantity=order.remaining_quantity,
        price=price,
        fund_id=order.fund_id,
        order_id=order.order_id,
    )
