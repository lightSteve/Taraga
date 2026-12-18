"""데이터를 뒤에서 미리 받아 메모리에 두는 저장소. 화면 요청은 외부 API를 기다리지 않는다."""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from . import ai, analytics, backtest, dca, indicators, leaders, value
from .config import Settings
from .db import Database
from .diagnosis import Diagnosis
from .master import Stock, load_stocks, load_themes
from .providers import MARKETS, Provider, ProviderError, Row
from .providers.demo import DemoProvider
from .providers.fundamentals import fetch_fundamentals, fetch_monthly
from .providers.kis import KisProvider, previous_day
from .providers.yahoo import PANEL_DAYS, YahooProvider, fetch_global, fetch_panel

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
HISTORY_DAYS = 120
MAX_PAGES = 6
DAILY_WORKERS = 6
MARKET_INTERVAL = 20
SCAN_INTERVAL = 120
CLOSED_INTERVAL = 600
GLOBAL_INTERVAL = 300
DAILY_INTERVAL = 1800
RETRY_INTERVAL = 30
STALE_AFTER = 360
FINAL_AT = "1830"
ESTIMATE_TTL = 300
MAX_ONDEMAND = 60
BACKTEST_INTERVAL = 1800
BACKTEST_VERSION = 1
BACKTEST_CANDIDATES = {"KOSPI": 200, "KOSDAQ": 100}
FLOW_LOOKBACK_DAYS = 420
MAX_DEEP_PAGES = 16
DEEP_WORKERS = 2
VALUE_INTERVAL = 6 * 3600
VALUE_FILL_INTERVAL = 1800  # 아직 못 받은 종목이 있으면 이 간격으로 이어 받는다
SPAC = re.compile(r"스팩\d+호$|\d+호스팩$")
VALUE_MAX_AGE = 7 * 86400
VALUE_RETRY_AGE = 86400  # 자료가 없던 종목을 다시 물어보는 간격
VALUE_FAIL_WAIT = 300  # 화면에서 부른 조회가 실패하면 이 시간 동안 다시 부르지 않는다
VALUE_WORKERS = 2
VALUE_GIVE_UP = 8  # 연속 실패가 이만큼이면 이번 회차를 멈춘다
MAX_COMPARE = 5
LEADERS_INTERVAL = 1800
LEADERS_VERSION = 1
LEADERS_TTL = 30
FLOW_STEP = 20  # 수급이 모인 종목이 이만큼 늘면 다시 검증한다
MAX_MONTHLY = 100


def make_provider(settings: Settings) -> Provider:
    if settings.demo:
        return DemoProvider()
    if settings.has_kis:
        return KisProvider(settings.kis_key or "", settings.kis_secret or "", settings.data_dir, settings.kis_rps)
    return YahooProvider()


def in_window(now: datetime, start: int, end: int) -> bool:
    return now.weekday() < 5 and start <= now.hour * 100 + now.minute < end


def last_settled_day(now: datetime) -> str:
    """투자자별 매매가 확정된 가장 최근 날짜 후보. 당일 자료는 장 마감 후에만 쓴다."""
    settled = now if now.hour * 100 + now.minute >= 1550 else now - timedelta(days=1)
    return settled.strftime("%Y%m%d")


class Store:
    def __init__(self, settings: Settings, db: Database, provider: Provider | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(KST)) -> None:
        self.settings, self.db, self.clock = settings, db, clock
        self.provider = provider or make_provider(settings)
        self.stocks: dict[str, Stock] = {}
        self.quotes: dict[str, Row] = {}
        self.markets: dict[str, Row] = {}
        self.market_history: dict[str, list[Row]] = {}
        self.history: dict[str, list[Row]] = {}
        self.summaries: dict[str, Row] = {}
        self.scores: dict[str, Row] = {}
        self.validation: Row | None = None
        self.global_groups: list[Row] = []
        self.backtest: Row | None = None
        self.fundamentals: dict[str, Row] = {}
        self._value_errors: dict[str, tuple[float, str]] = {}
        self.diagnosis = Diagnosis(self, None if settings.demo else ai.provider_from_env())
        self._group_shares: dict[str, float] = {}
        self._monthly: dict[str, tuple[str, tuple[list[str], dict[str, list[float | None]]]]] = {}
        self._value_missing = True
        self.themes: dict[str, list[str]] = {}
        self.leaders: Row | None = None
        self._panel: leaders.Panel | None = None
        self._leaders_live: tuple[float, Row] | None = None
        self.status: dict[str, Row] = {}
        self._trading: dict[str, bool] = {}
        self._synced: dict[str, datetime] = {}
        self._extra: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._estimates: dict[str, tuple[float, list[Row]]] = {}
        self._tasks: list[asyncio.Task[None]] = []

    # ── 수명 주기 ──
    async def start(self) -> None:
        jobs: list[tuple[str, Callable[[], Awaitable[None]], Callable[[], float]]] = [
            ("market", self.refresh_market, lambda: self._pace(max(MARKET_INTERVAL, self.provider.quote_interval / 5))),
            ("quotes", self.refresh_quotes, lambda: self._pace(self.provider.quote_interval)),
            ("daily", self.refresh_daily, lambda: DAILY_INTERVAL),
            ("global", self.refresh_global, lambda: GLOBAL_INTERVAL),
            ("backtest", self.refresh_backtest, lambda: BACKTEST_INTERVAL),
            ("value", self.refresh_value, lambda: VALUE_FILL_INTERVAL if self._value_missing else VALUE_INTERVAL),
            ("leaders", self.refresh_leaders, lambda: LEADERS_INTERVAL),
        ]
        if self.provider.name == "kis":
            jobs.append(("scan", self.refresh_scan, lambda: self._pace(SCAN_INTERVAL)))
        self._tasks = [asyncio.create_task(self._run(jobs), name="store")]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.provider.close()

    def _pace(self, seconds: float) -> float:
        busy = in_window(self.clock(), 850, 1550) and self.trading_today() is not False
        return seconds if busy else max(seconds, CLOSED_INTERVAL)

    def trading_today(self) -> bool | None:
        return self._trading.get(self.clock().strftime("%Y%m%d"))

    def live(self) -> bool:
        """정규장(09:00~15:30)이 열려 있는지. 휴장일이면 False."""
        return in_window(self.clock(), 900, 1530) and self.trading_today() is not False

    def session_name(self) -> str:
        now = self.clock()
        if now.weekday() >= 5 or self.trading_today() is False:
            return "휴장일"
        return "장중" if self.live() else "장 시작 전" if now.hour < 9 else "장 마감"

    async def _run(self, jobs: list[tuple[str, Callable[[], Awaitable[None]], Callable[[], float]]]) -> None:
        while not self.stocks:
            await self.attempt("master", self.refresh_master)
            if not self.stocks:
                await asyncio.sleep(RETRY_INTERVAL)
        # 일별 작업이 시세 공급자의 묶음 조회 결과를 재사용하므로 시세를 먼저 한 번 받는다.
        await self.attempt("quotes", self.refresh_quotes)
        await asyncio.gather(*(self._loop(*job) for job in jobs), self._master_loop())

    async def _master_loop(self) -> None:
        while True:
            await asyncio.sleep(6 * 3600)
            await self.attempt("master", self.refresh_master)

    async def _loop(self, name: str, job: Callable[[], Awaitable[None]], interval: Callable[[], float]) -> None:
        if name == "quotes" and self.quotes:
            await asyncio.sleep(interval())
        while True:
            ok = await self.attempt(name, job)
            await asyncio.sleep(interval() if ok else RETRY_INTERVAL)

    async def attempt(self, name: str, job: Callable[[], Awaitable[None]]) -> bool:
        """실패해도 이전 데이터는 남기고, 실패 사실은 상태에 기록해 화면에 보여준다."""
        before = self.status.get(name, {})
        try:
            await job()
        except ProviderError as exc:
            logger.warning("%s 갱신 실패: %s", name, exc)
            error = str(exc)
        except Exception as exc:
            logger.exception("%s 갱신 중 오류", name)
            error = f"처리 중 오류가 났습니다 ({type(exc).__name__})."
        else:
            self.status = {**self.status, name: {"ok_at": time.time(), "error": None}}
            return True
        self.status = {**self.status, name: {"ok_at": before.get("ok_at"), "error": error}}
        return False

    # ── 갱신 작업 ──
    async def refresh_master(self) -> None:
        self.stocks = await load_stocks(self.settings.data_dir / "master")
        self._group_shares = {}

    def universe(self) -> list[Stock]:
        """시가총액 상위 보통주. 거래정지 종목과 우선주는 뺀다."""
        picked = []
        for market in MARKETS:
            members = [s for s in self.stocks.values()
                       if s.market == market and s.code.endswith("0") and "거래정지" not in s.flags]
            picked += members[:self.provider.universe[market]]
        return picked

    def value_stocks(self) -> list[Stock]:
        """재무 분석 대상인 코스피·코스닥 보통주 전체. 시가총액 상위와 관심종목부터 받는다. 스팩은 뺀다."""
        rest = sorted((s for s in self.stocks.values() if s.code.endswith("0") and "거래정지" not in s.flags and not SPAC.search(s.name)),
                      key=lambda s: -s.cap)
        return list({s.code: s for s in self.universe() + self._watched() + rest}.values())

    def _watched(self) -> list[Stock]:
        saved = [r["code"] for r in self.db.rows("SELECT DISTINCT code FROM watchlist")]
        recent = sorted(self._extra, key=self._extra.__getitem__)[-MAX_ONDEMAND:]
        return [self.stocks[c] for c in dict.fromkeys(saved + recent) if c in self.stocks]

    async def refresh_quotes(self) -> None:
        wanted = {s.code: s for s in self.universe() + self._watched()}
        await self._update_quotes(list(wanted.values()))

    async def _update_quotes(self, stocks: list[Stock]) -> None:
        """받는 동안 다른 갱신이 끝났을 수 있으므로, 응답이 온 뒤의 값에 합치고 더 새로운 시세를 남긴다."""
        fresh = await self.provider.quotes(stocks)
        kept = {c: q for c, q in fresh.items() if q["at"] >= self.quotes.get(c, {}).get("at", 0)}
        self.quotes = {**self.quotes, **kept}

    def is_stale(self, code: str) -> bool:
        """장중인데 여러 번 갱신을 놓친 시세."""
        limit = max(STALE_AFTER, self.provider.quote_interval * 2.5)
        return self.live() and time.time() - self.quotes[code]["at"] > limit

    async def refresh_scan(self) -> None:
        await self._update_quotes(list(self.stocks.values()))

    async def refresh_market(self) -> None:
        today = self.clock().strftime("%Y%m%d")
        if today not in self._trading and (known := await self._ask_trading(today)) is not None:
            self._trading = {today: known}
        fetched = await asyncio.gather(*(self.provider.market(m) for m in MARKETS))
        self.markets = dict(zip(MARKETS, fetched, strict=False))
        now = self.clock()
        if not self.live() or not self.provider.has_flows or self.provider.name == "demo":
            return
        for market, row in self.markets.items():
            if row["flows"]:
                self.db.save_intraday({"market": market, "d": now.strftime("%Y%m%d"), "t": now.strftime("%H:%M"),
                                       "c": row["price"], **{k: row["flows"][k] for k in "fip"}})

    async def _ask_trading(self, day: str) -> bool | None:
        try:
            return await self.provider.trades_on(day, self.clock().strftime("%H%M"))
        except ProviderError as exc:
            logger.warning("휴장일 확인 실패, 평일 기준으로 판단: %s", exc)
            return None

    async def refresh_global(self) -> None:
        self.global_groups = await fetch_global()

    async def refresh_daily(self) -> None:
        end = last_settled_day(self.clock())
        for market in MARKETS:
            rows = await self._pages(lambda day, m=market: self.provider.market_daily(m, day), end)
            if rows:
                self.db.save_market_daily(market, rows)
            self.market_history = {**self.market_history, market: self._market_rows(market, end)}
        latest = self.market_history["KOSPI"][-1]["d"] if self.market_history["KOSPI"] else end
        wanted = list({s.code: s for s in self.universe() + self._watched()}.values())
        # 이미 저장된 과거로 먼저 화면을 채운 뒤 새 자료를 받는다.
        self._load_history([s.code for s in wanted])
        await self._analyze()
        gate, errors = asyncio.Semaphore(DAILY_WORKERS), []

        async def sync(stock: Stock) -> None:
            async with gate:
                try:
                    await self.sync_stock(stock, latest)
                except ProviderError as exc:
                    errors.append(str(exc))

        await asyncio.gather(*(sync(s) for s in wanted))
        self._load_history([s.code for s in wanted])
        await self._analyze()
        if errors and len(errors) > len(wanted) * 0.1:
            raise ProviderError(f"종목 {len(errors)}개의 일별 수급을 받지 못했습니다: {errors[0]}")

    async def sync_stock(self, stock: Stock, latest: str) -> None:
        # 가격만 있는 행은 수급 공급자로 바꾼 뒤 다시 받아야 하므로 세지 않는다.
        usable = "AND f IS NOT NULL" if self.provider.has_flows else ""
        have = self.db.one(f"SELECT MAX(d) AS last, COUNT(*) AS n FROM stock_daily WHERE code=? {usable}", (stock.code,))
        if have and have["last"] and have["last"] >= latest and have["n"] >= analytics.MIN_HISTORY and self._is_final(stock, latest):
            return
        need = HISTORY_DAYS if not have or have["n"] < analytics.MIN_HISTORY else 1
        rows = await self._pages(lambda day: self.provider.stock_daily(stock, day), latest, need, have and have["last"])
        if rows:
            self.db.save_stock_daily(stock.code, rows)
        self._synced = {**self._synced, stock.code: self.clock()}

    def _is_final(self, stock: Stock, latest: str) -> bool:
        """당일 수급은 저녁까지 정정될 수 있어, 확정 시각 이후에 받은 것만 최종으로 본다."""
        now, synced = self.clock(), self._synced.get(stock.code)
        if latest < now.strftime("%Y%m%d"):
            return True
        return synced is not None and synced.strftime("%Y%m%d%H%M") >= latest + FINAL_AT

    async def _pages(self, fetch: Callable[[str], Awaitable[list[Row]]], end: str, need: int = HISTORY_DAYS,
                     known: str | None = None) -> list[Row]:
        """끝 날짜에서 과거로 넘기며 모은다. 저장해둔 날짜(known)에 닿으면 멈춘다."""
        found: dict[str, Row] = {}
        cursor = end
        for _ in range(MAX_PAGES):
            page = [r for r in await fetch(cursor) if r["d"] <= end]
            fresh = {r["d"]: r for r in page if r["d"] not in found}
            if not fresh:
                break
            found |= fresh
            oldest = min(fresh)
            if (known and oldest <= known) or (need > 1 and len(found) >= need):
                break
            cursor = previous_day(oldest)
        return [found[d] for d in sorted(found)]

    # ── 백테스트 (거래일마다 한 번) ──
    def _candidates(self) -> list[Stock]:
        """과거 시점의 상위 종목을 되살릴 수 있게 실제 대상보다 넓게 잡는다."""
        commons = [s for s in self.stocks.values() if s.code.endswith("0")]
        return [s for m, n in BACKTEST_CANDIDATES.items() for s in [c for c in commons if c.market == m][:n]]

    def _backtest_day(self) -> str:
        """가격과 수급이 모두 확정된 마지막 평일."""
        day = self.clock()
        if not self.provider.has_flows and day.hour * 100 + day.minute >= 1550 or day.strftime("%H%M") >= FINAL_AT:
            day += timedelta(days=1)
        day -= timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        return day.strftime("%Y%m%d")

    async def refresh_backtest(self) -> None:
        end, key = self._backtest_day(), f"backtest:{self.provider.name}"
        saved = self.db.get_json(key)
        if saved and saved["version"] == BACKTEST_VERSION:
            self.backtest = saved["result"]
            if saved["end"] == end:
                return
        stocks = self._candidates()
        history, index = await self.provider.long_history(stocks)
        history = {c: [r for r in rows if r["d"] <= end] for c, rows in history.items()}
        flows = await self._deep_flows(stocks, history, end) if self.provider.has_flows else {}
        caps = {s.code: s.cap for s in stocks}

        def compute() -> Row | None:
            return backtest.run(backtest.build_panel({c: r for c, r in history.items() if r}, caps, flows), index)

        result = await asyncio.to_thread(compute)
        if result is None:
            raise ProviderError("백테스트에 필요한 과거 자료가 부족합니다.")
        self.backtest = result
        self.db.put_json(key, {"version": BACKTEST_VERSION, "end": end, "result": result})

    async def _deep_flows(self, stocks: list[Stock], history: dict[str, list[Row]], end: str) -> dict[str, list[Row]]:
        if self.provider.name == "demo":
            return history
        oldest = (datetime.strptime(end, "%Y%m%d") - timedelta(days=FLOW_LOOKBACK_DAYS)).strftime("%Y%m%d")
        gate, errors = asyncio.Semaphore(DEEP_WORKERS), []

        async def fill(stock: Stock) -> None:
            async with gate:
                try:
                    await self.sync_stock(stock, end)
                    await self._fill_back(stock, oldest)
                except ProviderError as exc:
                    errors.append(str(exc))

        await asyncio.gather(*(fill(s) for s in stocks))
        if len(errors) > len(stocks) * 0.2:
            raise ProviderError(f"과거 수급을 {len(errors)}개 종목에서 받지 못했습니다: {errors[0]}")
        return {s.code: self.db.rows("SELECT d, val, f, i FROM stock_daily WHERE code=? AND d<=? ORDER BY d", (s.code, end))
                for s in stocks}

    async def _fill_back(self, stock: Stock, oldest: str) -> None:
        """저장된 가장 이른 날짜부터 과거로 채운다. 끝까지 받은 종목은 다시 묻지 않는다."""
        key = f"deep:{stock.code}"
        done = self.db.get_json(key)
        if done and done <= oldest:
            return
        row = self.db.one("SELECT MIN(d) AS d FROM stock_daily WHERE code=? AND f IS NOT NULL", (stock.code,))
        cursor = row["d"] if row and row["d"] else None
        for _ in range(MAX_DEEP_PAGES):
            if cursor is None or cursor <= oldest:
                break
            page = [r for r in await self.provider.stock_daily(stock, previous_day(cursor)) if r["d"] < cursor]
            if not page:
                break  # 상장일에 닿았다
            self.db.save_stock_daily(stock.code, page)
            cursor = page[0]["d"]
        self.db.put_json(key, oldest)

    def backtest_view(self) -> Row:
        if self.backtest is None:
            return {"result": None}
        codes = {c for row in self.backtest["rows"] for c in row["now"]}
        return {"result": self.backtest, "names": {c: self.stocks[c].name for c in codes if c in self.stocks}}

    # ── 주도주 기법 ──
    def _flow_frames(self, panel: leaders.Panel) -> tuple[pd.DataFrame, pd.DataFrame] | tuple[None, None]:
        rows = self.db.rows("SELECT code, d, f, i FROM stock_daily WHERE f IS NOT NULL AND i IS NOT NULL AND d>=?", (str(panel.c.index[0]),))
        if not rows:
            return None, None
        wide = pd.DataFrame(rows).pivot(index="d", columns="code")
        foreign, inst = (wide[k].reindex(index=panel.c.index, columns=panel.c.columns).astype(float) for k in ("f", "i"))
        return foreign, inst

    async def refresh_leaders(self) -> None:
        """전 종목 일봉은 거래일마다 한 번 받고, 수급이 더 모이면 검증만 다시 한다."""
        key, path = f"leaders:{self.provider.name}", self.settings.data_dir / f"panel-{self.provider.name}.npz"
        end = self._price_day()
        self.themes = await load_themes(self.settings.data_dir / "master", *leaders.THEME_SIZE)
        saved = self.db.get_json(key)
        if saved and saved["version"] == LEADERS_VERSION:
            self.leaders = saved["result"]
        if self._panel is None:
            self._panel = await asyncio.to_thread(leaders.Panel.load, path)
        fresh = not saved or saved["version"] != LEADERS_VERSION
        if self._panel is None or not saved or saved["end"] != end:
            stocks = [s for s in self.stocks.values() if s.code.endswith("0")]
            start = (datetime.strptime(end, "%Y%m%d") - timedelta(days=PANEL_DAYS)).strftime("%Y-%m-%d")
            frames = self.provider.panel(stocks) if isinstance(self.provider, DemoProvider) else await fetch_panel(stocks, start)
            self._panel = await asyncio.to_thread(leaders.make_panel, {k: f[f.index <= end] for k, f in frames.items()})
            await asyncio.to_thread(self._panel.save, path)
            fresh = True
        panel = self._panel
        foreign, inst = await asyncio.to_thread(self._flow_frames, panel)
        covered = 0 if foreign is None else int(foreign.notna().any().sum())
        if not fresh and covered < saved["covered"] + FLOW_STEP:
            return
        result = await asyncio.to_thread(leaders.evaluate, panel, self.themes, foreign, inst)
        self.leaders, self._leaders_live = result, None
        self.db.put_json(key, {"version": LEADERS_VERSION, "end": end, "covered": covered, "result": result})

    def _price_day(self) -> str:
        """종가가 확정된 마지막 평일."""
        day = self.clock()
        if day.strftime("%H%M") < "1600":
            day -= timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        return day.strftime("%Y%m%d")

    def _live_panel(self, panel: leaders.Panel) -> leaders.Panel:
        """한국투자증권으로 전 종목 시세를 받고 있으면 오늘 봉을 붙인다."""
        now = self.clock()
        today = now.strftime("%Y%m%d")
        if self.provider.name != "kis" or now.weekday() >= 5 or now.hour < 9 or self.trading_today() is False or panel.end >= today:
            return panel
        opened = now.replace(hour=9, minute=0, second=0, microsecond=0).timestamp()
        bars = {c: {"o": q["open"], "h": q["high"], "l": q["low"], "c": q["price"], "v": q["value"] / q["price"]}
                for c, q in self.quotes.items() if q["at"] >= opened and q["volume"] and q["open"] and c in panel.c.columns}
        return panel.with_day(today, bars) if len(bars) > panel.c.shape[1] * 0.5 else panel

    async def leaders_view(self) -> Row:
        if self._panel is None or self.leaders is None:
            return {"result": None}
        async with self._locks.setdefault("leaders", asyncio.Lock()):
            if self._leaders_live is None or time.time() - self._leaders_live[0] > LEADERS_TTL:
                panel = self._panel.tail(leaders.LIVE_DAYS)

                def compute() -> Row:
                    current = self._live_panel(panel)
                    return leaders.today(current, self.themes, *self._flow_frames(current))

                self._leaders_live = (time.time(), await asyncio.to_thread(compute))
        live = self._leaders_live[1]
        names = {c for t in live["themes"] for c in t["top"]} | {p["leader"] for rows in live["picks"].values() for p in rows if p["leader"]}
        picks = {k: [{**self._panel_brief(p["code"], live["day"]), **p} for p in rows if p["code"] in self.stocks] for k, rows in live["picks"].items()}
        return {"result": self.leaders, "live": {**live, "picks": picks}, "names": {c: self.stocks[c].name for c in names if c in self.stocks},
                "partial": live["day"] == self.clock().strftime("%Y%m%d") and self.live(),
                "techniques": leaders.TECHNIQUES, "exits": leaders.EXITS, "moods": leaders.MOOD_LABELS}

    def _panel_brief(self, code: str, day: str | None = None) -> Row:
        """시세를 따로 받지 않는 종목은 일봉의 값으로 채운다."""
        brief, panel = self.brief(code), self._panel
        if brief["price"] is not None or panel is None or day not in (None, panel.end) or code not in panel.c.columns:
            return brief
        closes = panel.c[code].dropna()
        if len(closes) < 2:
            return brief
        return {**brief, "price": float(closes.iloc[-1]), "pct": float(closes.iloc[-1] / closes.iloc[-2] - 1) * 100,
                "value": float(closes.iloc[-1] * panel.v[code].iloc[-1])}

    # ── 재무제표와 저평가 점수 ──
    def _needs_fundamentals(self, code: str) -> bool:
        saved = self.fundamentals.get(code)
        return saved is None or time.time() - saved["at"] > (VALUE_MAX_AGE if saved["data"] else VALUE_RETRY_AGE)

    async def _fetch_value(self, stock: Stock) -> None:
        data = self.provider.fundamentals(stock) if isinstance(self.provider, DemoProvider) else await fetch_fundamentals(stock)
        entry = {"at": time.time(), "data": data}
        self.db.put_json(f"fund:{stock.code}", entry)
        self.fundamentals = {**self.fundamentals, stock.code: entry}

    async def refresh_value(self) -> None:
        self.fundamentals = {**self.db.json_prefix("fund:"), **self.fundamentals}
        wanted = [s for s in self.value_stocks() if self._needs_fundamentals(s.code)]
        gate, errors, streak = asyncio.Semaphore(VALUE_WORKERS), [], 0

        async def fill(stock: Stock) -> None:
            nonlocal streak
            async with gate:
                if streak >= VALUE_GIVE_UP:
                    return
                try:
                    await self._fetch_value(stock)
                    streak = 0
                except ProviderError as exc:
                    errors.append(str(exc))
                    streak += 1

        await asyncio.gather(*(fill(s) for s in wanted))
        self._value_missing = any(s.code not in self.fundamentals for s in self.value_stocks())
        if streak >= VALUE_GIVE_UP or len(errors) > max(5, len(wanted) * 0.2):
            raise ProviderError(f"재무제표를 {len(errors)}개 종목에서 받지 못했습니다: {errors[0]}")

    def _all_shares(self, code: str) -> float:
        """보통주와 우선주를 합친 상장주식수. 같은 회사는 종목코드 앞 다섯 자리가 같다."""
        if not self._group_shares:
            totals: dict[str, float] = {}
            for s in self.stocks.values():
                totals[s.code[:5]] = totals.get(s.code[:5], 0) + s.shares
            self._group_shares = totals
        return self._group_shares.get(code[:5], 0)

    def _metrics(self, code: str) -> Row | None:
        saved = self.fundamentals.get(code)
        if not saved or not saved["data"] or code not in self.stocks:
            return None
        return value.metrics(saved["data"], self._price(code), self._all_shares(code))

    def _valuations(self) -> tuple[dict[str, Row], dict[str, Row]]:
        found = {s.code: m for s in self.value_stocks() if (m := self._metrics(s.code))}
        return found, value.peer_medians((self.stocks[c].sector, m) for c, m in found.items())

    def _evaluate(self, code: str, m: Row, peers: dict[str, Row]) -> Row:
        return value.evaluate(m, peers.get(self.stocks[code].sector, peers[""]), self._price(code))

    def _price(self, code: str) -> float | None:
        """시세를 받는 종목은 현재가, 나머지는 주도주 화면에 쓰는 전 종목 일봉의 마지막 종가."""
        live = self.quotes.get(code, {}).get("price")
        if live is not None or self._panel is None or code not in self._panel.c.columns:
            return live
        closes = self._panel.c[code].dropna()
        return float(closes.iloc[-1]) if len(closes) else None

    def value_table(self, market: str) -> Row:
        found, peers = self._valuations()
        rows = [{**self._panel_brief(c), **e} for c, m in found.items()
                if market in ("ALL", self.stocks[c].market) and (e := self._evaluate(c, m, peers))["score"]]
        tracked = [s for s in self.value_stocks() if market in ("ALL", s.market)]
        return {"rows": sorted(rows, key=lambda r: -r["score"]["total"]), "tracked": len(tracked), "labels": value.LABELS,
                "waiting": sum(s.code not in self.fundamentals for s in tracked)}

    def _recent_error(self, code: str) -> str | None:
        at, text = self._value_errors.get(code, (0.0, ""))
        return text if time.time() - at < VALUE_FAIL_WAIT else None

    def has_value(self, code: str) -> bool:
        """외부 조회 없이 답할 수 있는지."""
        return not self._needs_fundamentals(code) or self._recent_error(code) is not None

    async def stock_value(self, code: str) -> Row:
        """재무 평가와 거래량 신호. 재무제표를 못 받아도 거래량 신호는 보여준다."""
        stock = self.stocks[code]
        async with self._locks.setdefault(f"value:{code}", asyncio.Lock()):
            error = self._recent_error(code) if self._needs_fundamentals(code) else None
            if self._needs_fundamentals(code) and error is None:
                try:
                    await self._fetch_value(stock)
                except ProviderError as exc:
                    error = str(exc)
                    self._value_errors = {**self._value_errors, code: (time.time(), error)}
        _, peers = self._valuations()
        m, rows = self._metrics(code), self.history.get(code, [])
        saved = self.fundamentals.get(code)
        return {"value": self._evaluate(code, m, peers) if m else None, "labels": value.LABELS, "weights": value.WEIGHTS,
                "years": saved["data"]["years"] if saved and saved["data"] else [], "signal": indicators.volume_signal(rows),
                "flows5": self.summaries.get(code, {}).get("periods", {}).get("5"), "error": error}

    async def dca_view(self, code: str, years: int) -> Row:
        stock, today = self.stocks[code], self.clock().strftime("%Y%m%d")
        async with self._locks.setdefault(f"dca:{code}", asyncio.Lock()):
            cached = self._monthly.get(code)
            if not cached or cached[0] != today:
                data = self.provider.monthly(stock) if isinstance(self.provider, DemoProvider) else await fetch_monthly(stock)
                kept = list(self._monthly.items())[-(MAX_MONTHLY - 1):]
                self._monthly = {**dict(kept), code: (today, data)}
        months, series = self._monthly[code][1]
        return {"result": dca.compare(months, series, years), "name": stock.name}

    def has_monthly(self, code: str) -> bool:
        return self._monthly.get(code, ("",))[0] == self.clock().strftime("%Y%m%d")

    async def compare(self, codes: list[str]) -> Row:
        await asyncio.gather(*(self.ensure_stock(self.stocks[c]) for c in codes))
        await asyncio.gather(*(self.stock_value(c) for c in codes))
        _, peers = self._valuations()
        rows = []
        for code in codes:
            m, periods = self._metrics(code), self.summaries.get(code, {}).get("periods", {})
            rows.append({**self.brief(code), "value": self._evaluate(code, m, peers) if m else None, "periods": periods,
                         "ret20": analytics.period_return(self.history.get(code, []), 20),
                         "flow_score": self.scores.get(code, {}).get("score"), "closes": {r["d"]: r["c"] for r in self.history.get(code, [])}})
        days = sorted(set.intersection(*(set(r["closes"]) for r in rows))) if rows else []
        return {"days": days, "rows": [{**r, "closes": [r["closes"][d] for d in days]} for r in rows]}

    def _load_history(self, codes: list[str]) -> None:
        self.history = {**self.history, **{c: rows for c in codes if (rows := self._stock_rows(c))}}

    def _stock_rows(self, code: str) -> list[Row]:
        rows = self.db.rows("SELECT * FROM stock_daily WHERE code=? ORDER BY d DESC LIMIT ?", (code, HISTORY_DAYS))
        return rows[::-1]

    def _market_rows(self, market: str, end: str) -> list[Row]:
        rows = self.db.rows("SELECT * FROM market_daily WHERE market=? AND d<=? ORDER BY d DESC LIMIT ?",
                            (market, end, HISTORY_DAYS))
        return rows[::-1]

    async def _analyze(self) -> None:
        universe = {s.code for s in self.universe()}
        every = dict(self.history)
        latest = self._latest(every[c][-1]["d"] for c in universe & every.keys())
        # 마지막 날짜가 다른 종목을 섞으면 기간이 어긋나므로 같은 날짜까지 받은 종목만 비교한다.
        history = {c: every[c] for c in universe & every.keys() if every[c][-1]["d"] == latest}

        def compute() -> tuple[dict[str, Row], dict[str, Row], Row | None]:
            summaries = {c: s for c, rows in every.items() if (s := analytics.summarize_flows(rows))}
            return summaries, analytics.score_universe(history), analytics.validate_score(history)

        self.summaries, self.scores, self.validation = await asyncio.to_thread(compute)

    # ── 종목 상세 (처음 보는 종목만 즉석 조회) ──
    async def ensure_stock(self, stock: Stock) -> None:
        self._extra = {**self._extra, stock.code: time.time()}
        async with self._locks.setdefault(stock.code, asyncio.Lock()):  # 같은 종목을 동시에 두 번 받지 않는다
            tasks = []
            if stock.code not in self.quotes:
                tasks.append(self._quote_one(stock))
            if stock.code not in self.history:
                tasks.append(self._history_one(stock))
            await asyncio.gather(*tasks)
        self._forget_old()

    def is_cached(self, code: str) -> bool:
        return code in self.quotes and code in self.history

    def _forget_old(self) -> None:
        """즉석 조회한 종목은 최근 것만 메모리에 둔다. 저장된 기록은 DB에 남는다."""
        if len(self._extra) <= MAX_ONDEMAND:
            return
        keep = {s.code for s in self.universe() + self._watched()}
        self._extra = {c: t for c, t in self._extra.items() if c in keep}
        self.history = {c: rows for c, rows in self.history.items() if c in keep}
        self.summaries = {c: s for c, s in self.summaries.items() if c in keep}

    async def _quote_one(self, stock: Stock) -> None:
        await self._update_quotes([stock])

    async def _history_one(self, stock: Stock) -> None:
        days = self.market_history.get("KOSPI")
        await self.sync_stock(stock, days[-1]["d"] if days else last_settled_day(self.clock()))
        self._load_history([stock.code])
        if summary := analytics.summarize_flows(self.history.get(stock.code, [])):
            self.summaries = {**self.summaries, stock.code: summary}

    async def estimate(self, stock: Stock) -> list[Row]:
        at, rows = self._estimates.get(stock.code, (0.0, []))
        if time.time() - at < ESTIMATE_TTL or not self.live():
            return rows if time.time() - at < ESTIMATE_TTL else []
        try:
            rows = await self.provider.estimate(stock)
        except ProviderError as exc:
            logger.info("장중 가집계 없음 (%s): %s", stock.code, exc)
            rows = []
        self._estimates = {**self._estimates, stock.code: (time.time(), rows)}
        return rows

    # ── 화면용 조회 ──
    @staticmethod
    def _latest(days: Iterable[str]) -> str | None:
        return max(days, default=None)

    def brief(self, code: str) -> Row:
        stock, quote = self.stocks[code], self.quotes.get(code, {})
        return {"code": code, "name": stock.name, "market": stock.market, "sector": stock.sector, "cap": stock.cap,
                "flags": stock.flags, "price": quote.get("price"), "pct": quote.get("pct"), "value": quote.get("value"),
                "stale": bool(quote) and self.is_stale(code)}

    def meta(self) -> Row:
        return {"provider": self.provider.name, "label": self.provider.label, "has_flows": self.provider.has_flows,
                "open": self.live(), "session": self.session_name(), "now": time.time(), "status": self.status, "ready": bool(self.quotes)}

    def overview(self, min_value: float, limit: int) -> Row:
        today = self.clock().strftime("%Y%m%d")
        markets = {}
        for name, row in self.markets.items():
            intraday = self.db.rows("SELECT t, c, f, i, p FROM market_intraday WHERE market=? AND d=? ORDER BY t",
                                    (name, today))
            markets[name] = {**row, "summary": analytics.describe_market(row["flows"], row["pct"], self.live()), "intraday": intraday,
                             "history": [{k: r[k] for k in ("d", "c", "f", "i", "p")} for r in self.market_history.get(name, [])[-60:]]}
        live = [c for c, q in self.quotes.items() if c in self.stocks and (q.get("value") or 0) >= min_value
                and q.get("volume") and "거래정지" not in self.stocks[c].flags and not self.is_stale(c)]
        by_pct = sorted(live, key=lambda c: self.quotes[c]["pct"], reverse=True)
        by_value = sorted(live, key=lambda c: self.quotes[c]["value"], reverse=True)
        return {
            "markets": markets, "scanned": len(self.quotes),
            "up": [self.brief(c) for c in by_pct[:limit] if self.quotes[c]["pct"] > 0],
            "down": [self.brief(c) for c in by_pct[::-1][:limit] if self.quotes[c]["pct"] < 0],
            "active": [self.brief(c) for c in by_value[:limit]],
        }

    def flow_table(self, investor: str, days: int, side: str, market: str, limit: int) -> Row:
        key, rows = str(days), []
        sign = 1 if side == "buy" else -1
        tracked = {s.code for s in self.universe()}
        ready = tracked & self.summaries.keys()
        latest = self._latest(self.summaries[c]["as_of"] for c in ready)
        missing = len(tracked) - sum(self.summaries[c]["as_of"] == latest for c in ready)
        for code in (c for c in ready if self.summaries[c]["as_of"] == latest):
            summary, period = self.summaries[code], self.summaries[code]["periods"].get(key)
            if period is None or (market != "ALL" and self.stocks[code].market != market):
                continue
            if investor == "both":
                if period["f"] * sign <= 0 or period["i"] * sign <= 0:
                    continue
                net, ratio, run = period["fi"], period["fi_ratio"], summary["streak"]["fi"]
            else:
                net, ratio, run = period[investor], period[f"{investor}_ratio"], summary["streak"][investor]
            if net * sign > 0:
                rows.append({**self.brief(code), "net": net, "ratio": ratio, "streak": run, "ret": period["ret"],
                             "f": period["f"], "i": period["i"], "p": period["p"]})
        rows = sorted(rows, key=lambda r: r["net"] * sign, reverse=True)
        return {"rows": rows[:limit], "total": len(rows), "as_of": latest, "tracked": len(tracked), "missing": missing}

    def heatmap(self) -> list[Row]:
        sectors: dict[str, list[Row]] = {}
        latest = self._latest(s["as_of"] for s in self.summaries.values())
        for stock in self.universe():
            if stock.code in self.quotes:
                summary, brief = self.summaries.get(stock.code), self.brief(stock.code)
                five = summary["periods"].get("5", {}) if summary and summary["as_of"] == latest else {}
                item = {**brief, "pct": None if brief["stale"] else brief["pct"], "f5": five.get("f_ratio"), "i5": five.get("i_ratio")}
                sectors.setdefault(stock.sector, []).append(item)
        return [{"sector": name, "cap": sum(i["cap"] for i in items), "items": items}
                for name, items in sorted(sectors.items(), key=lambda kv: -sum(i["cap"] for i in kv[1]))]

    def score_table(self, market: str) -> Row:
        rows = [{**self.brief(c), **s, "streak": self.summaries[c]["streak"]["fi"],
                 "ret20": self.summaries[c]["periods"].get("20", {}).get("ret")}
                for c, s in self.scores.items()
                if c in self.stocks and c in self.summaries and market in ("ALL", self.stocks[c].market)]
        return {"rows": sorted(rows, key=lambda r: -r["score"]), "validation": self.validation,
                "labels": analytics.SCORE_LABELS, "weights": analytics.SCORE_WEIGHTS}

    def _today_bar(self, code: str, rows: list[Row]) -> Row | None:
        """확정 전인 오늘 봉. 휴장일에는 시세가 마지막 봉과 같으므로 만들지 않는다."""
        quote, now = self.quotes.get(code), self.clock()
        if not quote or not rows or now.weekday() >= 5 or now.hour < 9:
            return None
        today, last = quote.get("d") or now.strftime("%Y%m%d"), rows[-1]
        if today <= last["d"] or not quote["volume"] or quote["volume"] == last["vol"]:
            return None
        return {"d": today, "o": quote["open"], "h": quote["high"], "l": quote["low"], "c": quote["price"],
                "vol": quote["volume"], "val": quote["value"], "f": None, "i": None, "p": None, "pension": None}

    async def stock_detail(self, code: str) -> Row:
        stock = self.stocks[code]
        await self.ensure_stock(stock)
        rows = self.history.get(code, [])
        return {**self.brief(code), "quote": self.quotes.get(code), "history": rows, "today": self._today_bar(code, rows), "flows": self.summaries.get(code),
                "lines": analytics.describe_stock(rows), "drivers": analytics.drivers(rows),
                "score": self.scores.get(code), "estimate": await self.estimate(stock)}

    def search(self, query: str, limit: int = 12) -> list[Row]:
        q = query.strip().lower()
        if not q:
            return []
        hits = [s for s in self.stocks.values() if q in s.name.lower() or s.code.startswith(q.upper())]
        hits = sorted(hits, key=lambda s: (s.name.lower() != q, not s.name.lower().startswith(q), -s.cap))
        return [self.brief(s.code) for s in hits[:limit]]

    def watchlist(self, user_id: int) -> list[Row]:
        saved = self.db.rows("SELECT code FROM watchlist WHERE user_id=? ORDER BY added_at", (user_id,))
        rows: list[dict[str, Any]] = []
        for code in (r["code"] for r in saved if r["code"] in self.stocks):
            summary = self.summaries.get(code, {})
            rows.append({**self.brief(code), "five": summary.get("periods", {}).get("5"),
                         "streak": summary.get("streak"), "score": self.scores.get(code, {}).get("score"),
                         "spark": [r["c"] for r in self.history.get(code, [])[-30:]]})
        return rows
