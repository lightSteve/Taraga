import time
from datetime import datetime

import pytest

from terminal.config import Settings
from terminal.db import Database
from terminal.master import Stock
from terminal.store import KST

PASSWORD = "correct-horse-battery"


def make_rows(days=80, start=10000.0, step=0.002, foreign=0.1, inst=0.05, volume=1e10):
    """외국인·기관이 꾸준히 사고 주가가 조금씩 오르는 종목."""
    rows, price = [], start
    for n in range(days):
        price *= 1 + step
        rows.append({"d": f"2026{n // 28 + 1:02d}{n % 28 + 1:02d}", "o": price, "h": price, "l": price, "c": price,
                     "vol": volume / price, "val": volume, "f": foreign * volume, "i": inst * volume,
                     "p": -(foreign + inst) * volume, "pension": 0.0})
    return rows


class FakeProvider:
    name, label, has_flows, quote_interval = "kis", "테스트", True, 15
    universe = {"KOSPI": 10, "KOSDAQ": 10}

    def __init__(self):
        self.daily_calls = []
        self.trading = True
        self.long_calls = 0

    async def trades_on(self, day, now):
        return self.trading

    async def quotes(self, stocks):
        return {s.code: {"price": 100.0, "change": 1.0, "pct": float(int(s.code[:6]) % 7 - 3), "volume": 10,
                         "value": 5e9, "open": 99.0, "high": 101.0, "low": 98.0, "at": time.time()} for s in stocks}

    async def market(self, market):
        return {"price": 4000.0, "change": -10.0, "pct": -0.25, "open": 1, "high": 1, "low": 1, "value": 1e12,
                "up": 1, "down": 2, "flat": 3, "flows": {"f": -2e11, "i": 1e11, "p": 1e11, "detail": {}}}

    async def market_daily(self, market, end):
        return make_rows()

    async def stock_daily(self, stock, end):
        self.daily_calls.append((stock.code, end))
        return [r for r in make_rows(foreign=0.1 if stock.code != "000030" else -0.2) if r["d"] <= end][-30:]

    async def long_history(self, stocks):
        self.long_calls += 1
        rows = make_rows(250)
        return {s.code: rows for s in stocks}, {r["d"]: r["c"] for r in rows}

    async def estimate(self, stock):
        return []

    async def close(self):
        return None


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, host="127.0.0.1", port=8400, allowed_hosts=("localhost", "testserver"),
                    trust_proxy=False, demo=False, kis_key=None, kis_secret=None, kis_rps=1000)


@pytest.fixture
def db(settings):
    database = Database(settings.db_path)
    yield database
    database.close()


@pytest.fixture
def stocks():
    return {c: Stock(c, n, m, "전기·전자", cap, flags, 1e8) for c, n, m, cap, flags in (
        ("000010", "가나전자", "KOSPI", 3e12, ()), ("000020", "다라전자", "KOSDAQ", 2e12, ()),
        ("000030", "마바화학", "KOSPI", 1e12, ()), ("000040", "정지종목", "KOSPI", 5e11, ("거래정지",)),
    )}


@pytest.fixture
def clock():
    return lambda: datetime(2026, 12, 15, 11, 0, tzinfo=KST)


@pytest.fixture(autouse=True)
def no_ai_keys(monkeypatch):
    """테스트가 실제 AI 키를 읽어 외부로 요청하지 않게 한다."""
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GITHUB_TOKEN", "TARAGA_AI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("terminal.ai.OLLAMA", "http://127.0.0.1:9")  # 이 컴퓨터의 Ollama도 부르지 않는다
