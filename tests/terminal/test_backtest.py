import numpy as np
import pytest

from terminal import backtest as b


def panel(days=330, stocks=80, drift=None, flows=False, seed=1):
    rng = np.random.default_rng(seed)
    moves = rng.normal(0, 0.01, (days, stocks)) + (0 if drift is None else drift)
    close = 10000 * np.cumprod(1 + moves, axis=0)
    opens = np.vstack([close[:1], close[:-1]])
    value = np.full((days, stocks), 5e9)
    flow = rng.normal(0, 0.1, (days, stocks)) if flows else np.full((days, stocks), np.nan)
    names = [f"{n:06d}" for n in range(stocks)]
    return b.Panel([f"{n:08d}" for n in range(days)], names, opens, close, value, flow, flow, close * 1e6)


@pytest.fixture(autouse=True)
def fewer_random_runs(monkeypatch):
    monkeypatch.setattr(b, "RANDOM_RUNS", 20)


def test_a_persistent_trend_is_found_by_momentum():
    drift = np.linspace(-0.003, 0.003, 80)
    result = b.run(panel(drift=drift), {})
    best, worst = result["rows"][0], result["rows"][-1]
    assert best["excess"] > 0.2 and worst["excess"] < 0
    assert next(r for r in result["rows"] if r["combo"] == ["mom60"])["excess"] > 0.2
    assert next(r for r in result["rows"] if r["combo"] == ["dip"])["excess"] < 0


def test_pure_noise_gives_no_edge_after_costs():
    result = b.run(panel(), {})
    assert abs(np.mean([r["excess"] for r in result["rows"]])) < 0.08


def test_flow_techniques_appear_only_with_flow_data():
    without, with_flows = b.run(panel(), {}), b.run(panel(flows=True), {})
    assert len(without["rows"]) == 7 + 21 + 35
    assert without["missing"] == ["외국인 매수", "기관 매수", "5일 동반 수급"]
    assert len(with_flows["rows"]) == 10 + 45 + 120


def test_signals_do_not_see_the_future():
    p = panel(flows=True)
    before = b.signals(p, 200), b.eligible(p, 200)
    for matrix in (p.open, p.close, p.value, p.foreign, p.inst):
        matrix[201:] *= 3
    after = b.signals(p, 200), b.eligible(p, 200)
    for name in b.TECHNIQUES:
        np.testing.assert_array_equal(before[0][name], after[0][name])
    np.testing.assert_array_equal(before[1], after[1])


def test_orders_fill_at_the_next_open_not_the_signal_close():
    """신호가 난 날 밤의 급등은 수익으로 잡히면 안 된다."""
    p = panel(stocks=2)
    p.open[:], p.close[:] = 100.0, 100.0
    p.open[100:, 0] = 200.0
    asked = []

    def pick(t):
        asked.append(t)
        return np.array([0])

    curve = b.simulate(p, 100, pick, 0.0)
    assert min(asked) == 99
    assert curve[-1] == pytest.approx(1.0)


def test_costs_are_charged_only_on_replaced_stocks():
    p = panel(stocks=4)
    p.open[:] = 100.0
    same = b.simulate(p, 100, lambda t: np.array([0, 1]), 0.01)
    churn = b.simulate(p, 100, lambda t: np.array([0, 1]) if t % 2 else np.array([2, 3]), 0.01)
    assert same[-1] == pytest.approx(0.995)
    assert churn[-1] <= same[-1]


def test_universe_uses_the_market_cap_of_that_day(monkeypatch):
    monkeypatch.setattr(b, "UNIVERSE", 1)
    p = panel(stocks=2)
    p.close[:, 0], p.close[:, 1] = np.linspace(100, 120, 330), np.linspace(140, 110, 330)
    p.cap[:] = p.close
    assert b.eligible(p, 100).tolist() == [False, True]
    assert b.eligible(p, 329).tolist() == [True, False]


def test_panel_fills_halts_and_estimates_past_cap():
    def row(d, c, val):
        return {"d": d, "o": c if val else 0, "c": c, "val": val, "f": None, "i": None}

    history = {"a": [row("1", 10, 5), row("2", 10, 0), row("3", 20, 5)], "b": [row("1", 5, 5), row("3", 5, 5)]}
    p = b.build_panel(history, {"a": 200.0, "b": 50.0}, {"a": [{"d": "3", "val": 10, "f": 2, "i": -1}]})
    assert p.days == ["1", "2", "3"]
    assert p.open[1, 0] == 10
    assert p.close[1, 1] == 5
    assert p.cap[0, 0] == 100
    assert p.foreign[2, 0] == pytest.approx(0.2)


def test_too_little_history_returns_nothing():
    assert b.run(panel(days=100), {}) is None


def test_first_half_winner_is_followed_into_the_second_half():
    check = b.run(panel(), {})["check"]
    assert 1 <= check["rank"] <= check["total"] == 63
