import json
import stat

import httpx
import pytest

from terminal.master import Stock
from terminal.providers import ProviderError
from terminal.providers.kis import KisProvider, RateLimiter, net_value, signed_change

SAMSUNG = Stock("005930", "삼성전자", "KOSPI", "전기·전자", 1e15)
INVESTOR = {"frgn_ntby_tr_pbmn": "-2153500", "orgn_ntby_tr_pbmn": "14200", "prsn_ntby_tr_pbmn": "1509000",
            "fund_ntby_tr_pbmn": "5000"}


class Server:
    def __init__(self, replies):
        self.replies, self.tokens, self.calls = replies, 0, []

    def __call__(self, request):
        if request.url.path == "/oauth2/tokenP":
            self.tokens += 1
            return httpx.Response(200, json={"access_token": f"t{self.tokens}", "expires_in": 86400})
        name = request.url.path.rsplit("/", 1)[1]
        self.calls.append((name, dict(request.url.params), dict(request.headers)))
        reply = self.replies[name]
        reply = reply.pop(0) if isinstance(reply, list) else reply
        return httpx.Response(200, json={"rt_cd": "0", **reply})


def provider(tmp_path, replies):
    server = Server(replies)
    return server, KisProvider("appkey-123456", "secret", tmp_path, 10000, httpx.MockTransport(server))


def test_sign_code_wins_over_unsigned_numbers():
    assert signed_change(100, 3.2, 5600, "5") == (-5600, -3.2)
    assert signed_change(100, -3.2, -5600, "5") == (-5600, -3.2)
    assert signed_change(100, 1.0, 10, "2") == (10, 1.0)


def test_net_value_falls_back_to_quantity_when_the_unit_is_wrong():
    assert net_value(1000, 10000, 100000) == 1e9
    assert net_value(1_000_000_000, 10000, 100000) == 1e9
    assert net_value(None, None, 100) is None


async def test_quotes_are_batched_by_thirty(tmp_path):
    row = {"inter_shrn_iscd": "005930", "inter2_prpr": "169900", "inter2_prdy_vrss": "5600", "prdy_vrss_sign": "5",
           "prdy_ctrt": "3.19", "acml_vol": "10", "acml_tr_pbmn": "2096867000000"}
    server, kis = provider(tmp_path, {"intstock-multprice": {"output": [row, {"inter_shrn_iscd": "1", "inter2_prpr": "0"}]}})
    quotes = await kis.quotes([SAMSUNG] * 31)
    assert len(server.calls) == 2
    assert quotes["005930"]["pct"] == -3.19
    assert list(quotes) == ["005930"]


async def test_market_converts_million_won(tmp_path):
    index = {"bstp_nmix_prpr": "4916.85", "bstp_nmix_prdy_vrss": "214.39", "prdy_vrss_sign": "5", "bstp_nmix_prdy_ctrt": "4.18",
             "ascn_issu_cnt": "98", "down_issu_cnt": "787", "stnr_issu_cnt": "22", "acml_tr_pbmn": "100"}
    _, kis = provider(tmp_path, {"inquire-index-price": {"output": index}, "inquire-investor-time-by-market": {"output": [INVESTOR]}})
    market = await kis.market("KOSPI")
    assert market["flows"]["f"] == -2_153_500_000_000
    assert (market["pct"], market["up"], market["value"]) == (-4.18, 98, 1e8)


async def test_daily_rows_are_sorted_and_skip_blank_days(tmp_path):
    day = {"stck_clpr": "1000", "acml_vol": "5", **INVESTOR}
    _, kis = provider(tmp_path, {
        "investor-trade-by-stock-daily": {"output2": [{**day, "stck_bsop_date": "20261214"}, {**day, "stck_bsop_date": "20261211"}, {"stck_clpr": ""}]},
        "inquire-investor-daily-by-market": {"output": [{"stck_bsop_date": "20261214", "bstp_nmix_prpr": "5131", **INVESTOR}]}})
    rows = await kis.stock_daily(SAMSUNG, "20261214")
    assert [r["d"] for r in rows] == ["20261211", "20261214"]
    assert rows[0]["pension"] == 5e9
    assert (await kis.market_daily("KOSPI", "20261214"))[0]["p"] == 1.509e12


async def test_token_is_cached_privately_and_reused(tmp_path):
    replies = {"investor-trend-estimate": {"output2": [{"bsop_hour_gb": "1", "frgn_fake_ntby_qty": "5", "orgn_fake_ntby_qty": "-3"}]}}
    server, kis = provider(tmp_path, replies)
    assert await kis.estimate(SAMSUNG) == [{"t": "09:30", "f": 5.0, "i": -3.0}]
    again_server, again = provider(tmp_path, replies)
    await again.estimate(SAMSUNG)
    saved = tmp_path / "kis_token.json"
    assert (server.tokens, again_server.tokens) == (1, 0)
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert "secret" not in json.loads(saved.read_text()).values()


async def test_rate_limit_is_retried_and_other_errors_are_reported(tmp_path):
    limited = {"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수 초과"}
    server, kis = provider(tmp_path, {"investor-trend-estimate": [limited, {"output2": []}]})
    assert await kis.estimate(SAMSUNG) == []
    assert len(server.calls) == 2
    _, broken = provider(tmp_path, {"investor-trend-estimate": {"rt_cd": "1", "msg_cd": "X", "msg1": "잘못된 종목"}})
    with pytest.raises(ProviderError, match="잘못된 종목"):
        await broken.estimate(SAMSUNG)


async def test_holiday_lookup_and_unsettled_rows(tmp_path):
    zero = {"stck_bsop_date": "20261215", "stck_clpr": "1000", "acml_vol": "5", "frgn_ntby_qty": "0", "orgn_ntby_qty": "0", "prsn_ntby_qty": "0"}
    _, kis = provider(tmp_path, {"chk-holiday": {"output": [{"bass_dt": "20261225", "opnd_yn": "N"}]},
                                 "investor-trade-by-stock-daily": {"output2": [zero]}})
    assert await kis.trades_on("20261225", "1000") is False
    assert await kis.trades_on("20261228", "1000") is None
    assert await kis.stock_daily(SAMSUNG, "20261215") == []


async def test_paper_key_judges_holidays_from_todays_bar(tmp_path):
    refused = {"rt_cd": "1", "msg_cd": "X", "msg1": "실전투자 도메인은 모의투자 앱키로 호출하실 수 없습니다."}
    bars = {"output": [{"stck_bsop_date": "20261224", "acml_vol": "10"}]}
    server, kis = provider(tmp_path, {"chk-holiday": refused, "inquire-daily-price": bars})
    assert await kis.trades_on("20261224", "0910") is True
    assert await kis.trades_on("20261225", "0850") is None
    assert await kis.trades_on("20261225", "0910") is None
    assert await kis.trades_on("20261225", "0931") is False
    assert [c[0] for c in server.calls].count("chk-holiday") == 1


def test_limiter_slows_once_per_burst_and_recovers():
    limit = RateLimiter(5)
    for _ in range(10):
        limit.slow_down()
    assert limit._gap == pytest.approx(0.3)
    for _ in range(200):
        limit.recover()
    assert limit._gap == pytest.approx(0.2)
