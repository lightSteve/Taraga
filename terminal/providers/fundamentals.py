"""야후 파이낸스의 재무제표. 한국 종목은 PER·PBR 값이 비어 있어 재무제표 원본으로 직접 계산한다."""

import asyncio
import logging
from typing import Any

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from ..master import Stock
from . import ProviderError

logger = logging.getLogger(__name__)

REVENUE = ("Total Revenue", "Operating Revenue")
INCOME = ("Net Income Common Stockholders", "Net Income")
EQUITY = ("Stockholders Equity",)
TOTAL_EQUITY = ("Total Equity Gross Minority Interest", "Stockholders Equity")
LIABILITIES = ("Total Liabilities Net Minority Interest",)
QUARTERS = 4
MAX_SPAN = 290  # 이어진 네 분기의 첫 분기 말과 끝 분기 말 사이 날짜 수
BENCHMARKS = {"코스피": "^KS11", "S&P 500 (원화)": "^GSPC"}


def line(frame: pd.DataFrame, names: tuple[str, ...]) -> pd.Series:
    found = next((frame.loc[n] for n in names if n in frame.index), pd.Series(dtype=float, index=pd.DatetimeIndex([])))
    return found.dropna().sort_index(ascending=False)


def trailing(frame: pd.DataFrame, names: tuple[str, ...], end: pd.Timestamp) -> float | None:
    """end 분기까지 이어진 네 분기의 합. 중간이 비면 None."""
    values = line(frame, names)
    values = values[values.index <= end][:QUARTERS]
    if len(values) < QUARTERS or values.index[0] != end or (values.index[0] - values.index[-1]).days > MAX_SPAN:
        return None
    return float(values.sum())


def parse(quarterly: pd.DataFrame, balance: pd.DataFrame, yearly: pd.DataFrame) -> dict[str, Any] | None:
    income, equity = line(quarterly, INCOME), line(balance, EQUITY)
    ends = [d for d in income.index if d in equity.index]
    end = next((d for d in ends if trailing(quarterly, INCOME, d) is not None), None)
    if end is None:
        return None

    def at(names: tuple[str, ...]) -> float | None:
        value = line(balance, names).get(end)
        return None if value is None else float(value)

    sales, operating, net = line(yearly, REVENUE), line(yearly, ("Operating Income",)), line(yearly, INCOME)
    years = [{"y": d.strftime("%Y"), **{k: float(s[d]) if d in s.index else None
                                        for k, s in (("revenue", sales), ("operating", operating), ("income", net))}}
             for d in sorted(sales.index.union(net.index))[-4:]]
    return {"as_of": end.strftime("%Y%m%d"), "income": trailing(quarterly, INCOME, end), "revenue": trailing(quarterly, REVENUE, end),
            "equity": float(equity[end]), "total_equity": at(TOTAL_EQUITY), "liabilities": at(LIABILITIES),
            "current_assets": at(("Current Assets",)), "current_liabilities": at(("Current Liabilities",)), "years": years}


def _statements(symbol: str) -> dict[str, Any] | None:
    ticker = yf.Ticker(symbol)
    return parse(ticker.quarterly_income_stmt, ticker.quarterly_balance_sheet, ticker.income_stmt)


async def fetch_fundamentals(stock: Stock) -> dict[str, Any] | None:
    """자료가 없으면 None, 조회 자체가 안 되면 ProviderError."""
    try:
        return await asyncio.to_thread(_statements, stock.yahoo)
    except YFRateLimitError as exc:
        raise ProviderError("야후 파이낸스 호출 한도를 넘었습니다.") from exc
    except Exception as exc:  # 야후 응답 형식은 문서화되어 있지 않아 어떤 오류든 날 수 있다
        logger.info("재무제표 조회 실패 (%s): %s", stock.code, exc)
        raise ProviderError(f"재무제표를 받지 못했습니다 ({type(exc).__name__}).") from exc


def _monthly(symbols: list[str]) -> pd.DataFrame:
    data = yf.download(symbols, period="10y", interval="1mo", auto_adjust=False, progress=False)
    if data is None or data.empty:
        raise ProviderError("월별 시세를 받지 못했습니다.")
    return data["Close"]


async def fetch_monthly(stock: Stock) -> tuple[list[str], dict[str, list[float | None]]]:
    """종목과 지수의 월별 종가. S&P 500은 원/달러 환율을 곱해 원화로 바꾼다."""
    wanted = [stock.yahoo, *BENCHMARKS.values(), "KRW=X"]
    try:
        close = await asyncio.to_thread(_monthly, wanted)
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(f"월별 시세를 받지 못했습니다 ({type(exc).__name__}).") from exc
    if missing := [s for s in wanted if s not in close.columns or close[s].isna().all()]:
        raise ProviderError(f"월별 시세가 비어 있습니다: {', '.join(missing)}")
    close = close.assign(**{BENCHMARKS["S&P 500 (원화)"]: close[BENCHMARKS["S&P 500 (원화)"]] * close["KRW=X"].ffill()})
    columns = {stock.name: stock.yahoo} | BENCHMARKS
    return ([d.strftime("%Y%m") for d in close.index],
            {name: [None if pd.isna(v) else float(v) for v in close[symbol]] for name, symbol in columns.items()})
