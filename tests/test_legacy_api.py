"""기존 API가 실패를 가짜 값으로 감추지 않는지 확인한다."""

import os

os.environ["DATABASE_URL"] = "sqlite://"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
import routers.briefing as briefing
from database import get_db
from models import Base, Theme
from services import scraper_service, yahoo_finance_service


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)

    def override():
        db = session()
        try:
            yield db
        finally:
            db.close()

    def offline(*args, **kwargs):
        raise ConnectionError("offline")

    monkeypatch.setenv("USE_PREMIUM_APIS", "false")
    monkeypatch.setattr(yahoo_finance_service.yf, "download", offline)
    monkeypatch.setattr(scraper_service.requests, "get", offline)
    main.app.dependency_overrides[get_db] = override
    with session() as db:
        db.add(Theme(id=1, name="AI 반도체"))
        db.commit()
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["us/top-gainers", "us/top-losers", "us/trends/retail", "us/trends/institutional"])
def test_market_lists_are_empty_when_the_source_fails(client, path):
    assert client.get(f"/api/v1/market/{path}").json()["data"] == []


def test_no_invented_prices_news_or_sentiment(client):
    assert client.get("/api/v1/market/us/snapshot").json()["data"] == {}
    assert client.get("/api/v1/themes/1/stocks").json() == []
    assert client.get("/api/v1/insight/news-bridge").json() == {"news": []}
    today = client.get("/api/v1/briefing/today").json()
    assert today["fear_greed_score"] is None
    assert today["us_summary"] == ""


def test_briefing_reads_the_real_change_field():
    text = briefing._generate_summary({"S&P 500": {"regularMarketChangePercent": -1.15}}, None, "알 수 없음")
    assert "-1.15%" in text


def test_new_user_has_an_empty_watchlist(client):
    assert client.get("/api/v1/watchlist/new-user").json() == []


def test_other_websites_cannot_read_the_api(client):
    res = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in res.headers
