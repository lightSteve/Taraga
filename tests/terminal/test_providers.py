import pandas as pd
import pytest

from terminal.providers import ProviderError, yahoo
from terminal.providers.demo import DemoProvider


def frame(symbols):
    days = pd.date_range("2026-12-01", periods=5)
    parts = {s: pd.DataFrame({"Open": 1.0, "High": 2.0, "Low": 1.0, "Close": [10, 11, 12, None, 13], "Volume": 5}, index=days) for s in symbols}
    return pd.concat(parts, axis=1)


async def test_yahoo_uses_the_right_suffix_per_market(monkeypatch, stocks):
    seen = []
    monkeypatch.setattr(yahoo, "_download", lambda symbols, period: seen.extend(symbols) or frame(symbols))
    provider = yahoo.YahooProvider()
    quotes = await provider.quotes([stocks["000010"], stocks["000020"]])
    assert seen == ["000010.KS", "000020.KQ"]
    assert quotes["000010"]["pct"] == pytest.approx((13 / 12 - 1) * 100)
    assert len(await provider.stock_daily(stocks["000010"], "")) == 4
    assert (await provider.market("KOSPI"))["flows"] is None
    assert (await yahoo.fetch_global())[0]["items"][0]["name"] == "S&P 500"


def test_empty_yahoo_response_is_an_error(monkeypatch):
    monkeypatch.setattr(yahoo.yf, "download", lambda *a, **k: pd.DataFrame())
    with pytest.raises(ProviderError):
        yahoo._download(["X"], "1d")


async def test_demo_data_is_repeatable(stocks):
    demo = DemoProvider()
    assert await demo.stock_daily(stocks["000010"], "") == await demo.stock_daily(stocks["000010"], "")
    assert "예시" in demo.label
