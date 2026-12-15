"""수급 분석. 외부 호출 없이 일별 행만 받아 계산하는 순수 함수 모음."""

import math
from collections.abc import Callable, Sequence
from statistics import fmean, stdev

from .providers import Row

PERIODS = (1, 5, 20, 60)
INVESTORS: dict[str, Callable[[Row], float]] = {
    "f": lambda r: r["f"], "i": lambda r: r["i"], "p": lambda r: r["p"], "fi": lambda r: r["f"] + r["i"],
}
NAMES = {"f": "외국인", "i": "기관", "p": "개인"}
DAILY_LIMIT = 0.31  # 가격제한폭(30%)을 넘는 변동은 액면분할 같은 기준가 변경으로 본다
SCORE_WEIGHTS = {"flow5": 0.30, "flow20": 0.20, "persist": 0.15, "momentum": 0.20, "volume": 0.15}
SCORE_LABELS = {"flow5": "5일 수급", "flow20": "20일 수급", "persist": "수급 지속성", "momentum": "가격 추세", "volume": "거래대금 증가"}
MIN_HISTORY = 21
HORIZON = 5
MIN_CROSS_SECTION = 30


def with_flows(rows: Sequence[Row]) -> list[Row]:
    return [r for r in rows if None not in (r["f"], r["i"], r["p"])]


def daily_returns(rows: Sequence[Row]) -> list[float | None]:
    """전일 종가 대비 수익률. 기준가가 바뀐 날은 None."""
    moves = [b["c"] / a["c"] - 1 for a, b in zip(rows, rows[1:], strict=False)]
    return [m if abs(m) <= DAILY_LIMIT else None for m in moves]


def period_return(rows: Sequence[Row], days: int) -> float | None:
    window = rows[-(days + 1):]
    moves = daily_returns(window)
    if len(window) < days + 1 or None in moves:
        return None
    return math.prod(1 + m for m in moves if m is not None) - 1


def streak(values: Sequence[float]) -> int:
    """마지막 날부터 이어진 연속 순매수(+) 또는 순매도(-) 일수."""
    if not values or values[-1] == 0:
        return 0
    sign, count = math.copysign(1, values[-1]), 0
    for v in reversed(values):
        if v * sign <= 0:
            break
        count += 1
    return int(sign * count)


def flow_ratio(rows: Sequence[Row], investor: str = "fi") -> float | None:
    """기간 순매수 금액 ÷ 기간 거래대금."""
    traded = sum(r["val"] or 0 for r in rows)
    return sum(INVESTORS[investor](r) for r in rows) / traded if traded else None


def summarize_flows(rows: Sequence[Row]) -> Row | None:
    rows = with_flows(rows)
    if not rows:
        return None
    periods = {}
    for days in PERIODS:
        if len(rows) < days:
            continue
        window = rows[-days:]
        periods[str(days)] = {
            **{k: sum(get(r) for r in window) for k, get in INVESTORS.items()},
            **{f"{k}_ratio": flow_ratio(window, k) for k in INVESTORS},
            "ret": period_return(rows, days),
        }
    return {"as_of": rows[-1]["d"], "periods": periods,
            "streak": {k: streak([get(r) for r in rows]) for k, get in INVESTORS.items()}}


def correlation(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    if len(xs) < 3:
        return None
    mx, my = fmean(xs), fmean(ys)
    sx, sy = math.sqrt(sum((x - mx) ** 2 for x in xs)), math.sqrt(sum((y - my) ** 2 for y in ys))
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False)) / (sx * sy) if sx and sy else None


def drivers(rows: Sequence[Row], days: int = 60) -> dict[str, float] | None:
    """투자자별 순매수 비율과 같은 날 수익률의 상관계수. 인과가 아니라 함께 움직인 정도다."""
    rows = with_flows(rows)[-(days + 1):]
    if len(rows) < 21:
        return None
    pairs = [(r, m) for r, m in zip(rows[1:], daily_returns(rows), strict=False) if m is not None and r["val"]]
    result = {k: correlation([r[k] / r["val"] for r, _ in pairs], [m for _, m in pairs]) for k in NAMES}
    return {k: round(v, 2) for k, v in result.items() if v is not None} or None


def ranks(values: dict[str, float]) -> dict[str, float]:
    """0~100 백분위. 같은 값은 같은 점수를 받는다."""
    if len(values) < 2:
        return {k: 50.0 for k in values}
    ordered = sorted(values.values())
    first = {v: i for i, v in reversed(list(enumerate(ordered)))}
    last = {v: i for i, v in enumerate(ordered)}
    top = len(ordered) - 1
    return {k: (first[v] + last[v]) / 2 / top * 100 for k, v in values.items()}


def factors(rows: Sequence[Row]) -> dict[str, float]:
    """점수에 들어가는 원재료. 마지막 행까지의 정보만 쓴다."""
    if len(rows) < MIN_HISTORY:
        return {}
    out: dict[str, float] = {}
    if len(with_flows(rows[-20:])) == 20:
        recent = rows[-20:]
        flow5, flow20 = flow_ratio(recent[-5:]), flow_ratio(recent)
        if flow5 is not None and flow20 is not None:
            buys = fmean(1.0 if r["f"] + r["i"] > 0 else 0.0 for r in recent[-10:])
            out |= {"flow5": flow5, "flow20": flow20, "persist": buys}
    momentum = period_return(rows, 20)
    if momentum is not None:
        out["momentum"] = momentum
    base = fmean(r["val"] or 0 for r in rows[-21:-1])
    if base:
        out["volume"] = (rows[-1]["val"] or 0) / base
    return out


def score_universe(history: dict[str, Sequence[Row]]) -> dict[str, Row]:
    """종목 간 상대 순위로 매긴 0~100점. 모든 항목이 있는 종목만 점수를 받는다."""
    raw = {code: factors(rows) for code, rows in history.items()}
    complete = {code: f for code, f in raw.items() if set(f) == set(SCORE_WEIGHTS)}
    by_factor = {name: ranks({code: f[name] for code, f in complete.items()}) for name in SCORE_WEIGHTS}
    return {
        code: {"score": round(sum(w * by_factor[name][code] for name, w in SCORE_WEIGHTS.items()), 1),
               "parts": {name: round(by_factor[name][code]) for name in SCORE_WEIGHTS}}
        for code in complete
    }


def validate_score(history: dict[str, Sequence[Row]]) -> Row | None:
    """과거 각 시점의 점수가 이후 5거래일 수익률과 관계가 있었는지 확인한다. 구간은 겹치지 않는다."""
    calendar = sorted({r["d"] for rows in history.values() for r in rows})
    index = {code: {r["d"]: n for n, r in enumerate(rows)} for code, rows in history.items()}
    ics, spreads = [], []
    for at in range(len(calendar) - 1 - HORIZON, MIN_HISTORY - 1, -HORIZON):
        day, future_day = calendar[at], calendar[at + HORIZON]
        known, future = {}, {}
        for code, rows in history.items():
            start, end = index[code].get(day), index[code].get(future_day)
            if start is None or end is None or end - start != HORIZON:
                continue
            ret = period_return(rows[:end + 1], HORIZON)
            if ret is not None:
                known[code], future[code] = rows[:start + 1], ret
        scores = score_universe(known)
        if len(scores) < MIN_CROSS_SECTION:
            continue
        codes = sorted(scores, key=lambda c: scores[c]["score"])
        score_rank, ret_rank = ranks({c: scores[c]["score"] for c in codes}), ranks({c: future[c] for c in codes})
        ic = correlation([score_rank[c] for c in codes], [ret_rank[c] for c in codes])
        size = len(codes) // 5
        if ic is not None:
            ics.append(ic)
            spreads.append(fmean(future[c] for c in codes[-size:]) - fmean(future[c] for c in codes[:size]))
    if len(ics) < 3:
        return None
    spread = stdev(ics)
    t_stat = fmean(ics) / (spread / math.sqrt(len(ics))) if spread else 0.0
    return {"samples": len(ics), "horizon": HORIZON, "ic": round(fmean(ics), 3), "t": round(t_stat, 2),
            "hit": round(sum(s > 0 for s in spreads) / len(spreads), 2), "spread": round(fmean(spreads), 4),
            "significant": abs(t_stat) >= 2 and len(ics) >= 12}


def won(value: float) -> str:
    """문장에 넣는 금액. 방향은 '순매수·순매도' 같은 말로 쓰므로 부호를 붙이지 않는다."""
    size = abs(value)
    return f"{size / 1e12:,.2f}조원" if size >= 1e12 else f"{size / 1e8:,.0f}억원"


def describe_market(flows: Row | None, pct: float, live: bool) -> str:
    verb = ("오르고" if pct > 0 else "내리고") + " 있습니다" if live else "올랐습니다" if pct > 0 else "내렸습니다"
    move = "보합입니다" if abs(pct) < 0.05 else f"{abs(pct):.2f}% {verb}"
    if not flows:
        return f"지수가 {move}."
    ordered = sorted(NAMES, key=lambda k: flows[k])
    seller, buyer = ordered[0], ordered[-1]
    if flows[buyer] <= 0 or flows[seller] >= 0:
        return f"지수가 {move}."
    return f"{NAMES[buyer]} {won(flows[buyer])} 순매수, {NAMES[seller]} {won(flows[seller])} 순매도. 지수는 {move}."


def describe_stock(rows: Sequence[Row]) -> list[str]:
    """최근 수급을 사실 문장으로만 요약한다. 매수·매도 의견은 내지 않는다."""
    flows = with_flows(rows)
    if len(flows) < 5:
        return []
    last5, lines = flows[-5:], []
    totals = {k: sum(r[k] for r in last5) for k in NAMES}
    buyer, seller = max(totals, key=totals.__getitem__), min(totals, key=totals.__getitem__)
    ret = period_return(flows, 5)
    if totals[buyer] > 0 > totals[seller]:
        move = "" if ret is None else f" 같은 기간 주가는 {ret * 100:+.1f}%입니다."
        lines.append(f"최근 5거래일은 {NAMES[buyer]}이 {won(totals[buyer])} 사고 {NAMES[seller]}이 {won(totals[seller])} 팔았습니다.{move}")
    for k in ("f", "i"):
        run = streak([r[k] for r in flows])
        if abs(run) >= 3:
            lines.append(f"{NAMES[k]}이 {abs(run)}거래일 연속 {'순매수' if run > 0 else '순매도'} 중입니다.")
    smart = totals["f"] + totals["i"]
    if ret is not None and abs(ret) >= 0.03 and smart * ret < 0:
        lines.append("외국인·기관 합산 수급과 주가가 반대로 움직인 구간입니다.")
    corr = drivers(flows)
    if corr:
        lead = max(corr, key=corr.__getitem__)
        if corr[lead] >= 0.3:
            lines.append(f"최근 60거래일 주가는 {NAMES[lead]} 수급과 가장 비슷하게 움직였습니다 (상관계수 {corr[lead]:.2f}).")
    return lines

