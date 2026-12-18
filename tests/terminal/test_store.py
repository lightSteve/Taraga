import asyncio
import json
from datetime import datetime

import pandas as pd
import pytest
from conftest import FakeProvider

from terminal import leaders
from terminal.master import HEAD_BYTES, KOSPI_WIDTHS, Stock, parse_master, parse_sectors
from terminal.providers import ProviderError
from terminal.store import KST, Store, last_settled_day


@pytest.fixture
async def store(settings, db, stocks, clock):
    s = Store(settings, db, FakeProvider(), clock)
    s.stocks = stocks
    for job in (s.refresh_quotes, s.refresh_market, s.refresh_daily):
        await job()
    return s


def at(hour, minute, day=15):
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


@pytest.mark.parametrize(("now", "name"), [((9, 0), "장중"), ((8, 55), "장 시작 전"), ((15, 40), "장 마감"), ((10, 0, 13), "휴장일")])
def test_session_name_follows_the_regular_session(settings, db, now, name):
    assert Store(settings, db, FakeProvider(), lambda: at(*now)).session_name() == name


def test_last_settled_day():
    assert last_settled_day(at(10, 0)) == "20261214"
    assert last_settled_day(at(16, 0)) == "20261215"


async def test_history_is_paged_back_then_updated_incrementally(store):
    assert len(store.history["000010"]) == 80
    calls = len(store.provider.daily_calls)
    await store.refresh_daily()
    assert len(store.provider.daily_calls) == calls


async def test_price_only_rows_are_replaced_once_flows_are_available(store, db):
    db.run("UPDATE stock_daily SET f=NULL WHERE code='000010'")
    await store.refresh_daily()
    assert all(r["f"] is not None for r in store.history["000010"])


async def test_flow_table_filters_direction_and_market(store):
    buys = store.flow_table("fi", 5, "buy", "ALL", 50)
    sells = store.flow_table("f", 5, "sell", "ALL", 50)
    assert {r["code"] for r in buys["rows"]} == {"000010", "000020"}
    assert [r["code"] for r in sells["rows"]] == ["000030"]
    assert [r["code"] for r in store.flow_table("both", 5, "buy", "KOSDAQ", 50)["rows"]] == ["000020"]


async def test_halted_stocks_are_not_ranked(store):
    assert "000040" not in {s.code for s in store.universe()}


async def test_overview_has_both_directions_and_intraday(store):
    data = store.overview(0, 10)
    assert all(r["pct"] > 0 for r in data["up"]) and all(r["pct"] < 0 for r in data["down"])
    assert data["markets"]["KOSPI"]["intraday"][0]["t"] == "11:00"


async def test_failure_keeps_old_data_and_is_visible(store):
    async def broken():
        raise ProviderError("연결 실패")

    assert await store.attempt("quotes", store.refresh_quotes)
    assert not await store.attempt("quotes", broken)
    assert store.status["quotes"]["error"] == "연결 실패"
    assert store.status["quotes"]["ok_at"] and store.quotes


async def test_search_ranks_exact_prefix_then_size(store):
    assert [r["code"] for r in store.search("전자")] == ["000010", "000020"]
    assert store.search("000030")[0]["name"] == "마바화학"
    assert store.search("  ") == []


async def test_detail_adds_todays_unsettled_bar(store):
    detail = await store.stock_detail("000010")
    assert detail["today"]["d"] == "20261215"
    assert detail["today"]["f"] is None


def test_master_parser_reads_sector_cap_and_flags():
    def line(group, code, name, halted):
        fields = ["0"] * len(KOSPI_WIDTHS)
        fields[0], fields[2], fields[3], fields[4] = group, "0027", "0013", "0000"
        fields[34], fields[37], fields[-5] = halted, "02", "000010000"
        body = b"".join(f.ljust(w).encode()[:w] for f, w in zip(fields, KOSPI_WIDTHS, strict=True))
        return code.ljust(9).encode() + b"KR".ljust(12) + name.encode("cp949").ljust(HEAD_BYTES - 21) + body

    sectors = parse_sectors("00013전기·전자   ".encode("cp949"))
    raw = b"\n".join([line("ST", "005930", "삼성전자", "Y"), line("EF", "069500", "KODEX 200", "N")])
    (stock,) = parse_master(raw, "KOSPI", sectors)
    assert (stock.name, stock.sector, stock.cap) == ("삼성전자", "전기·전자", 1e12)
    assert stock.flags == ("거래정지", "투자경고")


async def test_holiday_is_not_live_and_saves_no_intraday(settings, db, stocks, clock):
    store = Store(settings, db, FakeProvider(), clock)
    store.stocks, store.provider.trading = stocks, False
    await store.refresh_market()
    assert store.session_name() == "휴장일"
    assert db.rows("SELECT * FROM market_intraday") == []


async def test_slow_scan_does_not_overwrite_newer_quotes(store):
    original = store.provider.quotes

    async def slow(stocks):
        rows = await original(stocks)
        await asyncio.sleep(0.05)
        return {c: {**q, "price": 1.0} for c, q in rows.items()}

    store.provider.quotes = slow
    scan = asyncio.create_task(store.refresh_scan())
    await asyncio.sleep(0.01)
    store.provider.quotes = original
    await store.refresh_quotes()
    await scan
    assert store.quotes["000010"]["price"] == 100.0


async def test_stale_quotes_leave_the_rankings_and_are_flagged(store):
    store.quotes = {c: {**q, "at": 1.0} for c, q in store.quotes.items()}
    assert store.overview(0, 10)["active"] == []
    assert store.brief("000010")["stale"]


async def test_stocks_missing_the_latest_day_are_not_ranked(store):
    last = store.history["000010"][-1]["d"]
    store.history["000010"] = store.history["000010"][:-1]
    await store._analyze()
    table = store.flow_table("fi", 5, "buy", "ALL", 50)
    assert table["as_of"] == last
    assert [r["code"] for r in table["rows"]] == ["000020"]
    assert table["missing"] == 1


async def test_same_day_flows_are_refetched_until_final(settings, db, stocks):
    now = [at(16, 0)]
    store = Store(settings, db, FakeProvider(), lambda: now[0])
    store.stocks = stocks
    today = now[0].strftime("%Y%m%d")
    await store.sync_stock(stocks["000010"], today)
    db.run("UPDATE stock_daily SET d=? WHERE code='000010' AND d=(SELECT MAX(d) FROM stock_daily)", (today,))
    for hour, expected in ((17, True), (19, True), (20, False)):
        now[0], before = at(hour, 0), len(store.provider.daily_calls)
        await store.sync_stock(stocks["000010"], today)
        assert (len(store.provider.daily_calls) > before) is expected


async def test_backtest_runs_once_per_day_and_survives_restart(store, monkeypatch):
    seen = []
    monkeypatch.setattr("terminal.store.backtest.run", lambda panel, index: seen.append(panel.days[-1]) or {"rows": [{"now": ["000010", "zzz"]}]})
    await store.refresh_backtest()
    await store.refresh_backtest()
    assert len(seen) == 1
    assert seen[0] <= "20261214"
    assert store.backtest_view()["names"] == {"000010": "가나전자"}
    again = Store(store.settings, store.db, FakeProvider(), store.clock)
    again.stocks = store.stocks
    await again.refresh_backtest()
    assert again.backtest and again.provider.long_calls == 0


async def test_past_flows_are_filled_once(store, db):
    stock = store.stocks["000010"]
    db.run("DELETE FROM stock_daily WHERE code='000010' AND d < '20260301'")
    await store._fill_back(stock, "20260101")
    assert db.one("SELECT MIN(d) AS d FROM stock_daily WHERE code='000010'")["d"] == "20260101"
    calls = len(store.provider.daily_calls)
    await store._fill_back(stock, "20260101")
    assert len(store.provider.daily_calls) == calls


@pytest.mark.parametrize(("now", "flows", "day"), [((10, 0), True, "20261214"), ((16, 0), True, "20261214"), ((19, 0), True, "20261215"),
                                                   ((16, 0), False, "20261215"), ((10, 0, 14), True, "20261211")])
def test_backtest_uses_only_settled_weekdays(settings, db, now, flows, day):
    provider = FakeProvider()
    provider.has_flows = flows
    assert Store(settings, db, provider, lambda: at(*now))._backtest_day() == day


async def test_value_refresh_stops_when_the_source_keeps_failing(store, monkeypatch):
    calls = []

    async def broken(stock):
        calls.append(stock.code)
        raise ProviderError("한도 초과")

    monkeypatch.setattr("terminal.store.fetch_fundamentals", broken)
    monkeypatch.setattr("terminal.store.VALUE_GIVE_UP", 2)
    assert await store.attempt("value", store.refresh_value) is False
    assert len(calls) == 2 and store.status["value"]["error"].endswith("한도 초과")


async def test_value_refresh_is_kept_for_a_week(store, monkeypatch):
    calls = []

    async def fetch(stock):
        calls.append(stock.code)
        return None if stock.code == "000020" else {"income": 1.0}

    monkeypatch.setattr("terminal.store.fetch_fundamentals", fetch)
    await store.refresh_value()
    store.fundamentals = {}
    await store.refresh_value()
    assert sorted(calls) == sorted(s.code for s in store.value_stocks())
    store.fundamentals = {c: {**e, "at": e["at"] - 2 * 86400} for c, e in store.fundamentals.items()}
    await store.refresh_value()
    assert calls.count("000020") == 2 and calls.count("000010") == 1


async def test_leaders_are_saved_and_today_is_added_from_live_quotes(store, monkeypatch):
    frames = {f: pd.DataFrame(1000.0, index=[f"2026{n // 28 + 1:02d}{n % 28 + 1:02d}" for n in range(320)], columns=list(store.stocks))
              for f in ("o", "h", "l", "c")}
    frames["v"] = frames["c"] * 0 + 5e7
    calls = []

    async def panel(stocks, start):
        calls.append(start)
        return frames

    async def themes(cache, smallest, largest):
        return {"전자": list(store.stocks)}

    monkeypatch.setattr("terminal.store.fetch_panel", panel)
    monkeypatch.setattr("terminal.store.load_themes", themes)
    store.clock = lambda: datetime(2026, 12, 15, 11, 0, tzinfo=KST)
    assert await store.leaders_view() == {"result": None}
    await store.refresh_leaders()
    store._panel = None
    await store.refresh_leaders()
    assert len(calls) == 1  # 저장한 일봉과 결과를 다시 쓴다
    now = store.clock().timestamp()
    store.quotes = {c: {"price": 1100.0, "open": 1000.0, "high": 1100.0, "low": 1000.0, "pct": 10.0, "volume": 1, "value": 2e11, "at": now} for c in store.stocks}
    view = await store.leaders_view()
    assert view["live"]["day"] == "20261215" and view["partial"]
    assert {r["code"] for r in view["live"]["picks"]["breakout"]} == set(store.stocks)
    json.dumps(view, allow_nan=False)


async def test_value_covers_every_common_stock_and_prices_them_from_daily_bars(store, monkeypatch):
    extra = {"000050": ("작은회사", 3e10), "000060": ("엔에이치스팩34호", 5e10), "000070": ("한국제17호스팩", 4e10), "000080": ("아인스팩씨엔에스", 2e10)}
    store.stocks = {**store.stocks, **{c: Stock(c, n, "KOSDAQ", "전기·전자", cap, (), 1e8) for c, (n, cap) in extra.items()}}
    store.provider.universe = {"KOSPI": 1, "KOSDAQ": 1}
    assert [s.code for s in store.value_stocks()] == ["000010", "000020", "000030", "000050", "000080"]

    async def fetch(stock):
        return {"income": 1e9, "revenue": 1e10, "equity": 1e10, "total_equity": 1e10, "liabilities": 5e9,
                "current_assets": 2e9, "current_liabilities": 1e9, "as_of": "20260930", "years": []}

    monkeypatch.setattr("terminal.store.fetch_fundamentals", fetch)
    await store.refresh_value()
    assert not store._value_missing
    days = ["20261211", "20261214"]
    close = pd.DataFrame({"000050": [500.0, 550.0]}, index=days)
    store._panel = leaders.Panel(close, close, close, close, close * 0 + 1000)
    store.quotes = {k: v for k, v in store.quotes.items() if k != "000050"}
    small = next(r for r in store.value_table("ALL")["rows"] if r["code"] == "000050")
    assert small["price"] == 550.0 and small["pct"] == pytest.approx(10.0) and small["per"] == pytest.approx(550 / 10)
    assert store.value_table("ALL")["tracked"] == 5
