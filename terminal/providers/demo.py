"""화면 확인용 예시 데이터. TARAGA_DEMO=1일 때만 쓰이고, 화면 상단에 예시라고 항상 표시된다."""

import random
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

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

    def panel(self, stocks: list[Stock]) -> dict[str, pd.DataFrame]:
        rng, days = np.random.default_rng(7), self._days(LONG_DAYS + 40)
        codes = [s.code for s in stocks]
        moves = rng.standard_t(3, (len(days), len(codes))) * 0.018
        close = 20000 * np.exp(np.cumsum(np.clip(moves, -0.25, 0.26), axis=0))
        prev = np.vstack([np.full(len(codes), 20000.0), close[:-1]])
        opened = prev * (1 + rng.normal(0, 0.006, close.shape))
        value = np.array([max(s.cap * 0.004, 2e9) for s in stocks]) * rng.lognormal(0, 0.5, close.shape) * (1 + 60 * np.abs(moves))
        table = {"o": opened, "h": np.maximum(opened, close) * 1.006, "l": np.minimum(opened, close) * 0.994, "c": close, "v": value / close}
        return {k: pd.DataFrame(v, index=days, columns=codes) for k, v in table.items()}

    def statements(self, stock: Stock) -> Row:
        from ..statements import flags, with_ratios

        rng = random.Random(stock.code + "stmt")
        base, periods = max(stock.cap, 1e11) * rng.uniform(0.3, 1.5), []
        for n, (label, end) in enumerate((("2023년", "20231231"), ("2024년", "20241231"), ("2025년", "20251231"), ("최근 4분기", "20260930"))):
            revenue = base * (1 + rng.uniform(-0.15, 0.25)) ** n
            operating = revenue * rng.uniform(-0.05, 0.18)
            equity = base * rng.uniform(0.6, 1.2)
            ocf = operating * rng.uniform(0.4, 1.6)
            periods.append(with_ratios({"label": label, "end": end, "kind": "ttm" if n == 3 else "year", "revenue": revenue, "operating": operating,
                                        "income": operating * 0.75, "interest": revenue * 0.005, "ocf": ocf, "capex": -revenue * 0.06, "fcf": None,
                                        "dividends": -operating * 0.1, "assets": equity * 1.8, "liabilities": equity * rng.uniform(0.3, 2.2), "equity": equity,
                                        "current_assets": equity * 0.7, "current_liabilities": equity * rng.uniform(0.3, 0.9), "cash": equity * 0.2,
                                        "debt": equity * rng.uniform(0.05, 0.6), "inventory": revenue * 0.1, "receivables": revenue * 0.12}))
        return {"periods": periods, "flags": flags(periods)}

    def fundamentals(self, stock: Stock) -> Row:
        rng = random.Random(stock.code + "fund")
        revenue = max(stock.cap, 1e11) * rng.uniform(0.3, 2.5)
        income, equity = revenue * rng.gauss(0.07, 0.06), max(stock.cap, 1e11) * rng.uniform(0.3, 1.6)
        years = [{"y": str(datetime.now().year - n), "revenue": revenue * 0.93**n, "operating": income * 1.3 * 0.9**n,
                  "income": income * 0.9**n} for n in (4, 3, 2, 1)]
        return {"as_of": f"{datetime.now().year}0930", "income": income, "revenue": revenue, "equity": equity,
                "total_equity": equity * 1.05, "liabilities": equity * rng.uniform(0.2, 2.2), "current_assets": equity * rng.uniform(0.4, 1.2),
                "current_liabilities": equity * 0.5, "years": years}

    def monthly(self, stock: Stock) -> tuple[list[str], dict[str, list[float | None]]]:
        months = [f"{y}{m:02d}" for y in range(datetime.now().year - 10, datetime.now().year) for m in range(1, 13)]
        walks = {name: self._walk(seed, 10000, 1e10, len(months)) for name, seed in
                 ((stock.name, stock.code), ("코스피", "KOSPI"), ("S&P 500 (원화)", "SPX"))}
        return months, {name: [r["c"] for r in rows] for name, rows in walks.items()}

    async def close(self) -> None:
        return None
