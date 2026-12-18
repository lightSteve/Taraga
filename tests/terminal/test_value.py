import pandas as pd
import pytest

from terminal import dca, indicators, value
from terminal.master import Stock
from terminal.providers import ProviderError, fundamentals
from terminal.providers.fundamentals import parse

RAW = {"as_of": "20260930", "income": 1000.0, "revenue": 8000.0, "equity": 10000.0, "total_equity": 10000.0,
       "liabilities": 4000.0, "current_assets": 3000.0, "current_liabilities": 1500.0, "years": []}
PEERS = {"per": 20.0, "pbr": 2.0, "own": True}


def test_metrics_and_full_score():
    m = value.metrics(RAW, 90, 10)
    assert (m["eps"], m["bps"], m["per"], m["pbr"]) == (100, 1000, 0.9, 0.09)
    assert (m["debt"], m["current"], m["margin"]) == (0.4, 2.0, 0.125)
    s = value.score(m, PEERS)
    assert s["parts"] == {"per": 1.5, "pbr": 1.5, "margin": 0.75, "health": 1.0}
    assert (s["total"], s["grade"]) == (4.8, "A+")


def test_expensive_stock_gets_no_valuation_points():
    s = value.score(value.metrics(RAW, 5000, 10), PEERS)
    assert (s["parts"]["per"], s["parts"]["pbr"]) == (0.0, 0.0)


def test_loss_scores_zero_and_has_no_fair_value():
    m = value.metrics({**RAW, "income": -500.0}, 900, 10)
    assert m["per"] is None and m["loss"]
    assert value.score(m, PEERS)["parts"]["per"] == 0.0
    assert value.fair_values(m, PEERS, 900) is None


def test_banks_are_scored_on_the_items_they_have():
    m = value.metrics({**RAW, "revenue": None, "current_assets": None, "current_liabilities": None}, 90, 10)
    s = value.score(m, PEERS)
    assert s["parts"]["health"] is None and s["parts"]["margin"] is None
    assert s["total"] == 5.0


def test_fair_value_is_the_middle_of_three_models():
    fair = value.fair_values(value.metrics(RAW, 1000, 10), PEERS, 1000)
    assert fair["models"]["roe"] == pytest.approx(1250)
    assert fair["models"]["graham"] == pytest.approx(1500)
    assert fair["models"]["peer"] == pytest.approx(2000)
    assert (fair["mid"], fair["gap"]) == (pytest.approx(1500), pytest.approx(0.5))


def test_small_sectors_fall_back_to_the_whole_market():
    many = [("반도체", {"per": float(n), "pbr": 1.0}) for n in range(1, 6)]
    peers = value.peer_medians([*many, ("조선", {"per": 100.0, "pbr": 9.0})])
    assert peers["반도체"] == {"per": 3.0, "pbr": 1.0, "own": True}
    assert peers["조선"]["own"] is False and peers["조선"]["per"] == 3.5


def frames(quarters, incomes):
    index = pd.to_datetime(quarters)
    income = pd.DataFrame([incomes, [100.0] * len(quarters)], index=["Net Income", "Operating Revenue"], columns=index)
    balance = pd.DataFrame([[500.0] * len(quarters)], index=["Stockholders Equity"], columns=index)
    return income, balance, pd.DataFrame([[40.0]], index=["Net Income"], columns=pd.to_datetime(["2025-12-31"]))


def test_statements_sum_four_consecutive_quarters():
    days = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]
    found = parse(*frames(days, [4.0, 3.0, 2.0, 1.0, 99.0]))
    assert (found["as_of"], found["income"], found["revenue"], found["liabilities"]) == ("20260930", 10.0, 400.0, None)
    assert found["years"] == [{"y": "2025", "revenue": None, "operating": None, "income": 40.0}]


def test_statements_without_a_revenue_line_still_give_earnings():
    days = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"]
    income, balance, yearly = frames(days, [4.0, 3.0, 2.0, 1.0])
    found = parse(income.drop(index="Operating Revenue"), balance, yearly)
    assert (found["income"], found["revenue"]) == (10.0, None)


def test_missing_quarter_is_not_summed():
    days = ["2026-09-30", "2026-06-30", "2025-12-31", "2025-09-30"]
    assert parse(*frames(days, [4.0, 3.0, 2.0, 1.0])) is None


def bars(moves, volume=100.0):
    price, rows = 1000.0, []
    for n, move in enumerate(moves):
        price *= 1 + move
        up = move > 0
        rows.append({"d": f"{n:08d}", "c": price, "h": price * (1.0 if up else 1.01), "l": price * (0.99 if up else 1.0), "vol": volume})
    return rows


def test_volume_signal_follows_steady_moves_and_skips_splits():
    up, down = indicators.volume_signal(bars([0.01] * 30)), indicators.volume_signal(bars([-0.01] * 30))
    assert (up["side"], round(up["rsi"]), round(up["mfi"]), round(up["cmf"], 2)) == ("in", 100, 100, 1.0)
    assert (down["side"], round(down["rsi"]), round(down["cmf"], 2)) == ("out", 0, -1.0)
    assert indicators.volume_signal(bars([0.01] * 10)) is None
    assert indicators.volume_signal(bars([0.01] * 20 + [-0.8] + [0.01] * 9)) is None


def test_monthly_buying():
    assert dca.simulate([100.0, 50.0]) == [1.0, 0.75]
    months = [f"2025{m:02d}" for m in range(1, 13)]
    result = dca.compare(months, {"종목": [None] * 4 + [10.0] * 8, "코스피": [1.0] * 12}, 1)
    assert result["count"] == 8 and result["months"][0] == "202505"
    assert dca.compare(months, {"종목": [None] * 8 + [10.0] * 4}, 1) is None


async def test_monthly_prices_are_converted_to_won_and_gaps_are_reported(monkeypatch):
    stock = Stock("005930", "삼성전자", "KOSPI", "전기·전자", 1e15)
    days = pd.to_datetime(["2026-11-01", "2026-12-01"])
    close = pd.DataFrame({"005930.KS": [1.0, None], "^KS11": [1.0, 2.0], "^GSPC": [10.0, 20.0], "KRW=X": [1400.0, 1500.0]}, index=days)
    monkeypatch.setattr(fundamentals, "_monthly", lambda symbols: close)
    months, series = await fundamentals.fetch_monthly(stock)
    assert months == ["202611", "202612"]
    assert series["삼성전자"] == [1.0, None] and series["S&P 500 (원화)"] == [14000.0, 30000.0]
    monkeypatch.setattr(fundamentals, "_monthly", lambda symbols: close.drop(columns="KRW=X"))
    with pytest.raises(ProviderError, match="KRW=X"):
        await fundamentals.fetch_monthly(stock)
