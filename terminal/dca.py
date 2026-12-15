"""매달 같은 금액을 샀을 때의 결과. 과거 월말 종가로만 계산한다."""

from collections.abc import Sequence
from typing import Any


def simulate(prices: Sequence[float]) -> list[float]:
    """매달 말에 1씩 사고, 그 시점까지 넣은 돈 대비 평가액의 비율을 돌려준다."""
    units, out = 0.0, []
    for n, price in enumerate(prices, 1):
        units += 1 / price
        out.append(units * price / n)
    return out


def compare(months: Sequence[str], series: dict[str, Sequence[float | None]], years: int) -> dict[str, Any] | None:
    """모든 대상의 값이 있는 달만 쓴다. 상장한 지 얼마 안 된 종목은 기간이 짧아진다."""
    rows = [(m, values) for m, *values in zip(months, *series.values(), strict=True) if all(values)][-(years * 12):]
    if len(rows) < 6:
        return None
    return {"months": [m for m, _ in rows], "count": len(rows),
            "lines": {name: simulate([values[n] for _, values in rows]) for n, name in enumerate(series)}}
