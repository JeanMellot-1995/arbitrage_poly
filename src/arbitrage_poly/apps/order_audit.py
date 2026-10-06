"""Audit authenticated CLOB orders against the Oracle and resolved BTC 5m markets."""

from __future__ import annotations

import argparse
import ast
import csv
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from arbitrage_poly.apps.binance_windows import (
    WINDOW_MS,
    evaluate_windows,
    fetch_klines_1s,
)
from arbitrage_poly.oracle.volatility import DEFAULT_WARMUP_S
from arbitrage_poly.polymarket.discovery import _parse_json_list
from arbitrage_poly.polymarket.execution import PolymarketExecutor
from arbitrage_poly.polymarket.rest import RateLimitedRestClient

FIELDS = [
    "order_id",
    "market_slug",
    "window_start_utc",
    "order_status",
    "order_side",
    "token_side",
    "order_kind",
    "best_ask",
    "price",
    "original_size",
    "matched_size",
    "remaining_size",
    "fill_category",
    "oracle_side",
    "oracle_prob_up",
    "oracle_price",
    "oracle_exclusion",
    "market_outcome",
    "oracle_correct",
    "bought_side_won",
    "outcome_reason",
]


def _logged_orders(path: Path | None) -> dict[str, dict[str, str]]:
    if path is None:
        return {}
    orders: dict[str, dict[str, str]] = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row.get("status") != "sent":
                continue
            detail = row.get("detail", "")
            try:
                response = ast.literal_eval(detail)
            except (ValueError, SyntaxError) as exc:
                raise ValueError("invalid sent order response in trade log") from exc
            if not isinstance(response, dict) or not isinstance(response.get("orderID"), str):
                raise ValueError("sent order has no orderID in trade log")
            orders[response["orderID"]] = row
    return orders


def _market_for_token(
    token: str,
    slug: str,
    rest: RateLimitedRestClient,
    cache: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    if not slug:
        return None, None
    if slug not in cache:
        payload = rest.get("https://gamma-api.polymarket.com/events", {"slug": slug})
        if not isinstance(payload, list):
            raise ValueError("unexpected Gamma event response")
        matches = [
            market
            for event in payload
            if isinstance(event, dict) and event.get("slug") == slug
            for market in event.get("markets", [])
            if isinstance(market, dict) and market.get("slug") == slug
        ]
        if len(matches) > 1:
            raise ValueError(f"ambiguous Gamma event for {slug}")
        cache[slug] = matches[0] if matches else {}
    market = cache[slug]
    if not market:
        return None, None
    ids = _parse_json_list(market.get("clobTokenIds"))
    labels = _parse_json_list(market.get("outcomes"))
    if not ids or not labels or len(ids) != len(labels):
        raise ValueError(f"invalid Gamma tokens for {slug}")
    side = next(
        (
            str(label).upper()
            for identifier, label in zip(ids, labels, strict=True)
            if str(identifier) == token
        ),
        None,
    )
    if side is None:
        raise ValueError(f"order token does not match Gamma event {slug}")
    return market, side


def _resolved_outcome(market: dict[str, Any]) -> tuple[str | None, str]:
    if not market.get("closed"):
        return None, "market_open"
    labels = _parse_json_list(market.get("outcomes"))
    prices = _parse_json_list(market.get("outcomePrices"))
    if not labels or not prices or len(labels) != 2 or len(prices) != 2:
        return None, "resolution_unavailable"
    try:
        values = [float(price) for price in prices]
    except (TypeError, ValueError):
        return None, "resolution_unavailable"
    if sorted(values) != [0.0, 1.0]:
        return None, "resolution_unavailable"
    winner = str(labels[values.index(1.0)]).upper()
    if winner not in {"UP", "DOWN"}:
        return None, "unsupported_outcome"
    return winner, ""


def _window_start(market: dict[str, Any]) -> int | None:
    slug = market.get("slug")
    if not isinstance(slug, str) or not slug.startswith("btc-updown-5m-"):
        return None
    try:
        start_s = int(slug.removeprefix("btc-updown-5m-"))
        end_s = int(
            datetime.fromisoformat(str(market["endDate"]).replace("Z", "+00:00")).timestamp()
        )
    except (ValueError, KeyError):
        return None
    return start_s * 1000 if end_s - start_s == 300 and start_s % 300 == 0 else None


def _fill_category(original: float, matched: float) -> str:
    if original <= 0 or matched < 0 or matched > original + 1e-6:
        raise ValueError("invalid order sizes from CLOB")
    if matched == 0:
        return "never_filled"
    if matched < original - 1e-6:
        return "partially_filled"
    return "fully_filled"


def _trade_orders(trades: list[dict[str, Any]], api_key: str) -> dict[str, dict[str, object]]:
    orders: dict[str, dict[str, object]] = {}

    def add(
        order_id: object, size: object, asset: object, side: object, price: object, market: object
    ) -> None:
        if not isinstance(order_id, str) or not order_id:
            raise ValueError("trade has no order ID")
        amount = float(size)
        if amount <= 0:
            raise ValueError(f"invalid matched amount for {order_id}")
        order = orders.setdefault(
            order_id,
            {
                "asset_id": str(asset),
                "side": str(side),
                "price": str(price),
                "market": str(market),
                "matched": 0.0,
            },
        )
        if (
            order["asset_id"] != str(asset)
            or order["side"] != str(side)
            or order["market"] != str(market)
        ):
            raise ValueError(f"inconsistent trade entries for {order_id}")
        order["matched"] = float(order["matched"]) + amount

    for trade in trades:
        if not isinstance(trade, dict):
            raise ValueError("unexpected CLOB trade response")
        if trade.get("owner") == api_key:
            add(
                trade.get("taker_order_id"),
                trade.get("size"),
                trade.get("asset_id"),
                trade.get("side"),
                trade.get("price"),
                trade.get("market"),
            )
        for maker in trade.get("maker_orders", []):
            if isinstance(maker, dict) and maker.get("owner") == api_key:
                add(
                    maker.get("order_id"),
                    maker.get("matched_amount"),
                    maker.get("asset_id"),
                    maker.get("side"),
                    maker.get("price"),
                    trade.get("market"),
                )
    return orders


def audit(
    client: Any,
    rest: RateLimitedRestClient,
    log_path: Path | None,
    offset_s: float,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    if not 0 < offset_s < 300:
        raise ValueError("prediction offset must be between 0 and 300 seconds")
    open_orders = client.get_open_orders()
    trades = client.get_trades()
    if not isinstance(open_orders, list) or not isinstance(trades, list):
        raise ValueError("unexpected CLOB order/trade response")
    logged = _logged_orders(log_path)
    active = {str(order["id"]): order for order in open_orders}
    filled = _trade_orders(trades, client.creds.api_key)
    ids = logged.keys() | active.keys() | filled.keys()
    market_slugs: dict[str, str] = {}
    for order_id, entry in logged.items():
        if order_id not in filled or not entry.get("window_start_utc"):
            continue
        start_s = int(
            datetime.fromisoformat(entry["window_start_utc"].replace("Z", "+00:00")).timestamp()
        )
        condition = str(filled[order_id]["market"])
        slug = f"btc-updown-5m-{start_s}"
        if condition in market_slugs and market_slugs[condition] != slug:
            raise ValueError(f"inconsistent market-to-window mapping for {condition}")
        market_slugs[condition] = slug

    market_cache: dict[str, dict[str, Any]] = {}
    records: list[dict[str, object]] = []
    starts: set[int] = set()
    excluded_orders = 0
    for order_id in sorted(ids):
        order = client.get_order(order_id)
        if order is not None and (not isinstance(order, dict) or str(order.get("id")) != order_id):
            raise ValueError(f"unexpected CLOB order response for {order_id}")
        order = order or active.get(order_id) or {}
        logged_order = logged.get(order_id, {})
        matched_trade = filled.get(order_id, {})
        token = str(
            order.get("asset_id")
            or logged_order.get("token_id")
            or matched_trade.get("asset_id", "")
        )
        if not token:
            raise ValueError(f"missing asset_id on order {order_id}")
        start_text = logged_order.get("window_start_utc", "")
        if start_text:
            start_s = int(datetime.fromisoformat(start_text.replace("Z", "+00:00")).timestamp())
            slug = f"btc-updown-5m-{start_s}"
        else:
            slug = market_slugs.get(str(matched_trade.get("market", "")), "")
        market, token_side = _market_for_token(token, slug, rest, market_cache)
        start = _window_start(market) if market else None
        if start is None:
            excluded_orders += 1
            continue
        starts.add(start)
        assert market is not None
        outcome, reason = _resolved_outcome(market)
        original_text = order.get("original_size") or logged_order.get("shares")
        original = float(original_text) if original_text else None
        matched = float(matched_trade.get("matched", order.get("size_matched", 0)))
        if original is not None and matched > original and matched - original < 0.01:
            matched = original
        category = (
            _fill_category(original, matched)
            if original is not None
            else ("filled_size_unknown" if matched else "size_unknown")
        )
        records.append(
            {
                "order_id": order_id,
                "market_slug": slug,
                "window_start_utc": datetime.fromtimestamp(start / 1000, UTC).isoformat()
                if start
                else "",
                "order_status": str(order.get("status", "unknown")),
                "order_side": str(order.get("side") or matched_trade.get("side") or "BUY").upper(),
                "token_side": token_side or "",
                "price": order.get("price")
                or logged_order.get("order_price")
                or matched_trade.get("price", ""),
                "original_size": original if original is not None else "",
                "matched_size": matched,
                "remaining_size": max(0.0, original - matched) if original is not None else "",
                "fill_category": category,
                "order_kind": logged_order.get("order_kind", ""),
                "best_ask": logged_order.get("best_ask", ""),
                "oracle_side": "",
                "oracle_prob_up": "",
                "oracle_price": "",
                "oracle_exclusion": "",
                "market_outcome": outcome or "",
                "oracle_correct": "",
                "bought_side_won": (
                    token_side == outcome
                    if outcome
                    and token_side in {"UP", "DOWN"}
                    and str(order.get("side") or matched_trade.get("side") or "BUY").upper()
                    == "BUY"
                    else ""
                ),
                "outcome_reason": reason
                if start is not None
                else "market_unavailable_or_not_btc_5m",
            }
        )

    if starts:
        start_ms, end_ms = min(starts), max(starts) + WINDOW_MS
        warmup_ms = int(DEFAULT_WARMUP_S * 1000)
        klines = fetch_klines_1s("BTCUSDT", start_ms - warmup_ms, end_ms)
        predictions = {
            int(
                datetime.fromisoformat(
                    str(row["window_start_utc"]).replace("Z", "+00:00")
                ).timestamp()
                * 1000
            ): row
            for row in evaluate_windows(klines, start_ms, end_ms, int(offset_s * 1000))
            if row["window_start_utc"]
        }
        for row in records:
            if not row["window_start_utc"]:
                continue
            start = int(datetime.fromisoformat(str(row["window_start_utc"])).timestamp() * 1000)
            prediction = predictions[start]
            row["oracle_side"] = prediction["side"]
            row["oracle_prob_up"] = prediction["prob_up"]
            if prediction["side"] in {"UP", "DOWN"} and prediction["prob_up"] != "":
                prob_up = float(prediction["prob_up"])
                row["oracle_price"] = (
                    prob_up if prediction["side"] == "UP" else 1.0 - prob_up
                )
            row["oracle_exclusion"] = prediction["exclusion_reason"]
            if prediction["exclusion_reason"] or not row["market_outcome"]:
                continue
            row["oracle_correct"] = row["oracle_side"] == row["market_outcome"]

    fill_counts = Counter(str(row["fill_category"]) for row in records)
    eligible = [row for row in records if row["oracle_correct"] != ""]
    report: dict[str, object] = {
        "orders_retrieved": len(records),
        "orders_excluded_no_btc_5m_market": excluded_orders,
        "open_orders_returned": len(open_orders),
        "trades_returned": len(trades),
        "logged_order_ids": len(logged),
        "trade_order_ids": len(filled),
        "orders_without_clob_detail": sum(row["order_status"] == "unknown" for row in records),
        "trade_log_used": str(log_path) if log_path else None,
        "orders_with_unavailable_resolution": sum(
            bool(row["window_start_utc"]) and not row["market_outcome"] for row in records
        ),
        "fill_counts": dict(fill_counts),
        "btc_5m_windows": len(starts),
        "oracle_vs_market_scored_orders": len(eligible),
        "oracle_correct_orders": sum(row["oracle_correct"] is True for row in eligible),
        "oracle_scored_windows": len({row["market_slug"] for row in eligible}),
        "oracle_correct_windows": len(
            {row["market_slug"] for row in eligible if row["oracle_correct"] is True}
        ),
        "fill_by_order_kind": {
            kind: dict(
                Counter(str(row["fill_category"]) for row in records if row["order_kind"] == kind)
            )
            for kind in ("LIMIT", "MARKET")
        },
        "fill_vs_oracle": {
            category: {
                "orders": fill_counts[category],
                "scored": sum(row["fill_category"] == category for row in eligible),
                "correct": sum(
                    row["fill_category"] == category and row["oracle_correct"] is True
                    for row in eligible
                ),
            }
            for category in (
                "never_filled",
                "partially_filled",
                "fully_filled",
                "filled_size_unknown",
            )
        },
        "coverage_note": (
            "The CLOB lists active orders and trades, not all historical unfilled orders. "
            "Previously cancelled/expired never-filled orders require a local order-ID log; "
            "orders without a verified BTC 5m market are excluded. Historical order "
            "status and original size can be unavailable; matched sizes come from CLOB trades. "
            "This report cannot certify completeness outside those sources."
        ),
        "outcome_note": "Only closed Gamma markets with unambiguous 0/1 outcome prices are scored.",
    }
    return records, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--creds-file", type=Path, default=Path("creds.json"))
    parser.add_argument("--trade-log", type=Path, default=Path("data/tmp/oracle-trades.csv"))
    parser.add_argument("--output", type=Path, default=Path("data/tmp/order-audit.csv"))
    parser.add_argument("--report", type=Path, default=Path("data/tmp/order-audit.json"))
    parser.add_argument("--prediction-offset-s", type=float, default=120.0)
    args = parser.parse_args(argv)
    if args.output == args.report:
        parser.error("--output and --report must be different files")
    executor = PolymarketExecutor(api_file_path=args.creds_file)
    if not executor.creds_valid:
        parser.error("Polymarket L2 API credentials are required")
    log = args.trade_log if args.trade_log.exists() else None
    rows, report = audit(executor.client, RateLimitedRestClient(), log, args.prediction_offset_s)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
