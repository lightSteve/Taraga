"""명령줄 도구: python -m terminal [run|create-admin|reset-password|check-kis]"""

import argparse
import asyncio
import errno
import getpass
import logging
import socket
import sys
from datetime import datetime

from .auth import AuthError, AuthService
from .config import Settings, load_settings
from .db import Database
from .master import Stock
from .providers import ProviderError
from .providers.kis import KisProvider
from .store import KST, last_settled_day


def say(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def ask_password() -> str:
    while True:
        first = getpass.getpass("비밀번호 (10자 이상, 입력해도 화면에 안 보입니다): ")
        if first == getpass.getpass("비밀번호 확인: "):
            return first
        say("두 비밀번호가 다릅니다. 다시 입력해주세요.")


def create_admin(auth: AuthService) -> None:
    say("관리자 계정을 만듭니다. 이 계정으로 지인을 초대할 수 있습니다.")
    while True:
        try:
            user = auth.create_admin(input("아이디: ").strip(), ask_password())
            say(f"'{user.username}' 관리자 계정을 만들었습니다.")
            return
        except AuthError as exc:
            say(f"다시 입력해주세요: {exc}")


async def check_kis(settings: Settings) -> int:
    """실제 응답을 HTS와 비교할 수 있게 핵심 값만 출력한다. 키와 토큰은 출력하지 않는다."""
    if not settings.has_kis:
        say(".env의 KIS_APP_KEY와 KIS_APP_SECRET을 먼저 채워주세요.")
        return 1
    kis = KisProvider(settings.kis_key or "", settings.kis_secret or "", settings.data_dir, settings.kis_rps)
    samsung = Stock("005930", "삼성전자", "KOSPI", "전기·전자", 0)
    end = last_settled_day(datetime.now(KST))
    try:
        quote = (await kis.quotes([samsung]))["005930"]
        say(f"삼성전자 {quote['price']:,.0f}원 ({quote['pct']:+.2f}%)")
        market = await kis.market("KOSPI")
        say(f"코스피 {market['price']:,.2f} ({market['pct']:+.2f}%), 상승 {market['up']} 하락 {market['down']}")
        flows = market["flows"] or {}
        say("코스피 순매수(억원): " + ", ".join(f"{n} {flows.get(k, 0) / 1e8:+,.0f}" for k, n in
                                          (("f", "외국인"), ("i", "기관"), ("p", "개인"))))
        last = (await kis.stock_daily(samsung, end))[-1]
        say(f"삼성전자 {last['d']} 순매수(억원): 외국인 {last['f'] / 1e8:+,.0f}, 기관 {last['i'] / 1e8:+,.0f}, 개인 {last['p'] / 1e8:+,.0f}")
        daily = await kis.market_daily("KOSPI", end)
        say(f"코스피 일별 수급 {len(daily)}일치 수신")
    except (ProviderError, KeyError, IndexError) as exc:
        say(f"확인 실패: {exc}")
        return 1
    finally:
        await kis.close()
    say("위 숫자를 증권사 HTS나 MTS 화면과 비교해주세요.")
    return 0


def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # 방금 끈 서버의 남은 연결은 사용 중으로 보지 않는다
        try:
            probe.bind((host, port))
        except OSError as exc:
            return exc.errno == errno.EADDRINUSE
    return False


def run(settings: Settings, auth: AuthService) -> None:
    import uvicorn

    from .app import create_app

    if port_in_use(settings.host, settings.port):
        sys.exit(f"""
  {settings.port}번 포트를 이미 쓰고 있습니다. 먼저 켠 Taraga가 아직 실행 중일 가능성이 큽니다.
  그 터미널 창에서 Ctrl+C를 누르거나, 아래 명령으로 끈 뒤 다시 실행해주세요.

    kill $(lsof -ti tcp:{settings.port} -sTCP:LISTEN)
""")
    if not auth.has_users():
        if not sys.stdin.isatty():
            sys.exit("먼저 터미널에서 ./start.command를 실행해 관리자 계정을 만들어주세요.")
        create_admin(auth)
    auth.db.close()
    say(f"\n  브라우저에서 http://localhost:{settings.port} 을 여세요. 끄려면 Ctrl+C를 누르세요.\n")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="warning",
                server_header=False, proxy_headers=False)


def main() -> int:
    parser = argparse.ArgumentParser(prog="terminal")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "create-admin", "reset-password", "check-kis"])
    parser.add_argument("username", nargs="?")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "peewee"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # 종목 하나가 비어도 오류를 찍는다. 전체 실패는 store가 기록한다
    settings = load_settings()
    if args.command == "check-kis":
        settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        return asyncio.run(check_kis(settings))
    auth = AuthService(Database(settings.db_path))
    if args.command == "create-admin":
        create_admin(auth)
    elif args.command == "reset-password":
        try:
            auth.reset_password(args.username or input("아이디: ").strip(), ask_password())
            say("비밀번호를 바꿨습니다. 기존 로그인은 모두 해제됐습니다.")
        except AuthError as exc:
            say(str(exc))
            return 1
    else:
        run(settings, auth)
    return 0


if __name__ == "__main__":
    sys.exit(main())
