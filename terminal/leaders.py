"""주도주 단타 기법. 사용자가 올린 매매일지(리버패스.pdf)에서 일봉과 수급으로 계산할 수 있는 부분만 규칙으로 옮겼다.

뉴스, 호가 잔량, 프로그램 매매, 분봉 타점은 일봉으로 알 수 없어 넣지 않았다. 수치 기준은 글에 없으므로 직접 정했다.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

Row = dict[str, Any]
Frame = pd.DataFrame

FIELDS = ("o", "h", "l", "c", "v")
LIVE_DAYS = 90
TEST_DAYS = 250
COST = 0.0043  # 왕복 비용. 백테스트 화면과 같은 가정
LIMIT_UP = 0.29
JUMP = 0.31  # 가격제한폭을 넘는 변동은 액면분할 같은 기준가 변경으로 본다
LIQUID = 3e10
BIG = 1e11
HIGH_DAYS = 60
HOLD = 5
STOP = 0.05
THEME_SIZE = (4, 40)
LEAD_MOVE, FOLLOW_MOVE = 0.15, 0.03
MIN_FLOW_STOCKS = 100
MIN_TRADES = 20
MOOD_LABELS = ("나쁨", "보통", "좋음")
TECHNIQUES: dict[str, dict[str, str]] = {
    "breakout": {"name": "전고점 돌파", "about": "60일 최고가를 거래대금 3배 이상으로 넘고 고가 근처에서 마감한 종목"},
    "follower": {"name": "짝꿍 (2등주)", "about": "테마 1등주가 15% 이상 오른 날, 같은 테마에서 3~15% 오른 다음 순위 종목"},
    "flow": {"name": "외국인·기관 동반", "about": "외국인과 기관이 함께 거래대금의 10% 이상 사고 60일 최고가 근처인 종목"},
    "pullback": {"name": "주도주 눌림", "about": "최근 5일 안에 크게 오른 뒤 거래대금이 절반 아래로 줄며 쉬다가 다시 오른 종목"},
    "rebound": {"name": "급락 후 회복", "about": "오르던 종목이 하루 10% 넘게 급락한 뒤 3일 안에 전날 고가를 회복한 종목"},
    "limit": {"name": "상한가 마감", "about": "상한가로 마감한 종목. 상한가에 잠기면 실제로는 사기 어렵다"},
}
EXITS = {"gap": "종가에 사서 다음 날 시가에 팔기", "day": "종가에 사서 다음 날 종가에 팔기", "swing": "다음 날 시가에 사서 최대 5일, -5% 손절"}


@dataclass(frozen=True)
class Panel:
    """날짜 × 종목 표. 값이 없거나 거래가 없던 날은 NaN이다."""

    o: Frame
    h: Frame
    l: Frame  # noqa: E741 - 시가·고가·저가·종가의 관용 이름
    c: Frame
    v: Frame

    @property
    def end(self) -> str:
        return str(self.c.index[-1])

    def tail(self, days: int) -> "Panel":
        return Panel(*(getattr(self, f).iloc[-days:] for f in FIELDS))

    def with_day(self, day: str, bars: dict[str, Row]) -> "Panel":
        """아직 저장하지 않은 오늘 시세를 마지막 줄로 붙인다."""
        added = {f: pd.DataFrame([{code: b[f] for code, b in bars.items()}], index=[day], dtype=float) for f in FIELDS}
        return Panel(*(solid(pd.concat([getattr(self, f), added[f].reindex(columns=self.c.columns)])) for f in FIELDS))

    def save(self, path: Path) -> None:
        part = path.with_suffix(".tmp.npz")
        np.savez_compressed(part, days=np.array(self.c.index, dtype=str), codes=np.array(self.c.columns, dtype=str),
                            **{f: getattr(self, f).to_numpy(dtype=np.float32) for f in FIELDS})
        part.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Panel | None":
        try:
            with np.load(path, allow_pickle=False) as data:
                return cls(*(pd.DataFrame(data[f].astype(float), index=data["days"], columns=data["codes"]) for f in FIELDS))
        except (OSError, ValueError, KeyError):
            return None


def solid(frame: Frame) -> Frame:
    """열마다 나뉜 메모리를 한 덩어리로 합친다. 전 종목 계산이 열 배쯤 빨라진다."""
    return pd.DataFrame(frame.to_numpy(dtype=float), index=frame.index, columns=frame.columns)


def make_panel(frames: dict[str, Frame]) -> Panel:
    """절반 넘는 종목이 거래된 날만 남기고, 거래가 없던 칸을 비운다."""
    traded = (frames["v"] > 0) & (frames["o"] > 0) & frames["c"].notna()
    days = traded.mean(axis=1) > 0.5
    return Panel(*(solid(frames[f].where(traded)[days].sort_index()) for f in FIELDS))


@dataclass(frozen=True)
class Derived:
    ret: Frame
    value: Frame
    surge: Frame  # 20일 평균 대비 거래대금 배수
    high: Frame  # 전날까지의 60일 최고가
    liquid: Frame


def derive(p: Panel) -> Derived:
    value = p.c * p.v
    ret = p.c / p.c.ffill().shift(1) - 1
    return Derived(ret=ret.where(ret.abs() <= JUMP), value=value, liquid=value >= LIQUID,
                   surge=value / value.shift(1).rolling(20, min_periods=15).mean(),
                   high=p.h.ffill().shift(1).rolling(HIGH_DAYS, min_periods=40).max())


def theme_followers(d: Derived, themes: dict[str, list[str]]) -> tuple[Frame, dict[str, tuple[str, str]]]:
    """테마마다 1등주와 그다음 종목을 찾는다. 두 번째 값은 마지막 날의 짝(2등주 → 테마, 1등주)."""
    ret, value = np.nan_to_num(d.ret.to_numpy(), nan=-9.0), np.nan_to_num(d.value.to_numpy())
    where = {code: n for n, code in enumerate(d.ret.columns)}
    hit, pairs = np.zeros(ret.shape, dtype=bool), {}
    for name, codes in themes.items():
        idx = np.array([where[c] for c in codes if c in where])
        if len(idx) < THEME_SIZE[0]:
            continue
        r, v = ret[:, idx], value[:, idx]
        lead, rows = r.argmax(axis=1), np.arange(len(r))
        ok = (r[rows, lead] >= LEAD_MOVE) & (v[rows, lead] >= LIQUID) & ((r >= FOLLOW_MOVE).sum(axis=1) >= 3)
        able = (r >= FOLLOW_MOVE) & (r < LEAD_MOVE) & (v >= LIQUID / 3)
        second = np.where(able, r, -9.0).argmax(axis=1)
        for t in np.flatnonzero(ok & able.any(axis=1)):
            hit[t, idx[second[t]]] = True
        if ok[-1] and able[-1].any():
            follower, leader = d.ret.columns[idx[second[-1]]], d.ret.columns[idx[lead[-1]]]
            best = pairs.get(follower)
            if best is None or ret[-1, where[best[1]]] < ret[-1, where[leader]]:
                pairs[follower] = (name, leader)
    return pd.DataFrame(hit, index=d.ret.index, columns=d.ret.columns), pairs


def signals(p: Panel, d: Derived, followers: Frame, foreign: Frame | None = None, inst: Frame | None = None) -> dict[str, Frame]:
    """기법별로 그날 종가 기준 조건에 맞는 종목. 그날까지의 정보만 쓴다."""
    place = (p.c - p.l) / (p.h - p.l).where(p.h > p.l)
    spike = (d.ret >= LEAD_MOVE) & (d.value >= 5e10)
    spiked = spike.shift(1, fill_value=False).rolling(HOLD, min_periods=1).max() > 0
    spike_value = d.value.where(spike).ffill(limit=HOLD)
    from_peak = p.c / p.h.ffill().rolling(HOLD + 1, min_periods=1).max() - 1
    uptrend = p.c.ffill().pct_change(20).shift(1) >= 0.2
    fell = ((d.ret <= -0.10) & uptrend).shift(1, fill_value=False).rolling(3, min_periods=1).max() > 0
    out = {
        "breakout": (p.c > d.high) & (d.surge >= 3) & (d.ret >= 0.05) & (d.ret < LIMIT_UP) & (place >= 0.7) & d.liquid,
        "follower": followers,
        "pullback": spiked & (from_peak <= -0.05) & (from_peak >= -0.25) & (d.value <= 0.5 * spike_value)
        & (p.c > p.c.ffill().rolling(20).mean()) & (p.c > p.o) & (d.ret > 0) & d.liquid,
        "rebound": fell & (d.ret >= 0.03) & (p.c > p.h.ffill().shift(1)) & d.liquid,
        "limit": (d.ret >= LIMIT_UP) & d.liquid,
    }
    if foreign is not None and inst is not None:
        out["flow"] = (foreign > 0) & (inst > 0) & ((foreign + inst) / d.value >= 0.10) & (p.c >= 0.97 * d.high) & (d.ret > 0) & d.liquid
    return out


def mood(d: Derived) -> Frame:
    """상한가 수, 크게 움직인 대형 거래 종목 수, 전체 거래대금을 최근 60일과 비교한 시장 상태."""
    raw = pd.DataFrame({"limits": (d.ret >= LIMIT_UP).sum(axis=1), "movers": ((d.value >= BIG) & (d.ret.abs() >= 0.10)).sum(axis=1),
                        "turnover": d.value.sum(axis=1)})
    score = raw.rolling(60, min_periods=40).rank(pct=True).mean(axis=1)
    return raw.assign(score=score, level=np.select([score.isna(), score >= 0.65, score > 0.35], [-1, 2, 1], 0))


def outcomes(p: Panel, d: Derived) -> dict[str, Frame]:
    """모든 날, 모든 종목에 같은 방법으로 사고팔았을 때의 수익률(비용 차감)."""
    broken = p.c.notna() & d.ret.isna()
    tainted = broken[::-1].rolling(HOLD + 1, min_periods=1).max()[::-1] > 0  # 보유 기간에 기준가 변경이 끼면 뺀다
    buy = p.o.shift(-1)
    swing, done = pd.DataFrame(np.nan, index=p.c.index, columns=p.c.columns), pd.DataFrame(False, index=p.c.index, columns=p.c.columns)
    for k in range(1, HOLD + 1):
        stop, low, start = buy * (1 - STOP), p.l.shift(-k), p.o.shift(-k)
        hit = ~done & (low <= stop)
        swing = swing.mask(hit, np.minimum(start, stop) / buy - 1)  # 갭으로 손절가 아래에서 시작하면 시가에 판다
        done |= hit
    swing = swing.where(done, p.c.ffill().shift(-HOLD) / buy - 1)
    raw = {"gap": p.o.shift(-1) / p.c - 1, "day": p.c.shift(-1) / p.c - 1, "swing": swing}
    return {k: (f - COST).where(~tainted) for k, f in raw.items()}


def _stats(picked: Frame, base: pd.Series) -> Row | None:
    values = picked.to_numpy()
    values = values[np.isfinite(values)]
    if len(values) < MIN_TRADES:
        return None
    gap = picked.sub(base, axis=0)
    half = len(gap) // 2
    mean = lambda f: float(np.nanmean(f.to_numpy())) if f.notna().to_numpy().any() else None  # noqa: E731
    return {"n": len(values), "avg": float(values.mean()), "median": float(np.median(values)), "win": float((values > 0).mean()),
            "excess": mean(gap), "first": mean(gap.iloc[:half]), "second": mean(gap.iloc[half:])}


def evaluate(p: Panel, themes: dict[str, list[str]], foreign: Frame | None = None, inst: Frame | None = None) -> Row:
    """지난 1년 동안 각 기법이 같은 날 거래가 많던 종목 평균보다 나았는지 본다."""
    d = derive(p)
    covered = None if foreign is None else foreign.notna().any()
    if covered is None or covered.sum() < MIN_FLOW_STOCKS:
        foreign = inst = covered = None
    found, results, market = signals(p, d, theme_followers(d, themes)[0], foreign, inst), outcomes(p, d), mood(d)
    days = p.c.index[-TEST_DAYS:]
    level = market["level"].loc[days]
    table = {}
    for name in (k for k in TECHNIQUES if k in found):
        pool = d.liquid if name != "flow" else d.liquid & covered
        row = {}
        for exit_name, f in results.items():
            base = f.where(pool).mean(axis=1).loc[days]
            row[exit_name] = _stats(f.where(found[name]).loc[days], base)
        picked = results["gap"].where(found[name]).loc[days]
        row["moods"] = [_stats(picked[level == n], results["gap"].where(pool).mean(axis=1).loc[days][level == n]) for n in range(3)]
        table[name] = row
    base = {k: float(np.nanmean(f.where(d.liquid).mean(axis=1).loc[days])) for k, f in results.items()}
    return {"from": str(days[0]), "to": str(days[-1]), "stocks": int(p.c.shape[1]), "cost": COST, "table": table, "base": base,
            "mood_days": [int((level == n).sum()) for n in range(3)], "flow_stocks": 0 if covered is None else int(covered.sum())}


def theme_table(d: Derived, themes: dict[str, list[str]], limit: int = 10) -> list[Row]:
    """마지막 날 돈이 몰린 테마. 거래대금이 있는 종목의 평균 등락률로 줄 세운다."""
    def rank(at: int) -> list[Row]:
        ret, value = d.ret.iloc[at].dropna().to_dict(), d.value.iloc[at].to_dict()
        rows = []
        for name, codes in themes.items():
            live = sorted((c for c in codes if c in ret and value[c] >= 1e9), key=lambda c: -ret[c])
            total = sum(value[c] for c in live)
            if len(live) < THEME_SIZE[0] or total < LIQUID:
                continue
            rows.append({"name": name, "ret": sum(ret[c] for c in live) / len(live), "value": total, "count": len(live),
                         "up": sum(ret[c] > 0 for c in live), "top": live[:3]})
        return sorted(rows, key=lambda r: -r["ret"])

    before = {r["name"]: n for n, r in enumerate(rank(-2), 1)} if len(d.ret) > 1 else {}
    return [{**r, "before": before.get(r["name"])} for r in rank(-1)[:limit]]


def today(p: Panel, themes: dict[str, list[str]], foreign: Frame | None = None, inst: Frame | None = None) -> Row:
    """마지막 날의 시장 상태, 테마 순위, 기법별 후보."""
    d = derive(p)
    followers, pairs = theme_followers(d, themes)
    found, market = signals(p, d, followers, foreign, inst), mood(d)
    last = market.iloc[-1]

    def describe(code: str) -> Row:
        theme, leader = pairs.get(code, (None, None))
        surge, high = d.surge[code].iloc[-1], d.high[code].iloc[-1]
        return {"code": code, "surge": float(surge) if np.isfinite(surge) else None,
                "from_high": float(p.c[code].iloc[-1] / high - 1) if np.isfinite(high) else None, "theme": theme, "leader": leader}

    picks = {}
    for name, frame in found.items():
        codes = frame.columns[frame.iloc[-1].fillna(False).astype(bool)]
        picks[name] = [describe(c) for c in sorted(codes, key=lambda c: -d.value[c].iloc[-1])]
    return {"day": p.end, "themes": theme_table(d, themes), "picks": picks,
            "mood": {"level": int(last["level"]), "limits": int(last["limits"]), "movers": int(last["movers"]), "turnover": float(last["turnover"]),
                     "usual": {k: float(market[k].iloc[-61:-1].mean()) for k in ("limits", "movers", "turnover")}}}
