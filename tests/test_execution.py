from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from src.execution.alpaca_adapter import AlpacaPaperAdapter
from src.execution.config import MOCK_ACCOUNT_ID, load_broker_settings
from src.execution.errors import ExecutionConfigError, ExecutionError, ExecutionScopeError
from src.execution.factory import broker_from_env
from src.execution.mock_adapter import MockBrokerAdapter
from src.execution.models import BrokerOrderStatus, OrderRequest, OrderType
from src.schemas.common import V1_OWNER_ID
from src.schemas.tickets import TradeSide

ACCOUNT_ID = MOCK_ACCOUNT_ID
USER_ID = V1_OWNER_ID
FUND_ID = uuid4()


def _request(**overrides: object) -> OrderRequest:
    payload = {
        "account_id": ACCOUNT_ID,
        "user_id": USER_ID,
        "fund_id": FUND_ID,
        "client_order_id": "ticket-1",
        "ticker": "AAPL",
        "side": TradeSide.BUY,
        "quantity": Decimal("10"),
        "order_type": OrderType.LIMIT,
        "limit_price": Decimal("100"),
    }
    payload.update(overrides)
    return OrderRequest.model_validate(payload)


def _mock(**overrides: object) -> MockBrokerAdapter:
    marks = overrides.pop("marks", {"AAPL": Decimal("100")})
    return MockBrokerAdapter(marks=marks, **overrides)


def test_mock_market_buy_fills_and_updates_snapshot() -> None:
    broker = _mock()
    order = broker.submit_order(
        _request(order_type=OrderType.MARKET, limit_price=None, client_order_id="mkt-1")
    )

    snapshot = broker.get_account_snapshot(account_id=ACCOUNT_ID, user_id=USER_ID)

    assert order.status == BrokerOrderStatus.FILLED
    assert order.filled_avg_price == Decimal("100")
    assert snapshot.cash == Decimal("99000")
    assert snapshot.buying_power == Decimal("99000")
    assert snapshot.open_orders == []


def test_mock_unmarketable_limit_stays_working() -> None:
    broker = _mock(marks={"AAPL": Decimal("105")})
    order = broker.submit_order(_request())

    snapshot = broker.get_account_snapshot(account_id=ACCOUNT_ID, user_id=USER_ID)

    assert order.status == BrokerOrderStatus.NEW
    assert snapshot.buying_power == Decimal("99000")
    assert len(snapshot.open_orders) == 1
    assert snapshot.open_orders[0].price == Decimal("100")
    assert snapshot.open_orders[0].fund_id == FUND_ID


def test_mock_submit_is_idempotent_on_client_order_id() -> None:
    broker = _mock(marks={"AAPL": Decimal("105")})
    first = broker.submit_order(_request())
    second = broker.submit_order(_request(quantity=Decimal("3")))

    assert second.order_id == first.order_id
    assert second.quantity == Decimal("10")
    snapshot = broker.get_account_snapshot(account_id=ACCOUNT_ID, user_id=USER_ID)
    assert snapshot.buying_power == Decimal("99000")


def test_mock_bracket_creates_stop_and_take_profit_legs() -> None:
    broker = _mock()
    order = broker.submit_order(
        _request(
            stop_loss=Decimal("95"),
            take_profit=Decimal("110"),
            client_order_id="br-1",
        )
    )

    snapshot = broker.get_account_snapshot(account_id=ACCOUNT_ID, user_id=USER_ID)

    assert order.status == BrokerOrderStatus.FILLED
    assert {leg.order_type for leg in order.legs} == {OrderType.STOP, OrderType.LIMIT}
    assert {leg.status for leg in order.legs} == {BrokerOrderStatus.NEW}
    assert {item.price for item in snapshot.open_orders} == {Decimal("95"), Decimal("110")}


def test_mock_cancel_releases_working_buy() -> None:
    broker = _mock(marks={"AAPL": Decimal("105")})
    order = broker.submit_order(_request())

    canceled = broker.cancel_order(
        account_id=ACCOUNT_ID,
        user_id=USER_ID,
        order_id=order.order_id,
    )
    snapshot = broker.get_account_snapshot(account_id=ACCOUNT_ID, user_id=USER_ID)

    assert canceled.status == BrokerOrderStatus.CANCELED
    assert snapshot.buying_power == Decimal("100000")
    assert snapshot.open_orders == []


def test_mock_replace_stop_is_idempotent() -> None:
    broker = _mock()
    parent = broker.submit_order(
        _request(stop_loss=Decimal("95"), take_profit=Decimal("110"), client_order_id="br-2")
    )
    stop = next(leg for leg in parent.legs if leg.order_type == OrderType.STOP)

    replaced = broker.replace_stop(
        account_id=ACCOUNT_ID,
        user_id=USER_ID,
        order_id=stop.order_id,
        stop_price=Decimal("96"),
        client_order_id="stop-replace-1",
    )
    again = broker.replace_stop(
        account_id=ACCOUNT_ID,
        user_id=USER_ID,
        order_id=stop.order_id,
        stop_price=Decimal("90"),
        client_order_id="stop-replace-1",
    )
    snapshot = broker.get_account_snapshot(account_id=ACCOUNT_ID, user_id=USER_ID)

    assert replaced.order_id == again.order_id
    assert replaced.stop_price == Decimal("96")
    assert Decimal("96") in {item.price for item in snapshot.open_orders}
    assert Decimal("95") not in {item.price for item in snapshot.open_orders}


def test_mock_rejects_mismatched_account() -> None:
    broker = _mock()
    with pytest.raises(ExecutionScopeError, match="account_id"):
        broker.get_account_snapshot(account_id="other", user_id=USER_ID)


def test_factory_falls_back_to_mock_without_keys() -> None:
    broker = broker_from_env({})
    assert isinstance(broker, MockBrokerAdapter)
    snapshot = broker.get_account_snapshot(account_id=MOCK_ACCOUNT_ID, user_id=USER_ID)
    assert snapshot.account_id == MOCK_ACCOUNT_ID


def test_factory_rejects_partial_keys() -> None:
    with pytest.raises(ExecutionConfigError, match="ALPACA_API_SECRET"):
        load_broker_settings({"ALPACA_API_KEY": "key"})


def test_factory_refuses_live_trading_flag() -> None:
    with pytest.raises(ExecutionConfigError, match="live trading"):
        load_broker_settings(
            {
                "ALPACA_API_KEY": "key",
                "ALPACA_API_SECRET": "secret",
                "ALPACA_PAPER": "false",
            }
        )


def test_factory_builds_alpaca_adapter_when_keys_exist() -> None:
    client = _FakeAlpacaClient()
    broker = broker_from_env(
        {"ALPACA_API_KEY": "key", "ALPACA_API_SECRET": "secret"},
        client=client,
    )
    assert isinstance(broker, AlpacaPaperAdapter)


def test_alpaca_adapter_maps_snapshot_and_submit() -> None:
    client = _FakeAlpacaClient()
    broker = AlpacaPaperAdapter("key", "secret", client=client)
    snapshot = broker.get_account_snapshot(account_id="acct-1", user_id=USER_ID)
    order = broker.submit_order(
        _request(account_id="acct-1", client_order_id="live-1", limit_price=Decimal("101"))
    )

    assert snapshot.cash == Decimal("25000")
    assert snapshot.buying_power == Decimal("24000")
    assert snapshot.open_orders[0].ticker == "AAPL"
    assert snapshot.open_orders[0].price == Decimal("99")
    assert order.client_order_id == "live-1"
    assert client.submitted[0].client_order_id == "live-1"
    assert client.paper_constructed is False


def test_alpaca_adapter_recovers_duplicate_client_order_id() -> None:
    client = _FakeAlpacaClient()
    broker = AlpacaPaperAdapter("key", "secret", client=client)
    first = broker.submit_order(_request(account_id="acct-1", client_order_id="dup-1"))
    client.fail_next_submit = True
    second = broker.submit_order(_request(account_id="acct-1", client_order_id="dup-1"))

    assert second.order_id == first.order_id
    assert client.submit_calls == 2


def test_alpaca_adapter_always_constructs_paper_client(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class _CapturingClient:
        def __init__(self, api_key: str, secret_key: str, paper: bool = False) -> None:
            captured["paper"] = paper
            captured["api_key"] = api_key

        def get_account(self) -> object:
            return SimpleNamespace(
                id="acct-1",
                account_number="PA123",
                cash="1000",
                buying_power="1000",
            )

        def get_orders(self, filter: object = None) -> list[object]:
            return []

    monkeypatch.setattr("src.execution.alpaca_adapter.TradingClient", _CapturingClient)
    broker = AlpacaPaperAdapter("key", "secret")
    broker.get_account_snapshot(account_id="acct-1", user_id=USER_ID)

    assert captured["paper"] is True
    assert captured["api_key"] == "key"


def test_alpaca_bracket_submit_sets_take_profit_and_stop() -> None:
    client = _FakeAlpacaClient()
    broker = AlpacaPaperAdapter("key", "secret", client=client)
    broker.submit_order(
        _request(
            account_id="acct-1",
            client_order_id="br-live",
            stop_loss=Decimal("95"),
            take_profit=Decimal("110"),
        )
    )

    submitted = client.submitted[0]
    assert submitted.order_class.value == "bracket"
    assert submitted.take_profit.limit_price == 110.0
    assert submitted.stop_loss.stop_price == 95.0


class _FakeAlpacaClient:
    def __init__(self) -> None:
        self.paper_constructed = False
        self.submit_calls = 0
        self.fail_next_submit = False
        self.submitted: list[object] = []
        self._orders: dict[str, SimpleNamespace] = {}
        self._open = [
            SimpleNamespace(
                id="open-1",
                client_order_id="working-1",
                symbol="AAPL",
                qty="5",
                filled_qty="0",
                filled_avg_price=None,
                side="buy",
                status="new",
                type="limit",
                limit_price="99",
                stop_price=None,
                legs=[],
            )
        ]

    def get_account(self) -> SimpleNamespace:
        return SimpleNamespace(
            id="acct-1",
            account_number="PA123",
            cash="25000",
            buying_power="24000",
        )

    def get_orders(self, filter: object = None) -> list[SimpleNamespace]:
        return list(self._open) + list(self._orders.values())

    def get_order_by_client_id(self, client_id: str) -> SimpleNamespace:
        if client_id in self._orders:
            return self._orders[client_id]
        raise ExecutionError("missing")

    def submit_order(self, order_data: object) -> SimpleNamespace:
        self.submit_calls += 1
        client_order_id = order_data.client_order_id
        if self.fail_next_submit:
            self.fail_next_submit = False
            raise RuntimeError("duplicate client_order_id")
        order = SimpleNamespace(
            id=f"ord-{client_order_id}",
            client_order_id=client_order_id,
            symbol=order_data.symbol,
            qty=str(order_data.qty),
            filled_qty="0",
            filled_avg_price=None,
            side=str(order_data.side.value),
            status="accepted",
            type=str(order_data.type.value),
            limit_price=str(getattr(order_data, "limit_price", "") or "") or None,
            stop_price=str(getattr(order_data, "stop_price", "") or "") or None,
            legs=[],
        )
        self.submitted.append(order_data)
        self._orders[client_order_id] = order
        return order

    def cancel_order_by_id(self, order_id: str) -> None:
        return None

    def replace_order_by_id(self, order_id: str, order_data: object = None) -> SimpleNamespace:
        raise ExecutionError("unused")
