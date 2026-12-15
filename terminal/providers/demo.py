"""화면 확인용 예시 데이터. TARAGA_DEMO=1일 때만 쓰이고, 화면 상단에 예시라고 항상 표시된다."""

import random
import time
from datetime import datetime, timedelta

from ..master import Stock
from . import Row

DAYS = 130
LONG_DAYS = 330


class DemoProvider:
    name = "demo"
    label = "예시 데이터 (실제 시세 아님)"
    has_flows = True
    quote_interval = 15
    universe = {"KOSPI": 150, "KOSDAQ": 100}

    async def trades_on(self, day: str, now: str) -> bool | None:
        return None

    def _days(self, count: int = DAYS) -> list[str]:
        day, days = datetime.now(), []
        while len(days) < count:
            day -= timedelta(days=1)
            if day.weekday() < 5:
                days.append(day.strftime("%Y%m%d"))
        return days[::-1]

    def _walk(self, seed: str, price: float, turnover: float, count: int = DAYS) -> list[Row]:
        rng, rows = random.Random(seed), []
        bias = rng.gauss(0, 0.05)
        for d in self._days(count):
            f, i = rng.gauss(bias, 0.12), rng.gauss(-bias / 3, 0.09)
            prev = price
            price = max(500.0, prev * (1 + 0.06 * (f + i) + rng.gauss(0, 0.014)))
            val = turnover * rng.lognormvariate(0, 0.45)
            rows.append({"d": d, "o": prev, "h": max(prev, price) * 1.008, "l": min(prev, price) * 0.992, "c": price,
                         "vol": val / price, "val": val, "f": f * val, "i": i * val, "p": -(f + i) * val * 0.97,
                         "pension": i * val * 0.3})
        return rows

    async def quotes(self, stocks: list[Stock]) -> dict[str, Row]:
        quotes = {}
        for s in stocks:
            last = (await self.stock_daily(s, ""))[-1]
            pct = random.Random(s.code + "today").gauss(-0.4, 2.2)
            price = last["c"] * (1 + pct / 100)
            quotes[s.code] = {"price": price, "change": price - last["c"], "pct": pct, "volume": last["vol"],
                              "value": last["val"], "open": last["c"], "high": max(price, last["c"]) * 1.004,
                              "low": min(price, last["c"]) * 0.996, "at": time.time()}
        return quotes

    async def market(self, market: str) -> Row:
        last = (await self.market_daily(market, ""))[-1]
        pct = {"KOSPI": -0.82, "KOSDAQ": 0.46}[market]
        f, i = {"KOSPI": (-8.2e11, 2.1e11), "KOSDAQ": (6.4e10, -2.2e10)}[market]
        detail = {"pension": i * 0.5, "trust": i * 0.3, "private": -i * 0.2, "securities": i * 0.3,
                  "insurance": i * 0.05, "bank": i * 0.05}
        price = last["c"] * (1 + pct / 100)
        return {"price": price, "change": price - last["c"], "pct": pct, "open": last["c"], "high": last["c"],
                "low": price, "value": 1.1e13, "up": 312, "down": 541, "flat": 55,
                "flows": {"f": f, "i": i, "p": -(f + i), "detail": detail}}

    async def market_daily(self, market: str, end: str) -> list[Row]:
        return self._walk(market, {"KOSPI": 4000.0, "KOSDAQ": 900.0}[market], 9e12)

    async def stock_daily(self, stock: Stock, end: str) -> list[Row]:
        return self._walk(stock.code, 20000 + int(stock.code[:5], 36) % 200000, max(stock.cap * 0.004, 1e9))

    async def long_history(self, stocks: list[Stock]) -> tuple[dict[str, list[Row]], dict[str, float]]:
        history = {s.code: self._walk(s.code, 50000, max(s.cap * 0.004, 2e9), LONG_DAYS) for s in stocks}
        return history, {r["d"]: r["o"] for r in self._walk("KOSPI", 4000, 9e12, LONG_DAYS)}

    async def estimate(self, stock: Stock) -> list[Row]:
        return [{"t": t, "f": 1000.0 * n, "i": -400.0 * n} for n, t in enumerate(("09:30", "10:00", "11:20"), 1)]

    async def close(self) -> None:
        return None
