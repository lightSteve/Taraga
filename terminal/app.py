"""웹 서버. 로그인한 사용자에게만 데이터를 준다."""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .auth import SESSION_MAX, AuthError, AuthService, User
from .config import Settings, load_settings
from .db import Database
from .providers import ProviderError
from .store import MAX_COMPARE, Store

logger = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
COOKIE = "taraga_session"
MAX_BODY = 4096
MAX_WATCHLIST = 100
FETCHES_PER_MINUTE = 20
AI_PER_DAY = 30  # 한 사람이 하루에 새로 맡길 수 있는 AI 분석 수. 저장된 결과를 다시 보는 것은 세지 않는다
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
Market = Literal["ALL", "KOSPI", "KOSDAQ"]


class Credentials(BaseModel):
    username: str = Field(max_length=40)
    password: str = Field(max_length=200)


class InviteAccept(Credentials):
    token: str = Field(max_length=100)


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class DisabledChange(BaseModel):
    disabled: bool


def is_https(request: Request, settings: Settings) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "") if settings.trust_proxy else ""
    return request.url.scheme == "https" or forwarded == "https"


def client_ip(request: Request, settings: Settings) -> str:
    """프록시를 믿도록 설정한 경우에만, 가장 가까운 프록시가 붙인 마지막 주소를 쓴다."""
    if settings.trust_proxy and (chain := request.headers.get("x-forwarded-for")):
        return chain.split(",")[-1].strip()[:64]
    return request.client.host if request.client else "unknown"


def same_origin(request: Request) -> bool:
    """다른 사이트가 사용자의 쿠키로 요청을 보내는 것(CSRF)을 막는다."""
    origin = request.headers.get("origin")
    if request.headers.get("x-taraga") != "1" or not origin:
        return False
    return urlsplit(origin).netloc == request.headers.get("host")


def create_app(settings: Settings | None = None, store: Store | None = None, background: bool = True) -> FastAPI:
    settings = settings or load_settings()
    db = store.db if store else Database(settings.db_path)
    store = store or Store(settings, db)
    auth = AuthService(db)
    fetches: dict[int, list[float]] = {}
    ai_calls: dict[int, list[float]] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if background:
            await store.start()
        yield
        await store.stop()
        db.close()

    app = FastAPI(title="Taraga", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.method not in SAFE_METHODS:
            length = request.headers.get("content-length", "0")
            if "transfer-encoding" in request.headers or not length.isdigit() or int(length) > MAX_BODY:
                return secure(JSONResponse({"error": "요청이 너무 큽니다."}, 413), request)
            if not same_origin(request):
                return secure(JSONResponse({"error": "허용되지 않은 요청입니다."}, 403), request)
        return secure(await call_next(request), request)

    def secure(response: Response, request: Request) -> Response:
        response.headers.update(HEADERS)
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        if is_https(request, settings):
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))

    @app.exception_handler(AuthError)
    async def auth_error(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, exc.status)

    @app.exception_handler(ProviderError)
    async def provider_error(_: Request, exc: ProviderError) -> JSONResponse:
        logger.warning("요청 처리 중 시세 조회 실패: %s", exc)
        return JSONResponse({"error": "시세를 받아오지 못했습니다. 잠시 뒤 다시 시도해주세요."}, 503)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"error": exc.detail}, exc.status_code)

    def current_user(request: Request) -> User:
        user = auth.resolve(request.cookies.get(COOKIE))
        if user is None:
            raise HTTPException(401, "로그인이 필요합니다.")
        return user

    def admin_user(user: Annotated[User, Depends(current_user)]) -> User:
        if not user.is_admin:
            raise HTTPException(403, "관리자만 쓸 수 있습니다.")
        return user

    Member = Annotated[User, Depends(current_user)]
    Admin = Annotated[User, Depends(admin_user)]

    def known(code: str) -> str:
        if code not in store.stocks:
            raise HTTPException(404, "없는 종목입니다.")
        return code

    def limit_fetches(user: User) -> None:
        """처음 보는 종목은 외부 API를 부르므로, 한 사람이 공용 호출 한도를 다 쓰지 못하게 한다."""
        now = time.monotonic()
        recent = [t for t in fetches.get(user.id, []) if now - t < 60]
        if len(recent) >= FETCHES_PER_MINUTE:
            raise HTTPException(429, "새 종목을 너무 빠르게 열고 있습니다. 1분 뒤에 다시 시도해주세요.")
        fetches[user.id] = [*recent, now]

    def set_session(request: Request, response: Response, token: str) -> None:
        response.set_cookie(COOKIE, token, max_age=SESSION_MAX, httponly=True, samesite="strict",
                            secure=is_https(request, settings), path="/")

    # ── 로그인 ──
    @app.get("/api/session")
    def session(request: Request) -> dict[str, Any]:
        user = auth.resolve(request.cookies.get(COOKIE))
        return {"user": {"name": user.username, "admin": user.is_admin} if user else None, "setup": not auth.has_users()}

    @app.post("/api/login")
    def login(body: Credentials, request: Request, response: Response) -> dict[str, Any]:
        user, token = auth.login(body.username.strip(), body.password, client_ip(request, settings))
        set_session(request, response, token)
        return {"user": {"name": user.username, "admin": user.is_admin}}

    @app.post("/api/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        auth.logout(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/invite/accept")
    def accept(body: InviteAccept, request: Request, response: Response) -> dict[str, Any]:
        user = auth.accept_invite(body.token, body.username.strip(), body.password, client_ip(request, settings))
        set_session(request, response, auth.start_session(user))
        return {"user": {"name": user.username, "admin": False}}

    @app.post("/api/password")
    def password(body: PasswordChange, user: Member, request: Request, response: Response) -> dict[str, bool]:
        auth.change_password(user, body.current, body.new)
        set_session(request, response, auth.start_session(user))
        return {"ok": True}

    # ── 시장 데이터 ──
    @app.get("/api/meta")
    def meta(_: Member) -> dict[str, Any]:
        return store.meta()

    @app.get("/api/overview")
    def overview(_: Member, min_value: Annotated[float, Query(ge=0, le=1e13)] = 1e9,
                 limit: Annotated[int, Query(ge=1, le=100)] = 15) -> dict[str, Any]:
        return store.overview(min_value, limit)

    @app.get("/api/flows")
    def flows(_: Member, investor: Literal["f", "i", "p", "fi", "both"] = "fi", days: Literal["1", "5", "20", "60"] = "5",
              side: Literal["buy", "sell"] = "buy", market: Market = "ALL",
              limit: Annotated[int, Query(ge=1, le=250)] = 50) -> dict[str, Any]:
        return store.flow_table(investor, int(days), side, market, limit)

    @app.get("/api/heatmap")
    def heatmap(_: Member) -> dict[str, Any]:
        return {"sectors": store.heatmap()}

    @app.get("/api/scores")
    def scores(_: Member, market: Market = "ALL") -> dict[str, Any]:
        return store.score_table(market)

    @app.get("/api/backtest")
    def backtest(_: Member) -> dict[str, Any]:
        return store.backtest_view()

    @app.get("/api/leaders")
    async def leaders(_: Member) -> dict[str, Any]:
        return await store.leaders_view()

    @app.get("/api/value")
    def value(_: Member, market: Market = "ALL") -> dict[str, Any]:
        return store.value_table(market)

    @app.get("/api/compare")
    async def compare(user: Member, codes: Annotated[str, Query(max_length=60)]) -> dict[str, Any]:
        wanted = [c for c in dict.fromkeys(codes.split(",")) if c in store.stocks]  # 상장폐지된 코드가 저장돼 있어도 나머지는 보여준다
        if len(wanted) > MAX_COMPARE:
            raise HTTPException(400, f"한 번에 {MAX_COMPARE}개까지 비교할 수 있습니다.")
        for code in wanted:
            if not store.is_cached(code) or not store.has_value(code):
                limit_fetches(user)
        return await store.compare(wanted)

    @app.get("/api/global")
    def world(_: Member) -> dict[str, Any]:
        return {"groups": store.global_groups}

    @app.get("/api/search")
    def search(_: Member, q: Annotated[str, Query(max_length=40)]) -> dict[str, Any]:
        return {"rows": store.search(q)}

    @app.get("/api/stock/{code}")
    async def stock(code: str, user: Member) -> dict[str, Any]:
        if not store.is_cached(known(code)):
            limit_fetches(user)
        detail = await store.stock_detail(code)
        saved = db.one("SELECT 1 AS x FROM watchlist WHERE user_id=? AND code=?", (user.id, code))
        return {**detail, "watched": saved is not None}

    @app.get("/api/stock/{code}/value")
    async def stock_value(code: str, user: Member) -> dict[str, Any]:
        if not store.has_value(known(code)):
            limit_fetches(user)
        return await store.stock_value(code)

    @app.get("/api/stock/{code}/statements")
    async def stock_statements(code: str, user: Member) -> dict[str, Any]:
        if not store.diagnosis.is_cached(known(code)):
            limit_fetches(user)
        return await store.diagnosis.view(code)

    @app.post("/api/stock/{code}/ai")
    async def stock_ai(code: str, user: Member) -> dict[str, Any]:
        if not store.diagnosis.has_ai(known(code)):
            now = time.time()
            recent = [t for t in ai_calls.get(user.id, []) if now - t < 86400]
            if len(recent) >= AI_PER_DAY:
                raise HTTPException(429, f"AI 분석은 하루 {AI_PER_DAY}번까지입니다. 내일 다시 시도해주세요.")
            ai_calls[user.id] = [*recent, now]
        try:
            return {"ai": await store.diagnosis.analyze(code)}
        except ProviderError as exc:  # 직접 만든 안내 문구라 그대로 보여준다
            raise HTTPException(503, str(exc)) from exc

    @app.get("/api/stock/{code}/dca")
    async def stock_dca(code: str, user: Member, years: Annotated[int, Query(ge=1, le=10)] = 3) -> dict[str, Any]:
        if not store.has_monthly(known(code)):
            limit_fetches(user)
        return await store.dca_view(code, years)

    # ── 관심종목: 항상 로그인한 본인 것만 다룬다 ──
    @app.get("/api/watchlist")
    def watchlist(user: Member) -> dict[str, Any]:
        return {"rows": store.watchlist(user.id)}

    @app.put("/api/watchlist/{code}")
    def watch(code: str, user: Member) -> dict[str, bool]:
        known(code)
        with db.tx() as conn:
            count = conn.execute("SELECT COUNT(*) FROM watchlist WHERE user_id=?", (user.id,)).fetchone()[0]
            if count >= MAX_WATCHLIST:
                raise HTTPException(400, f"관심종목은 {MAX_WATCHLIST}개까지 담을 수 있습니다.")
            conn.execute("INSERT OR IGNORE INTO watchlist VALUES (?,?,strftime('%s','now'))", (user.id, code))
        return {"ok": True}

    @app.delete("/api/watchlist/{code}")
    def unwatch(code: str, user: Member) -> dict[str, bool]:
        db.run("DELETE FROM watchlist WHERE user_id=? AND code=?", (user.id, code))
        return {"ok": True}

    # ── 관리자 ──
    @app.get("/api/admin/users")
    def users(_: Admin) -> dict[str, Any]:
        return {"rows": auth.list_users()}

    @app.post("/api/admin/invites")
    def invite(user: Admin) -> dict[str, str]:
        return {"token": auth.create_invite(user)}

    @app.post("/api/admin/users/{user_id}/disabled")
    def disable(user_id: int, body: DisabledChange, user: Admin) -> dict[str, bool]:
        auth.set_disabled(user, user_id, body.disabled)
        return {"ok": True}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
