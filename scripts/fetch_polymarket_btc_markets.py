"""Fetch resolved BTC five-minute market outcomes from the Polymarket Gamma API."""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from arbitrage_poly.polymarket.rest import RateLimitedRestClient

GAMMA_EVENTS_URL = "https://gamma-api.polymarket.com/events"
BTC_FIVE_MINUTE_SERIES_ID = "10684"
WINDOW = timedelta(minutes=5)
PAGE_SIZE = 100
SLUG = re.compile(r"btc-updown-5m-(\d+)\Z")


def _json_list(value: object) -> list[Any]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, list):
        raise ValueError("Gamma outcome field must be a JSON array")
    return value


def fetch_markets(
    client: RateLimitedRestClient, start: date, end: date
) -> tuple[list[dict[str, object]], int]:
    if end < start:
        raise ValueError("end date is before start date")
    first = datetime.combine(start, time.min, tzinfo=UTC)
    exclusive_end = datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC)
    expected = int((exclusive_end - first) / WINDOW)
    records: dict[int, dict[str, object]] = {}
    day = first
    while day < exclusive_end:
        day_end = day + timedelta(days=1)
        offset = 0
        while True:
            events = client.get(
                GAMMA_EVENTS_URL,
                {
                    "series_id": BTC_FIVE_MINUTE_SERIES_ID,
                    "closed": "true",
                    "end_date_min": (day + WINDOW).isoformat().replace("+00:00", "Z"),
                    "end_date_max": day_end.isoformat().replace("+00:00", "Z"),
                    "order": "endDate",
                    "ascending": "true",
                    "limit": PAGE_SIZE,
                    "offset": offset,
                },
            )
            if not isinstance(events, list):
                raise ValueError("Gamma events response must be an array")
            for event in events:
                if not isinstance(event, dict):
                    raise ValueError("Gamma event is not an object")
                match = SLUG.fullmatch(str(event.get("slug", "")))
                if match is None:
                    raise ValueError(f"unexpected Gamma series event: {event.get('slug')!r}")
                start_s = int(match.group(1))
                window_start = datetime.fromtimestamp(start_s, tz=UTC)
                if not day <= window_start < day_end or start_s % 300 != 0:
                    raise ValueError(
                        f"event outside requested five-minute windows: {event['slug']}"
                    )
                expected_end = window_start + WINDOW
                actual_end = datetime.fromisoformat(str(event["endDate"]).replace("Z", "+00:00"))
                if actual_end != expected_end:
                    raise ValueError(f"event end does not match slug: {event['slug']}")
                markets = event.get("markets")
                if not isinstance(markets, list) or len(markets) != 1:
                    raise ValueError(f"expected exactly one market for {event['slug']}")
                market = markets[0]
                if not isinstance(market, dict):
                    raise ValueError(f"invalid market for {event['slug']}")
                if event.get("closed") is not True or market.get("closed") is not True:
                    raise ValueError(f"Gamma returned an open market for {event['slug']}")
                outcomes = _json_list(market.get("outcomes"))
                prices = _json_list(market.get("outcomePrices"))
                if outcomes != ["Up", "Down"] or len(prices) != 2:
                    raise ValueError(f"unexpected market outcomes for {event['slug']}")
                token_ids = _json_list(market.get("clobTokenIds"))
                if len(token_ids) != 2 or any(not str(token_id) for token_id in token_ids):
                    raise ValueError(f"unexpected CLOB token IDs for {event['slug']}")
                status = str(market.get("umaResolutionStatus", "")).lower()
                up, down = str(prices[0]), str(prices[1])
                if status == "resolved" and (up, down) not in {("1", "0"), ("0", "1")}:
                    raise ValueError(f"resolved market has ambiguous outcome: {event['slug']}")
                if start_s in records:
                    raise ValueError(f"duplicate market window: {event['slug']}")
                records[start_s] = {
                    "slug": event["slug"],
                    "market_id": str(market["id"]),
                    "condition_id": str(market.get("conditionId", "")),
                    "clob_token_ids": [str(token_id) for token_id in token_ids],
                    "endDate": expected_end.isoformat().replace("+00:00", "Z"),
                    "event_start_time": market.get("eventStartTime"),
                    "closed": True,
                    "resolution_status": status,
                    "outcome_up": up,
                    "outcome_down": down,
                    "tick_size": market.get("orderPriceMinTickSize"),
                    "min_order_size": market.get("orderMinSize"),
                    "fee_enabled": market.get("feesEnabled"),
                    "maker_base_fee": market.get("makerBaseFee"),
                    "taker_base_fee": market.get("takerBaseFee"),
                    "fee_type": market.get("feeType"),
                    "fee_schedule": market.get("feeSchedule"),
                }
            offset += len(events)
            if len(events) < PAGE_SIZE:
                break
        print(
            f"Gamma: {day.date()} fetched {offset} events ({len(records)}/{expected})", flush=True
        )
        day = day_end
    return [records[key] for key in sorted(records)], expected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", required=True, type=date.fromisoformat)
    parser.add_argument("--end-date", required=True, type=date.fromisoformat)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    records, expected = fetch_markets(RateLimitedRestClient(), args.start_date, args.end_date)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    partial = args.output.with_name(args.output.name + ".part")
    partial.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    partial.replace(args.output)
    resolved = sum(
        record["closed"]
        and record["resolution_status"] == "resolved"
        and (record["outcome_up"], record["outcome_down"]) in {("1", "0"), ("0", "1")}
        for record in records
    )
    print(f"Markets: {len(records)}/{expected} windows found, {resolved} resolved: {args.output}")
    if len(records) < expected:
        starts = {int(str(record["slug"]).split("-")[-1]) for record in records}
        first = int(datetime.combine(args.start_date, time.min, tzinfo=UTC).timestamp())
        missing = [
            datetime.fromtimestamp(ts, tz=UTC).isoformat()
            for ts in range(first, first + expected * 300, 300)
            if ts not in starts
        ]
        print(f"Missing {len(missing)} windows (first 10): {missing[:10]}")


if __name__ == "__main__":
    main()
