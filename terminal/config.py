"""환경 설정. 값은 프로젝트의 .env 파일이나 환경 변수에서 읽는다."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8400
LOCAL_HOSTS = ("localhost", "127.0.0.1")


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes"}


def _secret(name: str) -> str | None:
    """비어 있거나 .env.example의 자리표시자면 None."""
    value = os.getenv(name, "").strip()
    return None if not value or value.startswith("your_") else value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    allowed_hosts: tuple[str, ...]
    trust_proxy: bool
    demo: bool
    kis_key: str | None
    kis_secret: str | None
    kis_rps: float

    @property
    def db_path(self) -> Path:
        return self.data_dir / ("demo.db" if self.demo else "taraga.db")

    @property
    def has_kis(self) -> bool:
        return bool(self.kis_key and self.kis_secret)


def load_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")
    extra = tuple(h.strip() for h in os.getenv("TARAGA_ALLOWED_HOSTS", "").split(",") if h.strip())
    if "*" in extra:
        raise ValueError("TARAGA_ALLOWED_HOSTS에는 *를 쓸 수 없습니다. 접속할 주소를 정확히 적어주세요.")
    return Settings(
        data_dir=Path(os.getenv("TARAGA_DATA_DIR", PROJECT_ROOT / "data")),
        host=os.getenv("TARAGA_HOST", "127.0.0.1"),
        port=int(os.getenv("TARAGA_PORT", DEFAULT_PORT)),
        allowed_hosts=LOCAL_HOSTS + extra,
        trust_proxy=_flag("TARAGA_TRUST_PROXY"),
        demo=_flag("TARAGA_DEMO"),
        kis_key=_secret("KIS_APP_KEY"),
        kis_secret=_secret("KIS_APP_SECRET"),
        kis_rps=float(os.getenv("KIS_RPS", "8")),
    )
