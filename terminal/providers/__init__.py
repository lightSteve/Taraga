"""시세 공급자. 세 공급자가 같은 모양의 데이터를 돌려준다."""

from typing import Any, Protocol

from ..master import Stock

Row = dict[str, Any]
MARKETS = ("KOSPI", "KOSDAQ")


class ProviderError(Exception):
    """외부 데이터 조회 실패. 화면에는 마지막 정상 데이터와 함께 지연으로 표시한다."""


class Provider(Protocol):
    """금액 단위는 모두 원, 날짜는 YYYYMMDD, 순매수는 f=외국인 i=기관 p=개인."""

    name: str
    label: str
    has_flows: bool
    quote_interval: int
    universe: dict[str, int]

    async def trades_on(self, day: str, now: str) -> bool | None:
        """그날 장이 서는지. 알 수 없으면 None."""
        ...

    async def quotes(self, stocks: list[Stock]) -> dict[str, Row]: ...
    async def market(self, market: str) -> Row: ...
    async def market_daily(self, market: str, end: str) -> list[Row]: ...
    async def stock_daily(self, stock: Stock, end: str) -> list[Row]: ...
    async def long_history(self, stocks: list[Stock]) -> tuple[dict[str, list[Row]], dict[str, float]]:
        """백테스트용 약 2년치 수정주가와, 같은 시점에 비교할 코스피 시가."""
        ...

    async def estimate(self, stock: Stock) -> list[Row]: ...
    async def close(self) -> None: ...
