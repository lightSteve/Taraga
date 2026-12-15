import numpy as np
import pandas as pd
import pytest

from terminal import leaders
from terminal.leaders import (
    Panel,
    derive,
    make_panel,
    outcomes,
    signals,
    theme_followers,
)
from terminal.master import parse_themes

DAYS = 80
CODES = ["000010", "000020", "000030", "000040", "000050"]


def flat(codes=CODES, days=DAYS, value=5e10):
    index = [f"d{n:04d}" for n in range(days)]
    close = pd.DataFrame(1000.0, index=index, columns=codes)
    return {"o": close.copy(), "h": close * 1.001, "l": close * 0.999, "c": close, "v": close * 0 + value / 1000}


def move(frames, code, pct, at=-1, surge=1.0):
    """at 날에 pct만큼 올라 고가에 마감하고 그 값을 유지한다."""
    row = len(frames["c"]) + at
    prev = frames["c"][code].iloc[row - 1]
    price = prev * (1 + pct)
    for f in ("o", "h", "l", "c"):
        frames[f].iloc[row:, frames[f].columns.get_loc(code)] = price
    frames["o"].iloc[row, frames["o"].columns.get_loc(code)] = prev
    frames["l"].iloc[row, frames["l"].columns.get_loc(code)] = min(prev, price)
    frames["v"].iloc[row, frames["v"].columns.get_loc(code)] *= surge


def found(frames, themes=None, **flows):
    p = make_panel(frames)
    d = derive(p)
    followers, pairs = theme_followers(d, themes or {})
    return {k: list(f.columns[f.iloc[-1].fillna(False).astype(bool)]) for k, f in signals(p, d, followers, **flows).items()}, pairs


def test_breakout_needs_a_jump_in_turnover():
    frames = flat()
    move(frames, "000010", 0.08, surge=4)
    move(frames, "000020", 0.08, surge=1.5)
    assert found(frames)[0]["breakout"] == ["000010"]


def test_limit_up_is_not_counted_as_a_breakout():
    frames = flat()
    move(frames, "000010", 0.298, surge=5)
    picks = found(frames)[0]
    assert picks["limit"] == ["000010"] and picks["breakout"] == []


def test_partner_is_the_next_strongest_in_the_theme():
    frames = flat()
    for code, pct in (("000010", 0.2), ("000020", 0.05), ("000030", 0.09)):
        move(frames, code, pct, surge=3)
    picks, pairs = found(frames, {"로봇": CODES})
    assert picks["follower"] == ["000030"]
    assert pairs == {"000030": ("로봇", "000010")}


def test_rebound_after_a_sharp_drop():
    frames = flat()
    for n in range(-12, -2):
        move(frames, "000010", 0.03, at=n)
    move(frames, "000010", -0.12, at=-2)
    move(frames, "000010", 0.16, at=-1)
    assert found(frames)[0]["rebound"] == ["000010"]


def test_pullback_waits_for_quiet_days():
    frames = flat()
    move(frames, "000010", 0.25, at=-4, surge=10)
    move(frames, "000010", -0.08, at=-3)
    move(frames, "000010", 0.01, at=-1)
    assert found(frames)[0]["pullback"] == ["000010"]


def test_flow_rule_needs_both_buyers():
    frames = flat()
    for code in ("000010", "000020"):
        move(frames, code, 0.03)
    p = make_panel(frames)
    foreign, inst = p.c * 0 + 4e9, p.c * 0 + 4e9
    inst["000020"] = -1e9
    picks = found(frames, foreign=foreign, inst=inst)[0]
    assert picks["flow"] == ["000010"]
    assert "flow" not in found(frames)[0]


def test_signals_do_not_use_the_future():
    rng = np.random.default_rng(3)
    frames = flat(days=140)
    for n in range(60, 140):
        for code in CODES:
            move(frames, code, float(rng.normal(0, 0.07)), at=n - 140, surge=float(rng.uniform(0.5, 6)))
    themes = {"전체": CODES}
    p = make_panel(frames)
    whole = signals(p, derive(p), theme_followers(derive(p), themes)[0])
    cut = Panel(*(getattr(p, f).iloc[:110] for f in leaders.FIELDS))
    part = signals(cut, derive(cut), theme_followers(derive(cut), themes)[0])
    assert any(f.to_numpy(dtype=bool).any() for f in part.values())
    for name, frame in part.items():
        pd.testing.assert_frame_equal(frame.astype(bool), whole[name].iloc[:110].astype(bool))


def test_outcomes_follow_the_exit_rules():
    frames = flat()
    at = DAYS - 10
    col = 0
    frames["o"].iloc[at + 1, col], frames["l"].iloc[at + 1, col] = 1100.0, 1050.0
    frames["h"].iloc[at + 1, col], frames["c"].iloc[at + 1, col] = 1100.0, 1060.0
    frames["o"].iloc[at + 2, col], frames["l"].iloc[at + 2, col] = 1000.0, 990.0  # 손절가 1045보다 낮게 시작
    p = make_panel(frames)
    result = outcomes(p, derive(p))
    assert result["gap"].iloc[at, col] == pytest.approx(0.10 - leaders.COST)
    assert result["day"].iloc[at, col] == pytest.approx(0.06 - leaders.COST)
    assert result["swing"].iloc[at, col] == pytest.approx(1000 / 1100 - 1 - leaders.COST)


def test_split_days_are_left_out():
    frames = flat()
    move(frames, "000010", -0.8, at=-5)
    p = make_panel(frames)
    result = outcomes(p, derive(p))["day"]["000010"]
    assert np.isnan(result.iloc[-6]) and not np.isnan(result.iloc[10])


def test_panel_round_trip_and_today_row(tmp_path):
    p = make_panel(flat())
    p.save(tmp_path / "panel.npz")
    loaded = Panel.load(tmp_path / "panel.npz")
    pd.testing.assert_frame_equal(loaded.c, p.c, check_names=False, check_index_type=False, check_column_type=False)
    grown = loaded.with_day("d9999", {"000010": {"o": 1, "h": 2, "l": 1, "c": 2, "v": 3}})
    assert grown.end == "d9999" and grown.c["000010"].iloc[-1] == 2 and np.isnan(grown.c["000020"].iloc[-1])
    assert Panel.load(tmp_path / "none.npz") is None
    (tmp_path / "bad.npz").write_bytes(b"broken")
    assert Panel.load(tmp_path / "bad.npz") is None


def test_themes_skip_listing_years_and_wide_groups():
    def line(code, name, stock):
        return f"{code}{name}".ljust(43) + stock.ljust(10)
    rows = [line("001", "로봇", f"00{n:03d}0") for n in range(5)] + [line("002", "2024 신규 상장주", f"00{n:03d}0") for n in range(5)]
    rows += [line("003", "반도체", f"00{n:03d}0") for n in range(60)]
    assert list(parse_themes("\n".join(rows).encode("cp949"), 4, 40)) == ["로봇"]
