"""가격과 거래량만으로 자금 흐름을 추정하는 지표. Quant 프로젝트의 규칙을 옮겼다."""

from collections.abc import Sequence
from statistics import fmean

from .analytics import DAILY_LIMIT
from .providers import Row

WINDOW = 60
FAST, SLOW = 14, 20
STRONG = 3  # 네 지표 중 이만큼 같은 쪽이면 방향이 있다고 본다


def _share(up: float, down: float) -> float:
    return 100 * up / (up + down) if up + down else 50.0


def volume_signal(rows: Sequence[Row]) -> Row | None:
    rows = [r for r in rows if r["vol"] and None not in (r["h"], r["l"])][-WINDOW:]
    if len(rows) <= SLOW:
        return None
    pairs = list(zip(rows, rows[1:], strict=False))
    if any(abs(b["c"] / a["c"] - 1) > DAILY_LIMIT for a, b in pairs):
        return None  # 액면분할이 끼면 거래량과 주가를 이어서 비교할 수 없다
    obv = sum((b["c"] > a["c"]) * b["vol"] - (b["c"] < a["c"]) * b["vol"] for a, b in pairs[-5:])
    typical = [(r["h"] + r["l"] + r["c"]) / 3 for r in rows]
    money = [(typical[n] - typical[n - 1], typical[n] * rows[n]["vol"]) for n in range(len(rows) - FAST, len(rows))]
    mfi = _share(sum(v for d, v in money if d > 0), sum(v for d, v in money if d < 0))
    recent = rows[-SLOW:]
    placed = sum((2 * r["c"] - r["h"] - r["l"]) / (r["h"] - r["l"]) * r["vol"] for r in recent if r["h"] > r["l"])
    cmf = placed / sum(r["vol"] for r in recent)
    moves = [b["c"] - a["c"] for a, b in pairs[-FAST:]]
    rsi = _share(sum(m for m in moves if m > 0), -sum(m for m in moves if m < 0))
    change = rows[-1]["c"] / rows[-6]["c"] - 1
    surge = fmean(r["vol"] for r in rows[-5:]) / fmean(r["vol"] for r in recent)
    burst = surge > 1.2 and abs(change) > 0.01
    votes = [obv, mfi - 50, cmf, change if burst else 0]
    up, down = sum(v > 0 for v in votes), sum(v < 0 for v in votes)
    return {"as_of": rows[-1]["d"], "obv": obv, "mfi": mfi, "cmf": cmf, "rsi": rsi, "surge": surge, "change": change,
            "up": up, "down": down, "side": "in" if up >= STRONG else "out" if down >= STRONG else "mixed"}
