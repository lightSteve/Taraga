"""종목 하나의 최근 3년 재무제표와 그 변화. 숫자로 확인되는 경고와 장점을 규칙으로 고르고, AI 분석의 근거로 쓴다."""

import asyncio
import logging
import math
from typing import Any

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from .master import Stock
from .providers import ProviderError
from .providers.fundamentals import line

logger = logging.getLogger(__name__)

Row = dict[str, Any]
YEARS = 3
QUARTERS = 4
MAX_SPAN = 290  # 이어진 네 분기의 첫 분기 말과 끝 분기 말 사이 날짜 수

FLOWS = {  # 기간 동안 쌓이는 값
    "revenue": ("Total Revenue", "Operating Revenue"),
    "operating": ("Operating Income", "Total Operating Income As Reported"),
    "income": ("Net Income Common Stockholders", "Net Income"),
    "interest": ("Interest Expense", "Interest Expense Non Operating"),
}
CASH = {
    "ocf": ("Operating Cash Flow",),
    "capex": ("Capital Expenditure",),
    "fcf": ("Free Cash Flow",),
    "dividends": ("Cash Dividends Paid",),
}
STOCKS = {  # 기간 말 잔액
    "assets": ("Total Assets",),
    "liabilities": ("Total Liabilities Net Minority Interest",),
    "equity": ("Stockholders Equity",),
    "current_assets": ("Current Assets",),
    "current_liabilities": ("Current Liabilities",),
    "cash": ("Cash And Cash Equivalents",),
    "debt": ("Total Debt",),
    "inventory": ("Inventory",),
    "receivables": ("Accounts Receivable",),
}


def _value(series: pd.Series, day: pd.Timestamp) -> float | None:
    value = series.get(day)
    return None if value is None or not math.isfinite(float(value)) else float(value)


def _trailing(frame: pd.DataFrame, names: tuple[str, ...], end: pd.Timestamp) -> float | None:
    values = line(frame, names)
    values = values[values.index <= end][:QUARTERS]
    if len(values) < QUARTERS or values.index[0] != end or (values.index[0] - values.index[-1]).days > MAX_SPAN:
        return None
    return float(values.sum())


def parse(raw: dict[str, pd.DataFrame]) -> Row | None:
    """연간 손익·재무상태·현금흐름에서 최근 3개 연도를, 분기 자료에서 최근 네 분기 합계를 만든다."""
    income, balance, cash = raw["income"], raw["balance"], raw["cash"]
    years = sorted(set(line(income, FLOWS["revenue"]).index) | set(line(income, FLOWS["income"]).index))[-YEARS:]
    if not years:
        return None
    periods = []
    for day in years:
        row = {"label": f"{day.year}년", "end": day.strftime("%Y%m%d"), "kind": "year"}
        row |= {k: _value(line(income, names), day) for k, names in FLOWS.items()}
        row |= {k: _value(line(cash, names), day) for k, names in CASH.items()}
        row |= {k: _value(line(balance, names), day) for k, names in STOCKS.items()}
        periods.append(row)
    latest = line(raw["q_income"], FLOWS["income"]).index
    end = next((d for d in latest if _trailing(raw["q_income"], FLOWS["income"], d) is not None), None)
    if end is not None and end > years[-1]:
        row = {"label": "최근 4분기", "end": end.strftime("%Y%m%d"), "kind": "ttm"}
        row |= {k: _trailing(raw["q_income"], names, end) for k, names in FLOWS.items()}
        row |= {k: _trailing(raw["q_cash"], names, end) for k, names in CASH.items()}
        row |= {k: _value(line(raw["q_balance"], names), end) for k, names in STOCKS.items()}
        periods.append(row)
    return {"periods": [with_ratios(r) for r in periods]}


def divide(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None or b == 0 else a / b


def with_ratios(r: Row) -> Row:
    equity = r["equity"]
    fcf = r["fcf"] if r["fcf"] is not None else (r["ocf"] + r["capex"] if r["ocf"] is not None and r["capex"] is not None else None)
    interest = abs(r["interest"]) if r["interest"] else None
    return {**r, "fcf": fcf,
            "op_margin": divide(r["operating"], r["revenue"]), "net_margin": divide(r["income"], r["revenue"]),
            "roe": divide(r["income"], equity) if equity and equity > 0 else None,
            "debt_ratio": divide(r["liabilities"], equity) if equity and equity > 0 else None,
            "current_ratio": divide(r["current_assets"], r["current_liabilities"]),
            "coverage": divide(r["operating"], interest),
            "net_cash": None if r["cash"] is None or r["debt"] is None else r["cash"] - r["debt"]}


def _growth(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None or b <= 0 else a / b - 1


FINANCIAL = {"금융", "보험", "증권", "은행"}


def flags(periods: list[Row], financial: bool = False) -> list[Row]:
    """숫자로 바로 확인되는 경고와 장점. level은 bad(위험), warn(주의), good(좋음).

    은행·보험·증권은 고객 돈이 부채로 잡혀 부채비율과 유동비율이 원래 높으므로 그 둘은 보지 않는다.
    """
    years = [p for p in periods if p["kind"] == "year"]
    now = periods[-1]
    out: list[Row] = []

    def add(level: str, text: str) -> None:
        out.append({"level": level, "text": text})

    losses = [p["label"] for p in periods if p["operating"] is not None and p["operating"] < 0]
    if len(losses) >= 3:
        add("bad", f"영업적자가 이어지고 있습니다 ({', '.join(losses)}).")
    elif now["operating"] is not None and now["operating"] < 0:
        add("bad", f"{now['label']} 영업적자입니다.")
    if now["equity"] is not None and now["equity"] <= 0:
        add("bad", "자본잠식 상태입니다. 자본이 0 이하입니다.")
    revenue = [p["revenue"] for p in years]
    if len(revenue) >= 3 and None not in revenue:
        if revenue[0] > revenue[1] > revenue[2]:
            add("bad", f"매출이 {len(revenue)}년 연속 줄었습니다 ({_won(revenue[0])} → {_won(revenue[-1])}).")
        elif revenue[0] < revenue[1] < revenue[2]:
            add("good", f"매출이 {len(revenue)}년 연속 늘었습니다 ({_won(revenue[0])} → {_won(revenue[-1])}).")
    margins = [p["op_margin"] for p in years if p["op_margin"] is not None]
    if len(margins) >= 3 and margins[0] > margins[1] > margins[2] and margins[0] - margins[2] >= 0.03:
        add("warn", f"영업이익률이 계속 낮아졌습니다 ({margins[0]:.1%} → {margins[-1]:.1%}).")
    if now["debt_ratio"] is not None and not financial:
        if now["debt_ratio"] >= 2:
            add("bad", f"부채비율이 {now['debt_ratio']:.0%}로 높습니다.")
        elif now["debt_ratio"] >= 1:
            add("warn", f"부채비율이 {now['debt_ratio']:.0%}입니다.")
    if now["current_ratio"] is not None and now["current_ratio"] < 1 and not financial:
        add("bad", f"유동비율이 {now['current_ratio']:.0%}로, 1년 안에 갚을 빚이 1년 안에 현금화할 자산보다 많습니다.")
    if now["coverage"] is not None and now["operating"] is not None and now["operating"] > 0 and now["coverage"] < 1.5:
        add("bad" if now["coverage"] < 1 else "warn", f"영업이익이 이자비용의 {now['coverage']:.1f}배에 그칩니다.")
    if now["ocf"] is not None and now["ocf"] < 0:
        add("bad" if (now["income"] or 0) > 0 else "warn",
            "이익을 냈는데 영업활동 현금흐름은 마이너스입니다. 이익이 현금으로 들어오지 않고 있습니다." if (now["income"] or 0) > 0
            else "영업활동 현금흐름이 마이너스입니다.")
    fcf = [p["fcf"] for p in years if p["fcf"] is not None]
    if len(fcf) >= 3 and sum(fcf) < 0:
        add("warn", f"최근 {len(fcf)}년 잉여현금흐름 합계가 {_won(sum(fcf))}입니다. 번 돈보다 투자에 쓴 돈이 많습니다.")
    first, last = years[0], years[-1]
    sales = _growth(last["revenue"], first["revenue"])
    for key, name in (("receivables", "매출채권"), ("inventory", "재고자산")):
        grew = _growth(last[key], first[key])
        if grew is not None and sales is not None and grew > max(0.3, sales + 0.3) and (last[key] or 0) > 0.1 * (last["revenue"] or 0):
            add("warn", f"{name}이 {first['label']}보다 {grew:.0%} 늘어 매출 증가({sales:.0%})보다 빠릅니다.")
    if now["net_cash"] is not None and now["net_cash"] > 0 and now["debt"] is not None:
        add("good", f"현금이 차입금보다 {_won(now['net_cash'])} 많습니다.")
    roes = [p["roe"] for p in years if p["roe"] is not None]
    if len(roes) >= 3 and min(roes) >= 0.12:
        add("good", f"최근 {len(roes)}년 ROE가 모두 12% 이상입니다 (최저 {min(roes):.1%}).")
    if fcf and len(fcf) >= 3 and min(fcf) > 0:
        add("good", f"최근 {len(fcf)}년 모두 잉여현금흐름이 플러스입니다.")
    order = {"bad": 0, "warn": 1, "good": 2}
    return sorted(out, key=lambda f: order[f["level"]])


def _won(value: float) -> str:
    sign, value = ("-" if value < 0 else ""), abs(value)
    return f"{sign}{value / 1e12:,.1f}조원" if value >= 1e12 else f"{sign}{value / 1e8:,.0f}억원"


def _download(symbol: str) -> dict[str, pd.DataFrame]:
    t = yf.Ticker(symbol)
    return {"income": t.income_stmt, "balance": t.balance_sheet, "cash": t.cashflow,
            "q_income": t.quarterly_income_stmt, "q_balance": t.quarterly_balance_sheet, "q_cash": t.quarterly_cashflow}


async def fetch_statements(stock: Stock) -> Row | None:
    """자료가 없으면 None, 조회 자체가 안 되면 ProviderError."""
    try:
        raw = await asyncio.to_thread(_download, stock.yahoo)
        found = parse(raw)
    except YFRateLimitError as exc:
        raise ProviderError("야후 파이낸스 호출 한도를 넘었습니다.") from exc
    except Exception as exc:  # 야후 응답 형식은 문서화되어 있지 않다
        logger.info("3년 재무제표 조회 실패 (%s): %s", stock.code, exc)
        raise ProviderError(f"재무제표를 받지 못했습니다 ({type(exc).__name__}).") from exc
    return None if found is None else {**found, "flags": flags(found["periods"], stock.sector in FINANCIAL)}
