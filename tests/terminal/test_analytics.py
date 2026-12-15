import pytest
from conftest import make_rows

from terminal import analytics as a


def test_streak_counts_only_the_latest_run():
    assert a.streak([1, -1, 2, 3]) == 2
    assert a.streak([1, -1, -2]) == -2
    assert a.streak([1, 0]) == 0
    assert a.streak([]) == 0


def test_period_return_ignores_windows_with_a_base_price_change():
    rows = make_rows(10)
    split = [*rows[:5], *({**r, "c": r["c"] / 5} for r in rows[5:])]
    assert a.period_return(rows, 5) == pytest.approx(1.002**5 - 1)
    assert a.period_return(split, 9) is None
    assert a.period_return(rows, 10) is None


def test_summary_reports_net_and_share_of_turnover():
    summary = a.summarize_flows(make_rows(30))
    five = summary["periods"]["5"]
    assert five["f"] == pytest.approx(5e9)
    assert five["fi_ratio"] == pytest.approx(0.15)
    assert summary["streak"]["p"] == -30
    assert "60" not in summary["periods"]


def test_summary_is_none_without_flow_data():
    assert a.summarize_flows([{**r, "f": None} for r in make_rows(30)]) is None


def test_ranks_span_zero_to_hundred_and_share_ties():
    assert a.ranks({"a": 1, "b": 2, "c": 3}) == {"a": 0, "b": 50, "c": 100}
    tied = a.ranks({"a": 1, "b": 1, "c": 3})
    assert tied["a"] == tied["b"] == 25


def test_score_prefers_accumulated_stocks_and_skips_incomplete_ones():
    scores = a.score_universe({"buy": make_rows(40, foreign=0.2, step=0.004), "sell": make_rows(40, foreign=-0.3, step=-0.002),
                               "short": make_rows(5), "noflow": [{**r, "f": None} for r in make_rows(40)]})
    assert set(scores) == {"buy", "sell"}
    assert scores["buy"]["score"] > scores["sell"]["score"]


def test_validation_detects_a_signal_that_really_leads_returns():
    history = {f"s{n}": make_rows(80, foreign=n / 200, step=n / 10000) for n in range(40)}
    result = a.validate_score(history)
    assert result["ic"] > 0.9
    assert result["spread"] > 0


def test_validation_uses_no_future_data():
    """미래 수급만 바꾸면 그 이전 시점의 점수는 그대로여야 한다."""
    rows = make_rows(60)
    changed = [*rows[:40], *({**r, "f": -r["f"] * 9} for r in rows[40:])]
    assert a.factors(rows[:40]) == a.factors(changed[:40])


def test_validation_needs_enough_stocks():
    assert a.validate_score({"a": make_rows(80)}) is None


@pytest.mark.parametrize(("pct", "live", "text"), [(1.0, True, "오르고 있습니다"), (-1.0, False, "내렸습니다"), (0.0, True, "보합입니다")])
def test_market_sentence(pct, live, text):
    assert text in a.describe_market({"f": -3e11, "i": 1e11, "p": 2e11}, pct, live)


def test_stock_sentences_name_buyer_seller_and_streak():
    text = " ".join(a.describe_stock(make_rows(70)))
    assert "외국인이 50억원 사고 개인이" in text
    assert "외국인이 70거래일 연속 순매수" in text
