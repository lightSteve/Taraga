"""최근 3년 재무제표를 AI에게 읽혀 회사의 현재 상태를 설명받는다. 숫자는 우리가 계산해 넘기고, AI는 해석만 한다.

키는 .env에서 읽고 화면이나 기록에 남기지 않는다. ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY 순서로 먼저 있는 것을 쓰고,
키가 하나도 없으면 이 컴퓨터에서 돌아가는 Ollama(무료)를 찾아 쓴다.
Quant에서 쓰던 GitHub Models는 2026년 12월 확인 결과 주소가 응답하지 않아 넣지 않았다.
"""

import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any

import httpx

from .providers import ProviderError

logger = logging.getLogger(__name__)

Row = dict[str, Any]
TIMEOUT = 90
LOCAL_TIMEOUT = 300  # 내 컴퓨터에서 돌리는 모델은 느리다
OLLAMA = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
LOCAL_CONTEXT = 8192  # 기본값으로는 재무제표 표가 잘린다
MAX_TOKENS = 8000  # 생각하는 데 쓰는 토큰도 여기에 포함된다
MAX_ITEMS = 5
MAX_TEXT = 400
GRADES = ("튼튼함", "보통", "주의", "위험")
PLACEHOLDER = re.compile(r"your|xxx|changeme|example|placeholder", re.IGNORECASE)  # .env.example에 있던 자리표시자


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    url: str
    model: str
    key: str

    def __repr__(self) -> str:  # 키가 기록에 남지 않게 한다
        return f"Provider({self.name}, {self.model})"


DEFAULTS = {
    "anthropic": ("ANTHROPIC_API_KEY", "Claude", "https://api.anthropic.com/v1/messages", "claude-sonnet-5-5"),
    "openai": ("OPENAI_API_KEY", "OpenAI", "https://api.openai.com/v1/chat/completions", "gpt-4.1"),
    "gemini": ("GEMINI_API_KEY", "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "gemini-3.5-flash-lite"),
}


def _secret(name: str) -> str | None:
    value = os.getenv(name, "").strip().strip("\"'")
    return None if not value or PLACEHOLDER.search(value) else value


def provider_from_env() -> Provider | None:
    for name, (env, label, url, model) in DEFAULTS.items():
        if key := _secret(env):
            return Provider(name, label, url, os.getenv("TARAGA_AI_MODEL", "").strip() or model, key)
    return local_provider()


def local_provider() -> Provider | None:
    """Ollama가 켜져 있으면 설치된 모델 가운데 가장 큰 것을 쓴다. TARAGA_AI_MODEL로 고를 수 있다."""
    try:
        models = httpx.get(f"{OLLAMA}/api/tags", timeout=1).json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return None
    names = [m["name"] for m in sorted(models, key=lambda m: -m.get("size", 0)) if "embed" not in m["name"]]
    wanted = os.getenv("TARAGA_AI_MODEL", "").strip()
    model = wanted if wanted in names else (names[0] if names else None)
    return model and Provider("ollama", f"내 컴퓨터의 {model}", f"{OLLAMA}/api/chat", model, "")


SYSTEM = """너는 한국 상장사의 재무제표를 읽는 냉정한 분석가다. 사용자는 이 회사의 지금 상태를 있는 그대로 알고 싶어 한다.

규칙:
- 주어진 숫자만 근거로 쓴다. 숫자를 지어내거나 주어지지 않은 사업 내용, 뉴스, 업황을 추측하지 않는다.
- 좋은 점보다 나쁜 점을 먼저, 더 구체적으로 쓴다. 듣기 좋은 말로 포장하지 않는다.
- 각 문장에는 근거가 된 숫자(연도와 금액이나 비율)를 넣는다.
- 사라, 팔라는 의견, 목표주가, 앞으로 주가가 오를지에 대한 예측은 쓰지 않는다. 판단은 사용자가 한다.
- 은행·보험·증권은 부채비율이 원래 높다는 점을 고려한다.
- 쉬운 한국어로, 존댓말 평서문으로 쓴다.

반드시 아래 JSON 하나만 출력한다. 다른 글자는 쓰지 않는다.
{"grade": "튼튼함|보통|주의|위험 중 하나", "headline": "지금 상태를 한 문장으로", "summary": "3~5문장 요약",
 "weak": ["나쁜 점이나 위험 신호, 최대 5개"], "strong": ["좋은 점, 최대 5개"],
 "valuation": "현재 PER·PBR이 최근 실적과 업종 대비 어떤 수준인지 1~2문장. 자료가 없으면 빈 문자열",
 "watch": ["다음 실적에서 확인할 점, 최대 4개"]}"""


def _won(value: float | None) -> str | None:
    return None if value is None else f"{value / 1e8:,.0f}억원"


def _pct(value: float | None) -> str | None:
    return None if value is None else f"{value * 100:.1f}%"


def build_prompt(company: Row, periods: list[Row], flags: list[Row]) -> str:
    """AI에 넘길 자료. 금액은 억원, 비율은 %로 바꿔 읽기 쉽게 한다."""
    table = [{"기간": p["label"], "기준일": p["end"], "매출": _won(p["revenue"]), "영업이익": _won(p["operating"]), "순이익": _won(p["income"]),
              "영업이익률": _pct(p["op_margin"]), "순이익률": _pct(p["net_margin"]), "ROE": _pct(p["roe"]),
              "자산총계": _won(p["assets"]), "부채총계": _won(p["liabilities"]), "자본총계": _won(p["equity"]), "부채비율": _pct(p["debt_ratio"]),
              "유동비율": _pct(p["current_ratio"]), "현금": _won(p["cash"]), "차입금": _won(p["debt"]),
              "이자보상배율": None if p["coverage"] is None else f"{p['coverage']:.1f}배",
              "영업활동현금흐름": _won(p["ocf"]), "설비투자": _won(p["capex"]), "잉여현금흐름": _won(p["fcf"]), "배당금지급": _won(p["dividends"]),
              "매출채권": _won(p["receivables"]), "재고자산": _won(p["inventory"])} for p in periods]
    data = {"회사": company, "재무제표 (최근 4분기는 연간 자료 이후 네 분기 합계, 잔액은 그 분기 말)": table,
            "규칙으로 찾은 신호": [f"[{ {'bad': '위험', 'warn': '주의', 'good': '좋음'}[f['level']] }] {f['text']}" for f in flags]}
    return "아래 자료로 이 회사의 현재 재무 상태를 분석해 주세요.\n\n" + json.dumps(data, ensure_ascii=False, indent=1)


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip()[:MAX_TEXT] if isinstance(value, str | int | float) else ""


def _clean_list(value: Any, limit: int = MAX_ITEMS) -> list[str]:
    return [t for v in value if (t := _clean_text(v))][:limit] if isinstance(value, list) else []


def parse_answer(text: str) -> Row:
    """AI 답에서 JSON을 꺼내 모양을 맞춘다. 형식이 틀리면 ProviderError."""
    found = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        raw = json.loads(found.group(0)) if found else None
    except json.JSONDecodeError:
        raw = None
    if not isinstance(raw, dict) or not _clean_text(raw.get("headline")):
        raise ProviderError("AI 답을 읽지 못했습니다. 다시 시도해주세요.")
    grade = _clean_text(raw.get("grade"))
    return {"grade": grade if grade in GRADES else "보통", "headline": _clean_text(raw["headline"]), "summary": _clean_text(raw.get("summary")),
            "weak": _clean_list(raw.get("weak")), "strong": _clean_list(raw.get("strong")), "valuation": _clean_text(raw.get("valuation")),
            "watch": _clean_list(raw.get("watch"), 4)}


def _request(provider: Provider, prompt: str) -> tuple[dict[str, str], Row]:
    if provider.name == "anthropic":
        return ({"x-api-key": provider.key, "anthropic-version": "2023-06-01"},
                {"model": provider.model, "max_tokens": MAX_TOKENS, "system": SYSTEM, "messages": [{"role": "user", "content": prompt}]})
    if provider.name == "ollama":
        return ({}, {"model": provider.model, "stream": False, "format": "json", "options": {"num_ctx": LOCAL_CONTEXT, "temperature": 0.2},
                     "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]})
    return ({"Authorization": f"Bearer {provider.key}"},
            {"model": provider.model, "max_tokens": MAX_TOKENS, "response_format": {"type": "json_object"},
             "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]})


def _text(provider: Provider, body: Row) -> str:
    if provider.name == "anthropic":
        return "".join(part.get("text", "") for part in body.get("content", []) if part.get("type") == "text")
    if provider.name == "ollama":
        return body["message"]["content"] or ""
    return body["choices"][0]["message"]["content"] or ""


ERRORS = {401: "AI 키가 맞지 않습니다. .env의 키를 확인해주세요.", 403: "이 AI 키로는 이 모델을 쓸 수 없습니다.",
          429: "AI 호출 한도를 넘었습니다. 잠시 뒤 다시 시도해주세요."}


async def analyze(provider: Provider, prompt: str, client: httpx.AsyncClient | None = None) -> Row:
    headers, payload = _request(provider, prompt)
    own = client is None
    client = client or httpx.AsyncClient(timeout=LOCAL_TIMEOUT if provider.name == "ollama" else TIMEOUT)
    try:
        response = await client.post(provider.url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise ProviderError(f"{provider.label}에 연결하지 못했습니다 ({type(exc).__name__}).") from exc
    finally:
        if own:
            await client.aclose()
    if response.status_code != 200:
        logger.warning("%s 분석 실패: HTTP %s %s", provider.label, response.status_code, response.text[:300])
        raise ProviderError(ERRORS.get(response.status_code, f"{provider.label}가 오류를 돌려줬습니다 (HTTP {response.status_code})."))
    try:
        text = _text(provider, response.json())
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError("AI 답을 읽지 못했습니다. 다시 시도해주세요.") from exc
    return parse_answer(text)
