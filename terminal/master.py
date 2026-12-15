"""한국투자증권이 배포하는 종목 마스터 파일로 전 종목 목록과 업종을 만든다. API 키가 필요 없다."""

import io
import logging
import time
import zipfile
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://new.real.download.dws.co.kr/common/master"
MAX_AGE = 20 * 3600
HEAD_BYTES = 61  # 단축코드 9 + 표준코드 12 + 한글명 40

KOSPI_WIDTHS = (2, 1, 4, 4, 4, *([1] * 26), 9, 5, 5, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 3, 1, 3, 12, 12, 8, 15, 21, 2, 7, 1,
                1, 1, 1, 1, 9, 9, 9, 5, 9, 8, 9, 3, 1, 1, 1)
KOSDAQ_WIDTHS = (2, 1, 4, 4, 4, *([1] * 21), 9, 5, 5, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 3, 1, 3, 12, 12, 8, 15, 21, 2, 7, 1,
                 1, 1, 1, 9, 9, 9, 5, 9, 8, 9, 3, 1, 1, 1)
SHARES_WIDTH = 15  # 상장주식수(천 주). 폭이 15인 필드는 하나뿐이다
CAP_FROM_END = 5  # 시가총액(억)은 뒤에서 다섯 번째 필드
WARNING_LABELS = {"01": "투자주의", "02": "투자경고", "03": "투자위험"}


@dataclass(frozen=True)
class Stock:
    code: str
    name: str
    market: str
    sector: str
    cap: float  # 원
    flags: tuple[str, ...] = ()
    shares: float = 0.0  # 이 종목코드의 상장주식수

    @property
    def yahoo(self) -> str:
        return f"{self.code}.{'KS' if self.market == 'KOSPI' else 'KQ'}"


def _split(raw: bytes, widths: tuple[int, ...]) -> list[str]:
    ends = list(accumulate(widths))
    return [raw[end - width:end].decode("cp949", "replace").strip() for width, end in zip(widths, ends, strict=False)]


def parse_sectors(raw: bytes) -> dict[str, str]:
    lines = [line.decode("cp949", "replace") for line in raw.splitlines() if len(line) > 5]
    return {line[1:5]: line[5:].strip() for line in lines}


def parse_master(raw: bytes, market: str, sectors: dict[str, str]) -> list[Stock]:
    widths = KOSPI_WIDTHS if market == "KOSPI" else KOSDAQ_WIDTHS
    base = 31 if market == "KOSPI" else 26  # 기준가 필드 위치
    stocks = []
    for line in raw.splitlines():
        if len(line) != HEAD_BYTES + sum(widths):
            continue
        code = line[:9].decode().strip()
        fields = _split(line[HEAD_BYTES:], widths)
        if fields[0] != "ST" or len(code) != 6:  # 보통주·우선주만. ETF, ETN, 스팩 등은 제외
            continue
        cap, shares = fields[-CAP_FROM_END], fields[widths.index(SHARES_WIDTH)]
        sector = next((sectors[c] for c in (fields[3], fields[2]) if c != "0000" and c in sectors), "기타")
        halted, liquidation, managed, warning = fields[base + 3:base + 7]
        flags = tuple(
            label for on, label in (
                (halted == "Y", "거래정지"), (liquidation == "Y", "정리매매"), (managed == "Y", "관리종목"),
                (warning in WARNING_LABELS, WARNING_LABELS.get(warning, "")),
            ) if on
        )
        name = line[21:HEAD_BYTES].decode("cp949", "replace").strip()
        stocks.append(Stock(code, name, market, sector, float(cap) * 1e8 if cap.isdigit() else 0.0, flags,
                            float(shares) * 1e3 if shares.isdigit() else 0.0))
    return stocks


async def _load(client: httpx.AsyncClient, cache: Path, name: str) -> bytes:
    """하루 한 번만 내려받고, 실패하면 이전 파일을 쓴다."""
    path = cache / f"{name}.mst"
    if path.exists() and time.time() - path.stat().st_mtime < MAX_AGE:
        return path.read_bytes()
    try:
        res = await client.get(f"{BASE_URL}/{name}.mst.zip", timeout=30)
        res.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
            raw = archive.read(archive.namelist()[0])
        path.write_bytes(raw)
        return raw
    except (httpx.HTTPError, zipfile.BadZipFile, OSError):
        if path.exists():
            logger.warning("종목 마스터 갱신 실패, 이전 파일 사용: %s", name)
            return path.read_bytes()
        raise


def parse_themes(raw: bytes, smallest: int, largest: int) -> dict[str, list[str]]:
    """테마 이름 → 종목코드. 너무 넓은 업종이나 상장 연도 묶음은 짝을 찾는 데 맞지 않아 뺀다."""
    themes: dict[str, list[str]] = {}
    for line in raw.decode("cp949", "replace").splitlines():
        if len(line) > 13:
            themes.setdefault(line[3:-10].strip(), []).append(line[-10:].strip())
    return {name: codes for name, codes in themes.items() if smallest <= len(codes) <= largest and "신규 상장" not in name}


async def load_themes(cache: Path, smallest: int, largest: int) -> dict[str, list[str]]:
    cache.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient() as client:
        return parse_themes(await _load(client, cache, "theme_code"), smallest, largest)


async def load_stocks(cache: Path) -> dict[str, Stock]:
    cache.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient() as client:
        sectors = parse_sectors(await _load(client, cache, "idxcode"))
        kospi = parse_master(await _load(client, cache, "kospi_code"), "KOSPI", sectors)
        kosdaq = parse_master(await _load(client, cache, "kosdaq_code"), "KOSDAQ", sectors)
    ranked = sorted(kospi + kosdaq, key=lambda s: s.cap, reverse=True)
    if len(ranked) < 1000:
        raise ValueError(f"종목 마스터 형식이 바뀐 것 같습니다 ({len(ranked)}개만 읽음)")
    return {s.code: s for s in ranked}
