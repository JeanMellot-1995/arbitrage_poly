import pytest

from arbitrage_poly.apps.oracle_trade import (
    LIMIT,
    MARKET,
    execute_decision,
    plan_order,
    replace_unfilled_limit,
    wait_and_replace_limit,
)

DECISION = {
    "window_start_utc": "2026-09-30T12:55:00.000000Z",
    "window_end_utc": "2026-09-30T13:00:00.000000Z",
    "decision_ts_utc": "2026-09-30T12:58:00.100000Z",
    "prob_up": 0.2,
    "side": "DOWN",
}


def test_fair_value_below_ask_places_limit_at_fair_value() -> None:
    plan = plan_order(0.678, 0.72, stake_usd=10.0)
    assert plan is not None
    assert plan.kind == LIMIT
    assert plan.price == 0.67
    assert plan.shares == pytest.approx(14.93)


def test_fair_value_at_or_above_ask_executes_market() -> None:
    plan = plan_order(0.80, 0.72, stake_usd=10.0)
    assert plan is not None
    assert plan.kind == MARKET
    assert plan.price == 0.73

    equal = plan_order(0.72, 0.72, stake_usd=10.0)
    assert equal is not None and equal.kind == MARKET


def test_market_price_is_capped_and_minimum_shares_applied() -> None:
    plan = plan_order(0.995, 0.99, stake_usd=1.0)
    assert plan is not None
    assert plan.kind == MARKET
    assert plan.price == 0.99
    assert plan.shares == 5.0


def test_no_ask_falls_back_to_limit_and_tiny_fair_value_is_skipped() -> None:
    plan = plan_order(0.55, None, stake_usd=10.0)
    assert plan is not None and plan.kind == LIMIT and plan.price == 0.55
    assert plan_order(0.004, 0.5, stake_usd=10.0) is None


def test_execute_decision_buys_down_token_with_limit_when_share_too_expensive() -> None:
    sent = []

    def send_order(**kwargs):
        sent.append(kwargs)
        return {"success": True, "orderID": "original"}

    row = execute_decision(
        DECISION,
        find_tokens=lambda window_start_ns: ("up-token", "down-token"),
        fetch_best_ask=lambda token_id: 0.85,
        stake_usd=10.0,
        send_order=send_order,
    )

    assert row["fair_value"] == pytest.approx(0.8)
    assert row["order_kind"] == LIMIT
    assert row["status"] == "sent"
    assert sent == [
        {
            "token_id": "down-token",
            "price": 0.8,
            "quantity": 12.5,
            "side": "BUY",
            "order_type": "GTC",
        }
    ]


def test_execute_decision_dry_run_and_missing_market() -> None:
    dry = execute_decision(
        {**DECISION, "prob_up": 0.9, "side": "UP"},
        find_tokens=lambda window_start_ns: ("up-token", "down-token"),
        fetch_best_ask=lambda token_id: 0.6,
        stake_usd=10.0,
        send_order=None,
    )
    assert dry["token_id"] == "up-token"
    assert dry["order_kind"] == MARKET
    assert dry["order_price"] == 0.61
    assert dry["status"] == "dry_run"

    missing = execute_decision(
        DECISION,
        find_tokens=lambda window_start_ns: None,
        fetch_best_ask=lambda token_id: 0.6,
        stake_usd=10.0,
        send_order=None,
    )
    assert missing["status"] == "skipped"
    assert missing["detail"] == "no_open_market"


def test_execute_decision_records_order_errors() -> None:
    def send_order(**kwargs):
        raise RuntimeError("rejected")

    row = execute_decision(
        DECISION,
        find_tokens=lambda window_start_ns: ("up-token", "down-token"),
        fetch_best_ask=lambda token_id: 0.7,
        stake_usd=10.0,
        send_order=send_order,
    )
    assert row["status"] == "error"
    assert row["detail"] == "rejected"


def test_limit_replacement_cancels_then_buys_only_final_remainder() -> None:
    events = []

    def get_order(order_id):
        events.append("read")
        return {"id": order_id, "original_size": "10", "size_matched": "3"}

    def cancel_order(order_id):
        events.append("cancel")
        return {"canceled": [order_id], "not_canceled": {}}

    def best_ask(token_id):
        events.append("ask")
        return 0.88

    def send_order(**kwargs):
        events.append("send")
        assert kwargs == {
            "token_id": "up-token",
            "price": 0.89,
            "quantity": 7.0,
            "side": "BUY",
            "order_type": "GTC",
        }
        return {"orderID": "replacement", "success": True}

    row = replace_unfilled_limit(
        {
            "detail": "{'orderID': 'original', 'success': True}",
            "token_id": "up-token",
            "shares": 10.0,
        },
        get_order=get_order,
        cancel_order=cancel_order,
        fetch_best_ask=best_ask,
        send_order=send_order,
    )
    assert events == ["cancel", "read", "ask", "send"]
    assert row["status"] == "sent"
    assert row["order_kind"] == MARKET
    assert row["shares"] == 7.0


def test_limit_fully_filled_before_cancellation_is_not_replaced() -> None:
    row = replace_unfilled_limit(
        {"detail": "{'orderID': 'original', 'success': True}", "shares": 5.0},
        get_order=lambda _: {"id": "original", "original_size": "5", "size_matched": "5"},
        cancel_order=lambda _: {"canceled": [], "not_canceled": {"original": "already matched"}},
        fetch_best_ask=lambda _: pytest.fail("no new quote needed"),
        send_order=lambda **_: pytest.fail("no replacement needed"),
    )
    assert row["status"] == "limit_filled"


def test_limit_partial_fill_below_minimum_cancels_without_extra_purchase() -> None:
    row = replace_unfilled_limit(
        {"detail": "{'orderID': 'original', 'success': True}", "shares": 6.0},
        get_order=lambda _: {"id": "original", "original_size": "6", "size_matched": "2"},
        cancel_order=lambda _: {"canceled": ["original"]},
        fetch_best_ask=lambda _: pytest.fail("remaining size below minimum"),
        send_order=lambda **_: pytest.fail("remaining size below minimum"),
    )
    assert row["status"] == "limit_no_replace"
    assert row["detail"] == "remaining_shares=4.0"


@pytest.mark.parametrize("ask", [None, 0.995, 1.0])
def test_limit_replacement_rejects_unavailable_or_expensive_ask(ask) -> None:
    row = replace_unfilled_limit(
        {"detail": "{'orderID': 'original', 'success': True}", "shares": 6.0, "token_id": "up"},
        get_order=lambda _: {"id": "original", "original_size": "6", "size_matched": "0"},
        cancel_order=lambda _: {"canceled": ["original"]},
        fetch_best_ask=lambda _: ask,
        send_order=lambda **_: pytest.fail("out-of-range ask must not be bought"),
    )
    assert row["status"] == "limit_no_replace"


def test_limit_replacement_fails_closed_without_cancel_confirmation_or_final_fill() -> None:
    row = {"detail": "{'orderID': 'original', 'success': True}", "shares": 6.0, "token_id": "up"}
    state = {"id": "original", "original_size": "6", "size_matched": "0"}
    with pytest.raises(ValueError, match="cancellation not confirmed"):
        replace_unfilled_limit(
            row,
            get_order=lambda _: state,
            cancel_order=lambda _: {"canceled": [], "not_canceled": {"original": "still live"}},
            fetch_best_ask=lambda _: pytest.fail("no ask before cancel"),
            send_order=lambda **_: pytest.fail("no order before cancel"),
        )

    with pytest.raises(ValueError, match="final fill"):
        replace_unfilled_limit(
            row,
            get_order=lambda _: None,
            cancel_order=lambda _: {"canceled": ["original"]},
            fetch_best_ask=lambda _: pytest.fail("no ask without final fill"),
            send_order=lambda **_: pytest.fail("no order without final fill"),
        )
    with pytest.raises(ValueError, match="still appears live"):
        replace_unfilled_limit(
            row,
            get_order=lambda _: {**state, "status": "LIVE"},
            cancel_order=lambda _: {"canceled": ["original"]},
            fetch_best_ask=lambda _: pytest.fail("no ask until final order state"),
            send_order=lambda **_: pytest.fail("no order until final order state"),
        )


@pytest.mark.asyncio
async def test_limit_waits_40_seconds_before_inspecting_order() -> None:
    events = []

    async def sleep(seconds):
        events.append(("wait", seconds))

    result = await wait_and_replace_limit(
        {"detail": "{'orderID': 'original', 'success': True}", "shares": 5.0},
        wait_s=40.0,
        get_order=lambda _: (
            events.append(("get_order", "original"))
            or {"id": "original", "original_size": "5", "size_matched": "5"}
        ),
        cancel_order=lambda _: (
            events.append(("cancel", "original"))
            or {"canceled": [], "not_canceled": {"original": "already matched"}}
        ),
        fetch_best_ask=lambda _: pytest.fail("no new ask needed"),
        send_order=lambda **_: pytest.fail("no replacement needed"),
        sleep=sleep,
    )
    assert events == [("wait", 40.0), ("cancel", "original"), ("get_order", "original")]
    assert result["status"] == "limit_filled"


def test_order_rejection_is_not_logged_as_sent() -> None:
    row = execute_decision(
        DECISION,
        find_tokens=lambda _: ("up", "down"),
        fetch_best_ask=lambda _: 0.85,
        stake_usd=5,
        send_order=lambda **_: {"success": False, "errorMsg": "rejected"},
    )
    assert row["status"] == "error"
