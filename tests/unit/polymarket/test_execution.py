import logging
from types import SimpleNamespace

from py_clob_client_v2.client import ClobClient as RealClobClient
from py_clob_client_v2.clob_types import BuilderConfig

from arbitrage_poly.apps import execute_order, market_order
from arbitrage_poly.polymarket import execution as exec_mod
from arbitrage_poly.polymarket.execution import (
    PolymarketExecutor,
    _floor_to_tick,
    _optional_builder_kwargs,
    load_api_credentials,
)
from arbitrage_poly.polymarket.models import MarketLookupResult


def test_load_api_credentials_reads_json_and_key_value_formats(tmp_path) -> None:
    json_file = tmp_path / "creds.json"
    json_file.write_text('{"API Key": "k", "Address": "0xabc"}', encoding="utf-8")
    assert load_api_credentials(json_file) == {"API Key": "k", "Address": "0xabc"}

    text_file = tmp_path / "api"
    text_file.write_text("API Key:\nkey-1\nAPI Secret:\nsecret-1\n", encoding="utf-8")
    assert load_api_credentials(text_file) == {"API Key": "key-1", "API Secret": "secret-1"}

    assert load_api_credentials(tmp_path / "missing.json") == {}


def test_floor_to_tick_never_rounds_up() -> None:
    assert _floor_to_tick(0.5600044800358403) == 0.56
    assert _floor_to_tick(0.569999) == 0.56
    assert _floor_to_tick(0.57) == 0.57


def test_execute_order_dry_run_does_not_create_executor(monkeypatch, capsys) -> None:
    def fail(*args, **kwargs):
        raise AssertionError("executor must not be created in dry run")

    monkeypatch.setattr(execute_order, "PolymarketExecutor", fail)
    execute_order.main(["--token-id", "tok", "--price", "0.55", "--quantity", "5", "--side", "BUY"])
    assert "Dry run only" in capsys.readouterr().out


def test_market_order_dry_run_prices_above_best_ask(monkeypatch, capsys) -> None:
    class _Market:
        up_token_id = "up-token"
        down_token_id = "down-token"
        question = "BTC up or down?"

    class _Discovery:
        def __init__(self, **kwargs) -> None:
            pass

        def find_market_for_window(self, **kwargs):
            return MarketLookupResult(status="found", market=_Market())

    def fail(*args, **kwargs):
        raise AssertionError("executor must not be created in dry run")

    monkeypatch.setattr(market_order, "GammaMarketDiscovery", _Discovery)
    monkeypatch.setattr(market_order, "_best_ask", lambda client, token_id: 0.62)
    monkeypatch.setattr(market_order, "PolymarketExecutor", fail)

    assert market_order.main(["--side", "DOWN", "--quantity", "10"]) == 0
    out = capsys.readouterr().out
    assert "token_id=down-token" in out
    assert "price=0.63" in out
    assert "shares=15.87" in out
    assert "Dry run only" in out


def test_optional_builder_kwargs_unset_valid_and_invalid(monkeypatch, caplog) -> None:
    monkeypatch.delenv("POLYMARKET_BUILDER_CODE", raising=False)
    assert _optional_builder_kwargs(RealClobClient) == {}

    monkeypatch.setenv("POLYMARKET_BUILDER_CODE", "   ")
    assert _optional_builder_kwargs(RealClobClient) == {}

    upper = "0x" + ("A1B2C3D4" * 8)
    monkeypatch.setenv("POLYMARKET_BUILDER_CODE", f"  {upper} ")
    res = _optional_builder_kwargs(RealClobClient)
    assert isinstance(res.get("builder_config"), BuilderConfig)
    assert res["builder_config"].builder_code == upper.lower()

    for bad in ("0x" + ("0" * 64), "0x1234", "ab" * 32, "0x" + ("g" * 64)):
        caplog.clear()
        monkeypatch.setenv("POLYMARKET_BUILDER_CODE", bad)
        with caplog.at_level(logging.WARNING):
            assert _optional_builder_kwargs(RealClobClient) == {}
        assert any("polymarket_executor_invalid_builder_code" in r.message for r in caplog.records)


def test_polymarket_executor_attaches_builder_config_only_with_l2_creds(monkeypatch) -> None:
    captured: list[dict] = []

    def fake_client(host, **kwargs):
        captured.append({"host": host, **kwargs})
        return SimpleNamespace(creds=kwargs.get("creds"))

    monkeypatch.setattr(exec_mod, "ClobClient", fake_client)
    monkeypatch.setenv("POLYMARKET_PRIVATE_KEY", "0x" + ("ab" * 32))
    monkeypatch.setenv("POLYMARKET_ADDRESS", "0x863DB57D4a54fA306091D53B4Fe19f1611221Be8")
    valid = "0x" + ("de" * 32)
    monkeypatch.setenv("POLYMARKET_BUILDER_CODE", valid)

    # Without L2 creds -> builder_config must not be injected
    for k in (
        "POLYMARKET_API_KEY",
        "POLYMARKET_KEY",
        "API_KEY",
        "POLYMARKET_API_SECRET",
        "POLYMARKET_PASSPHRASE",
    ):
        monkeypatch.delenv(k, raising=False)
    PolymarketExecutor()
    assert "builder_config" not in captured[-1]

    # With L2 creds -> builder_config is passed
    monkeypatch.setenv("POLYMARKET_API_KEY", "k")
    monkeypatch.setenv("POLYMARKET_API_SECRET", "s")
    monkeypatch.setenv("POLYMARKET_PASSPHRASE", "p")
    PolymarketExecutor()
    assert isinstance(captured[-1].get("builder_config"), BuilderConfig)
    assert captured[-1]["builder_config"].builder_code == valid
