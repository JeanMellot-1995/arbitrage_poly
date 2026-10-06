"""Validate Gamma market ingestion before scoring official outcomes."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from scripts import fetch_polymarket_btc_markets as fetcher


def _event(start: datetime, prices: list[str], *, status: str = "resolved") -> dict:
    return {
        "slug": f"btc-updown-5m-{int(start.timestamp())}",
        "endDate": (start + timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
        "closed": True,
        "markets": [
            {
                "id": str(int(start.timestamp())),
                "conditionId": "0xcondition",
                "closed": True,
                "umaResolutionStatus": status,
                "outcomes": json.dumps(["Up", "Down"]),
                "outcomePrices": json.dumps(prices),
                "clobTokenIds": json.dumps(["up-token", "down-token"]),
                "eventStartTime": start.isoformat().replace("+00:00", "Z"),
                "orderPriceMinTickSize": 0.001,
                "orderMinSize": 5,
                "feesEnabled": True,
                "makerBaseFee": 1000,
                "takerBaseFee": 1000,
                "feeType": "crypto_fees_v2",
                "feeSchedule": {"exponent": 1, "rate": 0.07, "takerOnly": True},
            }
        ],
    }


class StubClient:
    def __init__(self, pages: list[list[dict]]) -> None:
        self.pages = iter(pages)
        self.params: list[dict] = []

    def get(self, _url: str, params: dict) -> list[dict]:
        self.params.append(params)
        return next(self.pages)


def test_fetch_markets_paginates_and_preserves_official_outcomes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(fetcher, "PAGE_SIZE", 1)
    first = datetime(2026, 9, 12, tzinfo=UTC)
    client = StubClient(
        [[_event(first, ["1", "0"])], [_event(first + timedelta(minutes=5), ["0", "1"])], []]
    )

    rows, expected = fetcher.fetch_markets(client, date(2026, 9, 12), date(2026, 9, 12))

    assert expected == 288
    assert [row["outcome_up"] for row in rows] == ["1", "0"]
    assert rows[0]["clob_token_ids"] == ["up-token", "down-token"]
    assert rows[0]["tick_size"] == 0.001
    assert rows[0]["min_order_size"] == 5
    assert rows[0]["fee_schedule"]["rate"] == 0.07
    assert [params["offset"] for params in client.params] == [0, 1, 2]
    assert client.params[0]["end_date_min"] == "2026-09-12T00:05:00Z"
    assert client.params[0]["end_date_max"] == "2026-09-13T00:00:00Z"


def test_fetch_markets_rejects_ambiguous_resolution():
    client = StubClient([[_event(datetime(2026, 9, 12, tzinfo=UTC), ["0.5", "0.5"])]])

    with pytest.raises(ValueError, match="ambiguous outcome"):
        fetcher.fetch_markets(client, date(2026, 9, 12), date(2026, 9, 12))


def test_fetch_markets_resets_pagination_each_day():
    first = datetime(2026, 9, 12, tzinfo=UTC)
    client = StubClient(
        [[_event(first, ["1", "0"])], [_event(first + timedelta(days=1), ["0", "1"])]]
    )

    rows, expected = fetcher.fetch_markets(client, date(2026, 9, 12), date(2026, 9, 13))

    assert expected == 576
    assert len(rows) == 2
    assert [params["offset"] for params in client.params] == [0, 0]
    assert client.params[1]["end_date_min"] == "2026-09-13T00:05:00Z"


def test_fetch_markets_does_not_score_unresolved_market():
    client = StubClient(
        [[_event(datetime(2026, 9, 12, tzinfo=UTC), ["0.5", "0.5"], status="disputed")]]
    )

    rows, _ = fetcher.fetch_markets(client, date(2026, 9, 12), date(2026, 9, 12))

    assert rows[0]["resolution_status"] == "disputed"
