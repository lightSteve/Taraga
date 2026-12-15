"""지난 1년 백테스트. 미리 정한 기법을 하나, 둘, 셋씩 묶어 같은 규칙으로 비교한다.

규칙: 장 마감 자료로 상위 20종목을 고르고 다음 거래일 시가에 산다. 20거래일마다 바꾸되,
시작일 운을 줄이려고 자금을 넷으로 나눠 5거래일 간격으로 교체한다. 거래 비용을 뺀다.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .providers import Row

Matrix = np.ndarray

YEAR = 245
WARMUP = 61
HOLD = 20
TRANCHES = 4
TOP = 20
UNIVERSE = 150
MIN_UNIVERSE = 60
MIN_TURNOVER = 1e9
ROUND_TRIP_COST = 0.0043  # 거래세 0.20% + 수수료 0.03% + 호가 차이 0.20%
RANDOM_RUNS = 400
CURVE_STEP = 5
MAX_MOVE = 0.31

TECHNIQUES: dict[str, tuple[str, str]] = {
    "mom60": ("60일 모멘텀", "최근 60거래일 동안 많이 오른 종목"),
    "mom20": ("20일 모멘텀", "최근 20거래일 동안 많이 오른 종목"),
    "trend": ("이평선 위", "주가가 20일·60일 평균보다 높은 종목"),
    "high": ("신고가 근접", "60일 최고가에 가까운 종목"),
    "dip": ("단기 낙폭", "최근 5거래일 동안 많이 내린 종목"),
    "surge": ("거래대금 급증", "5일 평균 거래대금이 60일 평균보다 늘어난 종목"),
    "calm": ("저변동성", "60일 주가 변동이 작은 종목"),
    "foreign": ("외국인 매수", "20일 외국인 순매수 비중이 큰 종목"),
    "inst": ("기관 매수", "20일 기관 순매수 비중이 큰 종목"),
    "smart5": ("5일 동반 수급", "5일 외국인+기관 순매수 비중이 큰 종목"),
}
FLOW_TECHNIQUES = ("foreign", "inst", "smart5")


@dataclass(frozen=True)
class Panel:
    """행은 거래일, 열은 종목."""

    days: list[str]
    codes: list[str]
    open: Matrix
    close: Matrix
    value: Matrix
    foreign: Matrix
    inst: Matrix
    cap: Matrix  # 오늘 시가총액을 주가 변화로 되돌린 그날의 추정치


def build_panel(history: dict[str, list[Row]], caps: dict[str, float], flows: dict[str, list[Row]]) -> Panel:
    counts: dict[str, int] = {}
    for rows in history.values():
        for r in rows:
            counts[r["d"]] = counts.get(r["d"], 0) + 1
    # 일부 종목에만 있는 날짜는 거래일로 보지 않는다.
    days = sorted(d for d, n in counts.items() if n >= max(counts.values()) * 0.5)
    codes, at = sorted(history), {d: n for n, d in enumerate(days)}
    blank = np.full((len(days), len(codes)), np.nan)
    opens, closes, values, foreign, inst = (blank.copy() for _ in range(5))
    for s, code in enumerate(codes):
        for r in history[code]:
            if (t := at.get(r["d"])) is not None:
                closes[t, s], values[t, s] = r["c"], r["val"] or 0
                opens[t, s] = r["o"] if r["o"] and r["val"] else np.nan
        for r in flows.get(code, []):
            if (t := at.get(r["d"])) is not None and r["val"] and r["f"] is not None and r["i"] is not None:
                foreign[t, s], inst[t, s] = r["f"] / r["val"], r["i"] / r["val"]
    closes = _fill_forward(closes)
    prev = np.vstack([closes[:1], closes[:-1]])
    opens = np.where(np.isnan(opens), prev, opens)
    cap = closes / closes[-1] * np.array([caps.get(c, 0.0) for c in codes])
    return Panel(days, codes, opens, closes, values, foreign, inst, cap)


def _fill_forward(values: Matrix) -> Matrix:
    out = values.copy()
    for t in range(1, len(out)):
        out[t] = np.where(np.isnan(out[t]), out[t - 1], out[t])
    return out


def signals(p: Panel, t: int) -> dict[str, Matrix]:
    """t일 장 마감까지의 자료만 쓴다. 값이 클수록 조건에 잘 맞는다."""
    c, v = p.close[t - 60:t + 1], p.value[t - 60:t + 1]
    now, moves = c[-1], c[1:] / c[:-1] - 1
    ma20, ma60 = c[-20:].mean(0), c[-60:].mean(0)
    f, i, traded = p.foreign[t - 19:t + 1], p.inst[t - 19:t + 1], v[-20:]

    def share(ratio: Matrix, days: int) -> Matrix:
        return (ratio[-days:] * traded[-days:]).sum(0) / traded[-days:].sum(0)

    with np.errstate(all="ignore"):
        return {
            "mom60": now / c[0] - 1, "mom20": now / c[-21] - 1,
            "trend": np.minimum(now / ma20, ma20 / ma60) - 1, "high": now / c.max(0),
            "dip": -(now / c[-6] - 1), "surge": v[-5:].mean(0) / v[-60:].mean(0), "calm": -moves.std(0),
            "foreign": share(f, 20), "inst": share(i, 20), "smart5": share(f + i, 5),
        }


def eligible(p: Panel, t: int) -> Matrix:
    """그날 시점의 시가총액 상위 종목 중 실제로 거래되던 것. 기준가가 바뀐 구간은 뺀다."""
    c, v = p.close[t - 60:t + 1], p.value[t - 60:t + 1]
    with np.errstate(all="ignore"):
        moves = np.abs(c[1:] / c[:-1] - 1)
    ok = ~np.isnan(c).any(0) & ~np.isnan(v).any(0) & (v[-1] > 0) & (np.nan_to_num(moves, nan=9).max(0) <= MAX_MOVE)
    ok &= np.nan_to_num(v[-20:]).mean(0) >= MIN_TURNOVER
    order = np.argsort(np.where(ok, -p.cap[t], np.inf), kind="stable")[:UNIVERSE]
    keep = np.zeros(len(p.codes), bool)
    keep[order] = True
    return keep & ok


def percentile(values: Matrix, mask: Matrix) -> Matrix:
    """대상 종목 안에서 0~1 순위. 같은 값은 평균 순위를 준다."""
    out = np.full(len(values), np.nan)
    picked = values[mask]
    ordered = np.sort(picked)
    low, high = np.searchsorted(ordered, picked, "left"), np.searchsorted(ordered, picked, "right") - 1
    out[mask] = (low + high) / 2 / max(len(picked) - 1, 1)
    return out


Picker = Callable[[int], np.ndarray]


def simulate(p: Panel, start: int, pick: Picker, cost: float) -> Matrix:
    """start일 시가를 1로 둔 시가 기준 자산 곡선. pick(t)은 t일 마감 후 고른 종목 번호다."""
    end = len(p.days) - 1
    total = np.zeros(end - start + 1)
    for tranche in range(TRANCHES):
        first = start + (tranche * HOLD // TRANCHES or HOLD)
        entries = [start, *range(first, end, HOLD)]
        worth, held, curve = 1.0, np.array([], int), np.ones(end - start + 1)
        for n, entry in enumerate(entries):
            leave = entries[n + 1] if n + 1 < len(entries) else end
            names = pick(entry - 1)
            kept = len(np.intersect1d(names, held)) / max(len(names), 1)
            worth *= 1 - cost * (1 - kept) * (0.5 if n == 0 else 1)
            path = (p.open[entry:leave + 1][:, names] / p.open[entry, names]).mean(1) if len(names) else np.ones(leave - entry + 1)
            curve[entry - start:leave - start + 1] = worth * path
            worth, held = worth * path[-1], names
        total += curve
    return total / TRANCHES


def drawdown(curve: Matrix) -> float:
    return float((curve / np.maximum.accumulate(curve) - 1).min())


def _stats(curve: Matrix, base: Matrix) -> Row:
    mid = len(curve) // 2
    relative = curve / base
    weekly = relative[::CURVE_STEP]
    moves = curve[1:] / curve[:-1] - 1
    spread = moves.std()
    return {
        "ret": float(curve[-1] - 1), "excess": float(curve[-1] - base[-1]),
        "first": float(curve[mid] - base[mid]), "second": float(curve[-1] / curve[mid] - base[-1] / base[mid]),
        "mdd": drawdown(curve), "sharpe": float(moves.mean() / spread * math.sqrt(YEAR)) if spread else 0.0,
        "win": float((weekly[1:] > weekly[:-1]).mean()),
    }


def _sample(values: Matrix) -> list[float]:
    """화면에 그릴 만큼만 남긴다. 마지막 값은 항상 포함한다."""
    return [round(float(v), 4) for v in (*values[:-1:CURVE_STEP], values[-1])]


def run(p: Panel, index: dict[str, float], seed: int = 7) -> Row | None:
    start = max(WARMUP, len(p.days) - 1 - YEAR)
    if len(p.days) - 1 - start < HOLD * 4:
        return None
    dates = sorted({start - 1, *(start - 1 + (k * HOLD // TRANCHES or HOLD) + n * HOLD
                                 for k in range(TRANCHES) for n in range(len(p.days)))} & set(range(len(p.days) - 1)) | {len(p.days) - 1})
    masks, raw = {t: eligible(p, t) for t in dates}, {t: signals(p, t) for t in dates}
    usable = [name for name in TECHNIQUES if all(
        (~np.isnan(raw[t][name]) & masks[t]).sum() >= MIN_UNIVERSE for t in dates)]
    if not usable:
        return None
    # 모든 기법의 값이 있는 종목만 남겨 같은 후보군에서 비교한다.
    masks = {t: masks[t] & ~np.any([np.isnan(raw[t][name]) for name in usable], axis=0) for t in dates}
    if min(m.sum() for m in masks.values()) < MIN_UNIVERSE:
        return None
    ranks = {t: {name: percentile(raw[t][name], masks[t]) for name in usable} for t in dates}

    def picker(combo: tuple[str, ...]) -> Picker:
        def pick(t: int) -> np.ndarray:
            score = sum(ranks[t][name] for name in combo)
            return np.argsort(-np.nan_to_num(score, nan=-1), kind="stable")[:TOP]
        return pick

    base = simulate(p, start, lambda t: np.flatnonzero(masks[t]), 0.0)
    rng, lucky = np.random.default_rng(seed), []
    for _ in range(RANDOM_RUNS):
        lucky.append(simulate(p, start, lambda t: rng.choice(np.flatnonzero(masks[t]), TOP, replace=False), ROUND_TRIP_COST)[-1] - 1)
    combos = [c for size in (1, 2, 3) for c in combinations(usable, size)]
    last, rows = len(p.days) - 1, []
    for combo in combos:
        curve = simulate(p, start, picker(combo), ROUND_TRIP_COST)
        rows.append({"combo": list(combo), **_stats(curve, base), "curve": _sample(curve),
                     "now": [p.codes[s] for s in picker(combo)(last)]})
    rows.sort(key=lambda r: -r["ret"])
    by_first = sorted(rows, key=lambda r: -r["first"])
    by_second = sorted(rows, key=lambda r: -r["second"])
    top = by_first[:max(1, len(rows) // 10)]
    days = p.days[start:]
    quotes = np.array([index.get(d, np.nan) for d in days])
    has_index = not np.isnan(quotes).any()
    return {
        "from": days[0], "to": days[-1], "days": len(days), "universe": int(min(m.sum() for m in masks.values())),
        "cost": ROUND_TRIP_COST, "hold": HOLD, "top": TOP,
        "techniques": {k: {"name": TECHNIQUES[k][0], "about": TECHNIQUES[k][1]} for k in usable},
        "missing": [TECHNIQUES[k][0] for k in TECHNIQUES if k not in usable],
        "dates": [*days[:-1:CURVE_STEP], days[-1]], "rows": rows,
        "base": {"ret": float(base[-1] - 1), "mdd": drawdown(base), "curve": _sample(base)},
        "index": {"ret": float(quotes[-1] / quotes[0] - 1), "mdd": drawdown(quotes), "curve": _sample(quotes / quotes[0])} if has_index else None,
        "luck": {"median": float(np.median(lucky)), "p95": float(np.quantile(lucky, 0.95)),
                 "beat": int(sum(r["ret"] > np.quantile(lucky, 0.95) for r in rows))},
        "check": {"combo": by_first[0]["combo"], "first": by_first[0]["first"], "second": by_first[0]["second"],
                  "rank": by_second.index(by_first[0]) + 1, "total": len(rows), "group": len(top),
                  "group_first": float(np.mean([r["first"] for r in top])), "group_second": float(np.mean([r["second"] for r in top]))},
    }
