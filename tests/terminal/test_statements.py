import json

import httpx
import pandas as pd
import pytest

from terminal import ai
from terminal.providers import ProviderError
from terminal.statements import flags, parse

YEARS = pd.to_datetime(["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"])
QUARTERS = pd.to_datetime(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])


def frame(rows, columns):
    return pd.DataFrame(rows, index=columns).T


def statements(revenue, operating, ocf, liabilities=50.0):
    income = frame({"Total Revenue": revenue, "Operating Income": operating, "Net Income": [x * 0.8 for x in operating],
                    "Interest Expense": [1.0] * 4}, YEARS)
    balance = frame({"Stockholders Equity": [100.0] * 4, "Total Liabilities Net Minority Interest": [liabilities] * 4,
                     "Current Assets": [80.0] * 4, "Current Liabilities": [40.0] * 4, "Cash And Cash Equivalents": [30.0] * 4,
                     "Total Debt": [10.0] * 4}, YEARS)
    cash = frame({"Operating Cash Flow": ocf, "Capital Expenditure": [-5.0] * 4}, YEARS)
    q_income = frame({"Total Revenue": [30.0] * 4, "Operating Income": [3.0] * 4, "Net Income": [2.0] * 4}, QUARTERS)
    q_balance = frame({"Stockholders Equity": [110.0] * 4, "Total Liabilities Net Minority Interest": [liabilities] * 4}, QUARTERS)
    q_cash = frame({"Operating Cash Flow": [4.0] * 4}, QUARTERS)
    return {"income": income, "balance": balance, "cash": cash, "q_income": q_income, "q_balance": q_balance, "q_cash": q_cash}


def test_three_latest_years_and_the_trailing_four_quarters():
    found = parse(statements([130.0, 120.0, 110.0, 100.0], [13.0, 12.0, 11.0, 10.0], [15.0, 14.0, 13.0, 12.0]))
    periods = found["periods"]
    assert [p["label"] for p in periods] == ["2023년", "2024년", "2025년", "최근 4분기"]
    assert (periods[-1]["revenue"], periods[-1]["income"], periods[-1]["equity"]) == (120.0, 8.0, 110.0)
    first = periods[0]
    assert first["fcf"] == pytest.approx(8.0) and first["debt_ratio"] == pytest.approx(0.5) and first["coverage"] == pytest.approx(11.0)
    assert first["net_cash"] == pytest.approx(20.0) and periods[-1]["fcf"] is None  # 설비투자 분기 자료가 없으면 비워 둔다


def test_falling_sales_losses_and_cash_problems_are_flagged():
    periods = parse(statements([80.0, 90.0, 100.0, 110.0], [-5.0, -3.0, -2.0, 1.0], [-4.0, 1.0, 1.0, 1.0], liabilities=250.0))["periods"]
    texts = {f["level"]: [] for f in flags(periods)}
    for f in flags(periods):
        texts[f["level"]].append(f["text"])
    assert any("영업적자가 이어지고" in t for t in texts["bad"])
    assert any("매출이 3년 연속 줄었" in t for t in texts["bad"])
    assert any("부채비율이 227%" in t for t in texts["bad"])
    assert flags(periods)[0]["level"] == "bad"
    assert not any("부채비율" in f["text"] for f in flags(periods, financial=True))


def test_healthy_company_gets_only_good_signs():
    periods = parse(statements([150.0, 130.0, 110.0, 100.0], [30.0, 25.0, 20.0, 18.0], [30.0, 25.0, 20.0, 18.0]))["periods"]
    found = flags(periods[:-1])
    assert {f["level"] for f in found} == {"good"}
    assert any("ROE" in f["text"] for f in found)


def test_placeholder_keys_are_ignored(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-your-openai-key-here")
    assert ai.provider_from_env() is None
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_real")  # GitHub Models는 쓰지 않는다
    assert ai.provider_from_env() is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real")
    chosen = ai.provider_from_env()
    assert (chosen.name, chosen.model) == ("anthropic", "claude-sonnet-5-5") and "sk-ant" not in repr(chosen)


ANSWER = {"grade": "주의", "headline": "매출은 늘지만 현금이 들어오지 않습니다.", "summary": "요약", "weak": ["a", "", "b"],
          "strong": "잘못된 형식", "valuation": "", "watch": ["c"] * 9, "extra": "무시"}


def test_answer_is_cleaned_and_limited():
    parsed = ai.parse_answer("```json\n" + json.dumps(ANSWER, ensure_ascii=False) + "\n```")
    assert parsed["weak"] == ["a", "b"] and parsed["strong"] == [] and len(parsed["watch"]) == 4 and "extra" not in parsed
    assert ai.parse_answer(json.dumps({**ANSWER, "grade": "최고"}))["grade"] == "보통"
    with pytest.raises(ProviderError):
        ai.parse_answer("분석할 수 없습니다")


@pytest.mark.parametrize("name", ["anthropic", "openai"])
async def test_each_provider_is_called_in_its_own_format(name):
    seen = {}

    def reply(request):
        seen.update(url=str(request.url), headers=request.headers, body=json.loads(request.content))
        text = json.dumps(ANSWER, ensure_ascii=False)
        body = {"content": [{"type": "text", "text": text}]} if name == "anthropic" else {"choices": [{"message": {"content": text}}]}
        return httpx.Response(200, json=body)

    _, label, url, model = ai.DEFAULTS[name]
    provider = ai.Provider(name, label, url, model, "secret-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        result = await ai.analyze(provider, "자료", client)
    assert result["grade"] == "주의" and seen["url"] == url
    if name == "anthropic":
        assert seen["headers"]["x-api-key"] == "secret-key" and seen["body"]["system"] == ai.SYSTEM
    else:
        assert seen["headers"]["authorization"] == "Bearer secret-key" and seen["body"]["messages"][0]["content"] == ai.SYSTEM


async def test_rejected_key_gives_a_clear_message():
    provider = ai.Provider("openai", "OpenAI", "https://x.test", "m", "bad")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={}))) as client:
        with pytest.raises(ProviderError, match="키가 맞지 않습니다"):
            await ai.analyze(provider, "자료", client)


def test_prompt_carries_the_numbers_in_won():
    periods = parse(statements([130.0e8, 120.0e8, 110.0e8, 100.0e8], [13.0e8, 12.0e8, 11.0e8, 10.0e8], [1e8] * 4))["periods"]
    prompt = ai.build_prompt({"이름": "가나전자"}, periods, flags(periods))
    assert "가나전자" in prompt and "110억원" in prompt and "[좋음] 매출이 3년 연속" in prompt


async def test_local_model_is_called_through_ollama(monkeypatch):
    seen = {}

    def reply(request):
        seen.update(url=str(request.url), body=json.loads(request.content), headers=request.headers)
        return httpx.Response(200, json={"message": {"content": json.dumps(ANSWER, ensure_ascii=False)}})

    provider = ai.Provider("ollama", "내 컴퓨터의 qwen", "http://127.0.0.1:11434/api/chat", "qwen", "")
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        assert (await ai.analyze(provider, "자료", client))["grade"] == "주의"
    assert seen["body"]["format"] == "json" and seen["body"]["options"]["num_ctx"] >= 8192 and "authorization" not in seen["headers"]


def test_local_provider_picks_the_biggest_model(monkeypatch):
    tags = {"models": [{"name": "nomic-embed-text", "size": 9e9}, {"name": "qwen2.5:7b", "size": 4.7e9}, {"name": "qwen2.5:14b", "size": 9e9}]}
    monkeypatch.setattr("terminal.ai.httpx.get", lambda url, timeout: httpx.Response(200, json=tags))
    assert ai.local_provider().model == "qwen2.5:14b"
    monkeypatch.setenv("TARAGA_AI_MODEL", "qwen2.5:7b")
    assert ai.local_provider().model == "qwen2.5:7b"

    def down(url, timeout):
        raise httpx.ConnectError("꺼짐")

    monkeypatch.setattr("terminal.ai.httpx.get", down)
    assert ai.local_provider() is None
