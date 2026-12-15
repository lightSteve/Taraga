"""KIS 키가 없을 때 쓰는 가격 전용 공급자와 해외 시세. 기존 앱이 쓰던 yfinance를 그대로 쓴다."""

import asyncio
import logging
import time

import pandas as pd
import yfinance as yf

from ..master import Stock
from . import ProviderError, Row

logger = logging.getLogger(__name__)

INDEX_SYMBOL = {"KOSPI": "^KS11", "KOSDAQ": "^KQ11"}
THREADS = 6
GLOBAL_GROUPS: dict[str, dict[str, str]] = {
    "지수": {"^GSPC": "S&P 500", "^IXIC": "나스닥", "^DJI": "다우존스", "^SOX": "필라델피아 반도체",
           "^VIX": "VIX 변동성", "^N225": "닛케이 225"},
    "환율·금리·원자재": {"KRW=X": "원/달러", "^TNX": "미국 10년 금리", "CL=F": "WTI 유가", "GC=F": "금"},
    "미국 섹터 ETF": {"XLK": "기술", "SOXX": "반도체", "XLC": "통신서비스", "XLY": "경기소비재", "XLF": "금융",
                 "XLV": "헬스케어", "XLI": "산업재", "XLE": "에너지", "XLP": "필수소비재", "XLU": "유틸리티",
                 "XLB": "소재", "XLRE": "부동산"},
    "코인": {"BTC-USD": "비트코인", "ETH-USD": "이더리움", "SOL-USD": "솔라나", "XRP-USD": "리플"},
}


def _download(symbols: list[str], period: str) -> pd.DataFrame:
    data = yf.download(symbols, period=period, group_by="ticker", progress=False, threads=THREADS, auto_adjust=False)
    if data is None or data.empty:
        raise ProviderError("야후 파이낸스가 빈 응답을 돌려줬습니다.")
    return data


def frame_rows(data: pd.DataFrame, symbol: str) -> list[Row]:
    if symbol not in data.columns.get_level_values(0):
        return []
    frame = data[symbol].dropna(subset=["Open", "High", "Low", "Close"]).fillna(0)
    return [
        {"d": day.strftime("%Y%m%d"), "o": float(r.Open), "h": float(r.High), "l": float(r.Low), "c": float(r.Close),
         "vol": float(r.Volume), "val": float(r.Volume) * float(r.Close),
         "f": None, "i": None, "p": None, "pension": None}
        for day, r in zip(frame.index, frame.itertuples(), strict=False)
    ]


def last_change(rows: list[Row]) -> tuple[float, float]:
    if len(rows) < 2:
        return 0.0, 0.0
    now, prev = rows[-1]["c"], rows[-2]["c"]
    return now - prev, (now / prev - 1) * 100


async def fetch_long_history(stocks: list[Stock]) -> tuple[dict[str, list[Row]], dict[str, float]]:
    symbols = {s.yahoo: s.code for s in stocks}
    data = await asyncio.to_thread(_download, [*symbols, INDEX_SYMBOL["KOSPI"]], "2y")
    history = {code: rows for symbol, code in symbols.items() if (rows := frame_rows(data, symbol))}
    if len(history) < len(stocks) * 0.8:
        raise ProviderError(f"과거 시세를 {len(stocks)}개 중 {len(history)}개만 받았습니다.")
    return history, {r["d"]: r["o"] for r in frame_rows(data, INDEX_SYMBOL["KOSPI"])}


CHUNK = 200
PANEL_DAYS = 560  # 달력 기준. 1년 검증에 앞선 60거래일이 더 필요하다
PANEL_FIELDS = {"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"}


def _panel_chunk(symbols: list[str], start: str) -> dict[str, pd.DataFrame]:
    data = yf.download(symbols, start=start, group_by="column", progress=False, threads=THREADS, auto_adjust=False)
    if data is None or data.empty:
        raise ProviderError("야후 파이낸스가 빈 응답을 돌려줬습니다.")
    return {key: data[name] for key, name in PANEL_FIELDS.items()}


async def fetch_panel(stocks: list[Stock], start: str) -> dict[str, pd.DataFrame]:
    """전 종목 일봉. 한 번에 다 받으면 메모리를 많이 써서 나눠 받는다."""
    codes = {s.yahoo: s.code for s in stocks}
    symbols, parts = list(codes), []
    for n in range(0, len(symbols), CHUNK):
        try:
            parts.append(await asyncio.to_thread(_panel_chunk, symbols[n:n + CHUNK], start))
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"전 종목 일봉을 받지 못했습니다 ({type(exc).__name__}).") from exc
    frames = {}
    for key in PANEL_FIELDS:
        frame = pd.concat([part[key] for part in parts], axis=1).sort_index()
        frame.index = [day.strftime("%Y%m%d") for day in frame.index]
        frames[key] = frame.rename(columns=codes).astype(float)
    if frames["c"].notna().any().sum() < len(stocks) * 0.8:
        raise ProviderError("전 종목 일봉이 많이 비어 있습니다.")
    return frames


class YahooProvider:
    name = "yahoo"
    label = "야후 파이낸스 (지연 시세)"
    has_flows = False
    quote_interval = 600
    universe = {"KOSPI": 80, "KOSDAQ": 40}

    def __init__(self) -> None:
        self.history: dict[str, list[Row]] = {}

    async def trades_on(self, day: str, now: str) -> bool | None:
        rows = await self.market_daily("KOSPI", day)
        return True if rows and rows[-1]["d"] >= day else None  # 지연 시세라 오늘 봉이 없다고 휴장은 아니다

    async def quotes(self, stocks: list[Stock]) -> dict[str, Row]:
        by_symbol = {s.yahoo: s.code for s in stocks}
        data = await asyncio.to_thread(_download, list(by_symbol), "6mo")
        fresh = {code: rows for symbol, code in by_symbol.items() if (rows := frame_rows(data, symbol))}
        self.history = {**self.history, **fresh}
        now, quotes = time.time(), {}
        for code, rows in fresh.items():
            last, (change, pct) = rows[-1], last_change(rows)
            quotes[code] = {"price": last["c"], "change": change, "pct": pct, "volume": last["vol"], "value": last["val"],
                            "open": last["o"], "high": last["h"], "low": last["l"], "at": now, "d": last["d"]}
        return quotes

    async def market(self, market: str) -> Row:
        rows = await self.market_daily(market, "")
        if not rows:
            raise ProviderError(f"{market} 지수를 받지 못했습니다.")
        change, pct = last_change(rows)
        last = rows[-1]
        return {"price": last["c"], "change": change, "pct": pct, "open": last["o"], "high": last["h"], "low": last["l"],
                "value": None, "up": None, "down": None, "flat": None, "flows": None, "d": last["d"]}

    async def market_daily(self, market: str, end: str) -> list[Row]:
        symbol = INDEX_SYMBOL[market]
        return frame_rows(await asyncio.to_thread(_download, [symbol], "6mo"), symbol)

    async def stock_daily(self, stock: Stock, end: str) -> list[Row]:
        if stock.code not in self.history:
            rows = frame_rows(await asyncio.to_thread(_download, [stock.yahoo], "6mo"), stock.yahoo)
            self.history = {**self.history, stock.code: rows}
        return self.history[stock.code]

    async def long_history(self, stocks: list[Stock]) -> tuple[dict[str, list[Row]], dict[str, float]]:
        return await fetch_long_history(stocks)

    async def estimate(self, stock: Stock) -> list[Row]:
        return []

    async def close(self) -> None:
        return None


async def fetch_global() -> list[Row]:
    symbols = [s for group in GLOBAL_GROUPS.values() for s in group]
    data = await asyncio.to_thread(_download, symbols, "3mo")
    groups = []
    for title, members in GLOBAL_GROUPS.items():
        items = []
        for symbol, name in members.items():
            rows = frame_rows(data, symbol)
            if not rows:
                continue
            change, pct = last_change(rows)
            items.append({"symbol": symbol, "name": name, "price": rows[-1]["c"], "change": change, "pct": pct,
                          "d": rows[-1]["d"], "spark": [r["c"] for r in rows[-30:]]})
        groups.append({"title": title, "items": items})
    return groups
