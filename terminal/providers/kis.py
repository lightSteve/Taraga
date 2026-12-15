"""한국투자증권 Open API 공급자. 시세 조회만 하며 주문·계좌 기능은 넣지 않았다."""

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from ..master import Stock
from . import ProviderError, Row
from .yahoo import fetch_long_history

logger = logging.getLogger(__name__)

BASE_URL = "https://openapi.koreainvestment.com:9443"
QUOTE = "/uapi/domestic-stock/v1/quotations/"
INDEX_CODE = {"KOSPI": "0001", "KOSDAQ": "1001"}
INVESTOR_CODE = {"KOSPI": ("KSP", "0001"), "KOSDAQ": ("KSQ", "1001")}
BATCH = 30
MILLION = 1_000_000
TOKEN_MARGIN = 600
TOKEN_RETRY = 65  # 토큰은 1분에 한 번만 발급된다
RATE_LIMITED = "EGW00201"
TOKEN_EXPIRED = {"EGW00121", "EGW00123"}
MAX_ATTEMPTS = 4
MAX_LIMITED = 8
PAPER_ONLY = "모의투자"  # 모의투자 앱 키로 부를 수 없는 조회의 오류 문구
BAR_READY_AT = "0930"  # 이 시각까지 당일 봉이 없으면 휴장일로 본다
INSTITUTIONS = {
    "pension": "fund", "trust": "ivtr", "private": "pe_fund", "securities": "scrt", "insurance": "insu", "bank": "bank",
}


def num(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return None


def signed_change(price: float | None, pct: float | None, change: float | None, sign: Any) -> tuple[float, float]:
    """전일 대비 부호 코드(1·2 상승, 3 보합, 4·5 하락)를 기준으로 부호를 맞춘다."""
    direction = {"1": 1, "2": 1, "3": 0, "4": -1, "5": -1}.get(str(sign))
    pct, change = pct or 0.0, change or 0.0
    if direction is None:
        return change, pct
    return abs(change) * direction, abs(pct) * direction


def net_value(amount_million: float | None, qty: float | None, close: float) -> float | None:
    """순매수 금액(원). 금액 단위가 수량×종가와 크게 어긋나면 수량 기준으로 계산한다."""
    by_qty = qty * close if qty is not None else None
    if amount_million is None:
        return by_qty
    amount = amount_million * MILLION
    if by_qty and abs(by_qty) > 1e8 and not 0.3 < amount / by_qty < 3:
        return by_qty
    return amount


class RateLimiter:
    """호출 간격을 고르게 벌린다. 한도 초과가 나면 전체 간격을 늘리고, 성공이 이어지면 서서히 되돌린다."""

    SLOWEST = 2.0
    PAUSE = 1.0

    def __init__(self, per_second: float) -> None:
        self._base = self._gap = 1 / per_second
        self._next = 0.0
        self._slowed_at = 0.0

    async def wait(self) -> None:
        now = time.monotonic()
        slot = max(now, self._next)
        self._next = slot + self._gap
        await asyncio.sleep(slot - now)

    def slow_down(self) -> None:
        now = time.monotonic()
        if now - self._slowed_at < self.PAUSE:  # 이미 나간 호출들이 함께 실패한 것은 한 번으로 센다
            return
        self._slowed_at = now
        self._gap = max(self._base, min(self._gap * 1.5, self.SLOWEST))
        self._next = max(self._next, now + self.PAUSE)

    def recover(self) -> None:
        self._gap = max(self._base, self._gap * 0.995)


class KisProvider:
    name = "kis"
    label = "한국투자증권 Open API"
    has_flows = True
    quote_interval = 15
    universe = {"KOSPI": 150, "KOSDAQ": 100}

    def __init__(self, key: str, secret: str, data_dir: Path, rps: float = 8,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._key, self._secret = key, secret
        self._token_path = data_dir / "kis_token.json"
        self._token: str | None = None
        self._expires = 0.0
        self._last_issue = 0.0
        self._lock = asyncio.Lock()
        self._limit = RateLimiter(rps)
        self._holiday_api = True
        self._client = httpx.AsyncClient(base_url=BASE_URL, timeout=10, transport=transport)

    # ── 인증 ──
    async def _get_token(self) -> str:
        async with self._lock:
            if not self._token:
                self._read_token()
            if self._token and time.time() < self._expires - TOKEN_MARGIN:
                return self._token
            if time.monotonic() - self._last_issue < TOKEN_RETRY and self._last_issue:
                raise ProviderError("KIS 접근 토큰 발급 대기 중입니다 (1분에 1회 제한).")
            self._last_issue = time.monotonic()
            body = {"grant_type": "client_credentials", "appkey": self._key, "appsecret": self._secret}
            try:
                res = await self._client.post("/oauth2/tokenP", json=body)
                data = res.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise ProviderError(f"KIS 인증 서버에 연결하지 못했습니다 ({type(exc).__name__}).") from exc
            if not data.get("access_token"):
                raise ProviderError(f"KIS 인증 실패: {data.get('error_description', '앱 키를 확인해주세요.')}")
            self._token = data["access_token"]
            self._expires = time.time() + float(data.get("expires_in", 86400))
            self._write_token()
            return self._token

    def _read_token(self) -> None:
        try:
            saved = json.loads(self._token_path.read_text())
            if saved["key_tail"] == self._key[-6:]:
                self._token, self._expires = saved["token"], saved["expires"]
        except (OSError, ValueError, KeyError):
            return

    def _write_token(self) -> None:
        payload = json.dumps({"token": self._token, "expires": self._expires, "key_tail": self._key[-6:]})
        fd = os.open(self._token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(payload)

    # ── 공통 호출 ──
    async def _get(self, path: str, tr_id: str, params: dict[str, str]) -> dict[str, Any]:
        error, attempt, limited = "", 0, 0
        while attempt < MAX_ATTEMPTS and limited < MAX_LIMITED:
            token = await self._get_token()
            await self._limit.wait()
            headers = {"authorization": f"Bearer {token}", "appkey": self._key, "appsecret": self._secret,
                       "tr_id": tr_id, "custtype": "P"}
            try:
                res = await self._client.get(QUOTE + path, headers=headers, params=params)
                data = res.json()
            except (httpx.HTTPError, ValueError) as exc:
                error = type(exc).__name__
                await asyncio.sleep(0.5 * 2**attempt)
                attempt += 1
                continue
            if data.get("rt_cd") == "0":
                self._limit.recover()
                return data
            code, error = data.get("msg_cd"), str(data.get("msg1", "")).strip()
            if code in TOKEN_EXPIRED:
                self._expires = 0
                attempt += 1
            elif code == RATE_LIMITED:
                limited += 1
                self._limit.slow_down()
            else:
                break
        raise ProviderError(f"KIS 조회 실패 [{path}]: {error}")

    # ── 시세 ──
    async def quotes(self, stocks: list[Stock]) -> dict[str, Row]:
        groups = [stocks[i:i + BATCH] for i in range(0, len(stocks), BATCH)]
        parts = await asyncio.gather(*(self._quote_batch(g) for g in groups), return_exceptions=True)
        failed = [p for p in parts if isinstance(p, BaseException)]
        if failed and len(failed) == len(parts):
            raise ProviderError(str(failed[0]))
        if failed:
            logger.warning("시세 묶음 %d/%d개 실패: %s", len(failed), len(parts), failed[0])
        return {code: q for part in parts if isinstance(part, dict) for code, q in part.items()}

    async def _quote_batch(self, stocks: list[Stock]) -> dict[str, Row]:
        params = {}
        for n, stock in enumerate(stocks, 1):
            params |= {f"FID_COND_MRKT_DIV_CODE_{n}": "J", f"FID_INPUT_ISCD_{n}": stock.code}
        data = await self._get("intstock-multprice", "FHKST11300006", params)
        now, quotes = time.time(), {}
        for r in data.get("output") or []:
            price = num(r.get("inter2_prpr"))
            if not price:
                continue
            change, pct = signed_change(price, num(r.get("prdy_ctrt")), num(r.get("inter2_prdy_vrss")),
                                        r.get("prdy_vrss_sign"))
            quotes[r["inter_shrn_iscd"]] = {
                "price": price, "change": change, "pct": pct, "volume": num(r.get("acml_vol")) or 0,
                "value": num(r.get("acml_tr_pbmn")) or 0, "open": num(r.get("inter2_oprc")),
                "high": num(r.get("inter2_hgpr")), "low": num(r.get("inter2_lwpr")), "at": now,
            }
        return quotes

    async def trades_on(self, day: str, now: str) -> bool | None:
        """오늘(day)이 거래일인지. now는 현재 시각(HHMM)이며, 아직 알 수 없으면 None."""
        if self._holiday_api:
            try:
                data = await self._get("chk-holiday", "CTCA0903R", {"BASS_DT": day, "CTX_AREA_FK": "", "CTX_AREA_NK": ""})
            except ProviderError as exc:
                if PAPER_ONLY not in str(exc):
                    raise
                self._holiday_api = False
                logger.info("모의투자 앱 키라서 휴장일은 삼성전자 당일 봉으로 판단합니다.")
            else:
                return next((r.get("opnd_yn") == "Y" for r in data.get("output") or [] if r.get("bass_dt") == day), None)
        return await self._has_bar(day, now)

    async def _has_bar(self, day: str, now: str) -> bool | None:
        if now < "0900":
            return None
        data = await self._get("inquire-daily-price", "FHKST01010400", {
            "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": "005930", "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "1"})
        days = {r.get("stck_bsop_date") for r in data.get("output") or [] if num(r.get("acml_vol"))}
        if day in days:
            return True
        return False if days and now >= BAR_READY_AT else None

    async def market(self, market: str) -> Row:
        code, (group, sector) = INDEX_CODE[market], INVESTOR_CODE[market]
        index, investors = await asyncio.gather(
            self._get("inquire-index-price", "FHPUP02100000", {"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": code}),
            self._get("inquire-investor-time-by-market", "FHPTJ04030000",
                      {"FID_INPUT_ISCD": group, "FID_INPUT_ISCD_2": sector}),
        )
        x = index["output"]
        price = num(x.get("bstp_nmix_prpr"))
        if not price:
            raise ProviderError(f"{market} 지수 값이 비어 있습니다.")
        change, pct = signed_change(price, num(x.get("bstp_nmix_prdy_ctrt")), num(x.get("bstp_nmix_prdy_vrss")),
                                    x.get("prdy_vrss_sign"))
        flows = investors.get("output") or []
        return {
            "price": price, "change": change, "pct": pct,
            "open": num(x.get("bstp_nmix_oprc")), "high": num(x.get("bstp_nmix_hgpr")), "low": num(x.get("bstp_nmix_lwpr")),
            "value": (num(x.get("acml_tr_pbmn")) or 0) * MILLION,
            "up": int(num(x.get("ascn_issu_cnt")) or 0), "down": int(num(x.get("down_issu_cnt")) or 0),
            "flat": int(num(x.get("stnr_issu_cnt")) or 0),
            "flows": self._market_flows(flows[0] if isinstance(flows, list) and flows else flows or {}),
        }

    @staticmethod
    def _market_flows(r: Row) -> Row | None:
        def amount(prefix: str) -> float | None:
            value = num(r.get(f"{prefix}_ntby_tr_pbmn"))
            return None if value is None else value * MILLION

        main = {"f": amount("frgn"), "i": amount("orgn"), "p": amount("prsn")}
        if any(v is None for v in main.values()):
            return None
        return main | {"detail": {name: amount(prefix) for name, prefix in INSTITUTIONS.items()}}

    async def market_daily(self, market: str, end: str) -> list[Row]:
        code, (group, _) = INDEX_CODE[market], INVESTOR_CODE[market]
        data = await self._get("inquire-investor-daily-by-market", "FHPTJ04040000", {
            "FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": code, "FID_INPUT_DATE_1": end,
            "FID_INPUT_ISCD_1": group, "FID_INPUT_DATE_2": end, "FID_INPUT_ISCD_2": code,
        })
        rows = []
        for r in data.get("output") or []:
            close, flows = num(r.get("bstp_nmix_prpr")), self._market_flows(r)
            if close and flows and any(flows[k] for k in "fip") and r.get("stck_bsop_date"):
                rows.append({"d": r["stck_bsop_date"], "c": close, **{k: flows[k] for k in "fip"}})
        return sorted(rows, key=lambda r: r["d"])

    async def stock_daily(self, stock: Stock, end: str) -> list[Row]:
        data = await self._get("investor-trade-by-stock-daily", "FHPTJ04160001", {
            "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": stock.code, "FID_INPUT_DATE_1": end,
            "FID_ORG_ADJ_PRC": "", "FID_ETC_CLS_CODE": "",
        })
        rows = []
        for r in data.get("output2") or []:
            close, volume = num(r.get("stck_clpr")), num(r.get("acml_vol"))
            if not close or not r.get("stck_bsop_date"):
                continue
            flows = {k: net_value(num(r.get(f"{x}_ntby_tr_pbmn")), num(r.get(f"{x}_ntby_qty")), close)
                     for k, x in (("f", "frgn"), ("i", "orgn"), ("p", "prsn"), ("pension", "fund"))}
            if volume and not any(flows[k] for k in "fip"):  # 거래는 있는데 수급이 모두 0이면 아직 집계 전이다
                continue
            rows.append({
                "d": r["stck_bsop_date"], "o": num(r.get("stck_oprc")), "h": num(r.get("stck_hgpr")),
                "l": num(r.get("stck_lwpr")), "c": close, "vol": volume, "val": (volume or 0) * close, **flows,
            })
        return sorted(rows, key=lambda r: r["d"])

    async def long_history(self, stocks: list[Stock]) -> tuple[dict[str, list[Row]], dict[str, float]]:
        """KIS 일별 시세는 수정주가가 아니어서, 긴 기간의 가격은 야후의 분할 반영 주가를 쓴다."""
        return await fetch_long_history(stocks)

    async def estimate(self, stock: Stock) -> list[Row]:
        """장중 외국인·기관 가집계 수량. 하루 몇 차례만 갱신되는 추정치다."""
        data = await self._get("investor-trend-estimate", "HHPTJ04160200", {"MKSC_SHRN_ISCD": stock.code})
        labels = {"1": "09:30", "2": "10:00", "3": "11:20", "4": "13:20", "5": "14:30"}
        return [
            {"t": labels.get(str(r.get("bsop_hour_gb")), str(r.get("bsop_hour_gb"))),
             "f": num(r.get("frgn_fake_ntby_qty")), "i": num(r.get("orgn_fake_ntby_qty"))}
            for r in data.get("output2") or []
        ]

    async def close(self) -> None:
        await self._client.aclose()


def previous_day(day: str) -> str:
    return (datetime.strptime(day, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")
