import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbitrage_poly.apps import order_audit


def test_logged_ids_exclude_dry_runs_and_reject_malformed_sent(tmp_path: Path):
    path = tmp_path / "trades.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["status", "detail"])
        writer.writeheader()
        writer.writerow({"status": "dry_run", "detail": ""})
        writer.writerow({"status": "sent", "detail": "{'orderID': 'abc'}"})
    assert set(order_audit._logged_orders(path)) == {"abc"}
    path.write_text("status,detail\nsent,invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid sent order"):
        order_audit._logged_orders(path)


def test_audit_tracks_fill_and_official_outcome_separately(monkeypatch):
    start = 1_800_000_000
    end_date = order_audit.datetime.fromtimestamp(start + 300, order_audit.UTC).isoformat()

    class Rest:
        def get(self, url, params):
            assert params == {"slug": f"btc-updown-5m-{start}"}
            return [
                {
                    "slug": f"btc-updown-5m-{start}",
                    "markets": [
                        {
                            "slug": f"btc-updown-5m-{start}",
                            "endDate": end_date,
                            "clobTokenIds": ["up-token", "down-token"],
                            "outcomes": ["Up", "Down"],
                            "outcomePrices": ["1", "0"],
                            "closed": True,
                        }
                    ],
                }
            ]

    class Client:
        creds = SimpleNamespace(api_key="my-key")

        def get_open_orders(self):
            return [{"id": "pending"}]

        def get_trades(self):
            return [
                {
                    "owner": "my-key",
                    "taker_order_id": "filled",
                    "asset_id": "up-token",
                    "side": "BUY",
                    "size": "5",
                    "price": "0.6",
                    "maker_orders": [{"owner": "someone-else", "order_id": "counterparty"}],
                }
            ]

        def get_order(self, order_id):
            assert order_id != "counterparty"
            return {
                "id": order_id,
                "asset_id": "up-token",
                "side": "BUY",
                "status": "LIVE" if order_id == "pending" else "MATCHED",
                "original_size": "5",
                "size_matched": "0" if order_id == "pending" else "5",
                "price": "0.6",
            }

    monkeypatch.setattr(order_audit, "fetch_klines_1s", lambda *args: iter(()))
    monkeypatch.setattr(
        order_audit,
        "evaluate_windows",
        lambda *args: iter(
            [
                {
                    "window_start_utc": order_audit.datetime.fromtimestamp(
                        start, order_audit.UTC
                    ).isoformat(),
                    "side": "UP",
                    "prob_up": 0.7,
                    "exclusion_reason": "",
                }
            ]
        ),
    )
    rows, report = order_audit.audit(Client(), Rest(), None, 120)
    assert rows == []
    assert report["orders_retrieved"] == 0
    assert report["orders_excluded_no_btc_5m_market"] == 2
    assert report["fill_counts"] == {}
    assert report["oracle_vs_market_scored_orders"] == 0


@pytest.mark.parametrize(
    ("oracle_side", "prob_up", "oracle_price"),
    [("UP", 0.7, 0.7), ("DOWN", 0.3, 0.7)],
)
def test_closed_order_missing_from_clob_is_reconstructed_from_log_and_trades(
    tmp_path: Path, monkeypatch, oracle_side: str, prob_up: float, oracle_price: float
):
    start = 1_800_000_000
    path = tmp_path / "trades.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=["status", "detail", "window_start_utc", "token_id", "shares"]
        )
        writer.writeheader()
        writer.writerow(
            {
                "status": "sent",
                "detail": "{'orderID': 'expired'}",
                "window_start_utc": order_audit.datetime.fromtimestamp(
                    start, order_audit.UTC
                ).isoformat(),
                "token_id": "up-token",
                "shares": "5",
            }
        )

    class Client:
        creds = SimpleNamespace(api_key="my-key")

        def get_open_orders(self):
            return []

        def get_trades(self):
            return [
                {
                    "owner": "my-key",
                    "taker_order_id": "expired",
                    "asset_id": "up-token",
                    "side": "BUY",
                    "size": "2",
                    "price": "0.6",
                    "market": "condition-1",
                    "maker_orders": [],
                },
                {
                    "owner": "my-key",
                    "taker_order_id": "other",
                    "asset_id": "down-token",
                    "side": "BUY",
                    "size": "3",
                    "price": "0.4",
                    "market": "condition-1",
                    "maker_orders": [],
                },
            ]

        def get_order(self, order_id):
            return None

    class Rest:
        def get(self, url, params):
            return [
                {
                    "slug": f"btc-updown-5m-{start}",
                    "markets": [
                        {
                            "slug": f"btc-updown-5m-{start}",
                            "endDate": order_audit.datetime.fromtimestamp(
                                start + 300, order_audit.UTC
                            ).isoformat(),
                            "clobTokenIds": ["up-token", "down-token"],
                            "outcomes": ["Up", "Down"],
                            "outcomePrices": ["1", "0"],
                            "closed": True,
                        }
                    ],
                }
            ]

    monkeypatch.setattr(order_audit, "fetch_klines_1s", lambda *args: iter(()))
    monkeypatch.setattr(
        order_audit,
        "evaluate_windows",
        lambda *args: iter(
            [
                {
                    "window_start_utc": order_audit.datetime.fromtimestamp(
                        start, order_audit.UTC
                    ).isoformat(),
                    "side": oracle_side,
                    "prob_up": prob_up,
                    "exclusion_reason": "",
                }
            ]
        ),
    )
    rows, report = order_audit.audit(Client(), Rest(), path, 120)
    by_id = {row["order_id"]: row for row in rows}
    assert by_id["expired"]["fill_category"] == "partially_filled"
    assert by_id["other"]["fill_category"] == "filled_size_unknown"
    assert by_id["expired"]["oracle_correct"] is (oracle_side == "UP")
    assert by_id["other"]["oracle_correct"] is (oracle_side == "UP")
    assert by_id["expired"]["oracle_price"] == pytest.approx(oracle_price)
    assert by_id["other"]["oracle_price"] == pytest.approx(oracle_price)
    assert by_id["other"]["token_side"] == "DOWN"
    assert by_id["expired"]["price"] == "0.6"
    assert report["orders_without_clob_detail"] == 2
    assert report["oracle_scored_windows"] == 1
    assert report["orders_excluded_no_btc_5m_market"] == 0


def test_resolution_requires_closed_unambiguous_market():
    market = {"closed": True, "outcomes": '["Up","Down"]', "outcomePrices": '["0.5","0.5"]'}
    assert order_audit._resolved_outcome(market) == (None, "resolution_unavailable")
    market["outcomePrices"] = '["0","1"]'
    assert order_audit._resolved_outcome(market) == ("DOWN", "")
    market["closed"] = False
    assert order_audit._resolved_outcome(market) == (None, "market_open")
