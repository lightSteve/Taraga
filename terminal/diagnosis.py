"""종목 화면의 '재무 진단': 최근 3년 재무제표, 규칙으로 찾은 신호, AI 분석. 결과는 SQLite에 저장해 다시 부르지 않는다."""

import asyncio
import time
from typing import TYPE_CHECKING, Any

from . import ai
from .providers import ProviderError
from .providers.demo import DemoProvider
from .statements import fetch_statements

if TYPE_CHECKING:
    from .store import Store

Row = dict[str, Any]
MAX_AGE = 7 * 86400
RETRY_AGE = 86400  # 자료가 없던 종목을 다시 물어보는 간격
FAIL_WAIT = 300


class Diagnosis:
    def __init__(self, store: "Store", provider: ai.Provider | None) -> None:
        self.store, self.ai = store, provider
        self._saved: dict[str, Row] = {}
        self._errors: dict[str, tuple[float, str]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _entry(self, code: str) -> Row | None:
        if code not in self._saved and (saved := self.store.db.get_json(f"stmt:{code}")):
            self._saved = {**self._saved, code: saved}
        return self._saved.get(code)

    def _stale(self, code: str) -> bool:
        saved = self._entry(code)
        return saved is None or time.time() - saved["at"] > (MAX_AGE if saved["data"] else RETRY_AGE)

    def _recent_error(self, code: str) -> str | None:
        at, text = self._errors.get(code, (0.0, ""))
        return text if time.time() - at < FAIL_WAIT else None

    def is_cached(self, code: str) -> bool:
        """외부 조회 없이 답할 수 있는지."""
        return not self._stale(code) or self._recent_error(code) is not None

    async def _load(self, code: str) -> str | None:
        """필요하면 재무제표를 새로 받고, 실패하면 그 이유를 돌려준다."""
        if not self._stale(code):
            return None
        if error := self._recent_error(code):
            return error
        stock = self.store.stocks[code]
        try:
            provider = self.store.provider
            data = provider.statements(stock) if isinstance(provider, DemoProvider) else await fetch_statements(stock)
        except ProviderError as exc:
            self._errors = {**self._errors, code: (time.time(), str(exc))}
            return str(exc)
        entry = {"at": time.time(), "data": data}
        self.store.db.put_json(f"stmt:{code}", entry)
        self._saved = {**self._saved, code: entry}
        return None

    def _saved_ai(self, code: str, data: Row) -> Row | None:
        saved = self.store.db.get_json(f"ai:{code}")
        return saved if saved and saved["end"] == data["periods"][-1]["end"] else None

    async def view(self, code: str) -> Row:
        async with self._locks.setdefault(code, asyncio.Lock()):
            error = await self._load(code)
        saved = self._entry(code)
        data = saved["data"] if saved else None
        return {"result": data, "error": error if data is None else None, "ai": data and self._saved_ai(code, data),
                "ai_label": self.ai.label if self.ai else None}

    def has_ai(self, code: str) -> bool:
        saved = self._entry(code)
        return bool(saved and saved["data"] and self._saved_ai(code, saved["data"]))

    def _company(self, code: str) -> Row:
        stock, store = self.store.stocks[code], self.store
        m = store._metrics(code)  # 저평가 화면과 같은 계산을 쓴다
        peers = store._valuations()[1].get(stock.sector) if m else None
        info = {"이름": stock.name, "시장": "코스피" if stock.market == "KOSPI" else "코스닥", "업종": stock.sector,
                "시가총액": f"{stock.cap / 1e8:,.0f}억원", "현재가": store._price(code)}
        if m:
            info |= {"PER": "적자" if m["loss"] else m["per"] and round(m["per"], 1), "PBR": m["pbr"] and round(m["pbr"], 2),
                     "업종 중앙값 PER": peers and peers.get("per") and round(peers["per"], 1), "업종 중앙값 PBR": peers and peers.get("pbr") and round(peers["pbr"], 2)}
        return info

    async def analyze(self, code: str) -> Row:
        if self.ai is None:
            raise ProviderError("AI 키가 없습니다. 무료로 쓰려면 Ollama를 켜 두고, 아니면 .env에 ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY 가운데 하나를 넣고 다시 실행해주세요.")
        async with self._locks.setdefault(code, asyncio.Lock()):
            if error := await self._load(code):
                raise ProviderError(error)
            data = self._entry(code)["data"]
            if data is None:
                raise ProviderError("분석할 재무제표가 없습니다.")
            if saved := self._saved_ai(code, data):
                return saved
            prompt = ai.build_prompt(self._company(code), data["periods"], data["flags"])
            result = await ai.analyze(self.ai, prompt)
            entry = {"end": data["periods"][-1]["end"], "at": time.time(), "model": self.ai.label if self.ai.name == "ollama" else f"{self.ai.label} {self.ai.model}", "result": result}
            self.store.db.put_json(f"ai:{code}", entry)
            return entry
