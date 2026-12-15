"""초대제 로그인. 공개 가입은 없고, 관리자가 만든 1회용 링크로만 계정을 만든다."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

from .db import Database

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
SCRYPT_MAXMEM = 64 * 1024 * 1024
MIN_PASSWORD, MAX_PASSWORD = 10, 128
USERNAME_RE = re.compile(r"[A-Za-z0-9가-힣_.-]{2,20}")
SESSION_IDLE = 7 * 86400
SESSION_MAX = 30 * 86400
TOUCH_INTERVAL = 300
INVITE_TTL = 72 * 3600
FAIL_WINDOW = 15 * 60
FAIL_LIMIT_PAIR = 5
FAIL_LIMIT_IP = 30
MAX_PARALLEL_HASHES = 2
BAD_INVITE = "초대 링크가 만료됐거나 이미 사용됐습니다. 관리자에게 새 링크를 받아주세요."


class AuthError(Exception):
    """사용자에게 그대로 보여줄 수 있는 인증 오류."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


_hash_slots = threading.Semaphore(MAX_PARALLEL_HASHES)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    actual = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, bytes.fromhex(digest))


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _hash_slots:  # 한 번에 32MB를 쓰므로 동시 실행 수를 묶는다
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# 없는 아이디도 같은 시간이 걸리게 해서 아이디 존재 여부를 숨긴다.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_credentials_format(username: str, password: str) -> None:
    if not USERNAME_RE.fullmatch(username):
        raise AuthError("아이디는 2~20자의 한글, 영문, 숫자, _ . - 만 쓸 수 있습니다.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AuthError(f"비밀번호는 {MIN_PASSWORD}자 이상 {MAX_PASSWORD}자 이하로 정해주세요.")
    if username.lower() in password.lower() or len(set(password)) < 5:
        raise AuthError("비밀번호가 너무 단순합니다. 아이디를 포함하지 않는 다른 비밀번호를 써주세요.")


class AuthService:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ── 계정 ──
    def has_users(self) -> bool:
        return self.db.one("SELECT 1 AS x FROM users LIMIT 1") is not None

    def create_admin(self, username: str, password: str) -> User:
        """터미널에서만 호출한다. 웹으로는 관리자를 만들 수 없다."""
        check_credentials_format(username, password)
        hashed = hash_password(password)
        try:
            with self.db.tx() as conn:
                return self._insert_user(conn, username, hashed, "admin")
        except sqlite3.IntegrityError as exc:
            raise AuthError("이미 있는 아이디입니다.", 409) from exc

    def _insert_user(self, conn: sqlite3.Connection, username: str, password_hash: str, role: str) -> User:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
            (username, password_hash, role, time.time()),
        )
        return User(int(cur.lastrowid or 0), username, role)

    def list_users(self) -> list[dict]:
        return self.db.rows(
            "SELECT u.id, u.username, u.role, u.disabled, u.created_at, MAX(s.last_seen) AS last_seen "
            "FROM users u LEFT JOIN sessions s ON s.user_id = u.id GROUP BY u.id ORDER BY u.id"
        )

    def set_disabled(self, actor: User, user_id: int, disabled: bool) -> None:
        if actor.id == user_id:
            raise AuthError("본인 계정은 차단할 수 없습니다.")
        with self.db.tx() as conn:
            changed = conn.execute("UPDATE users SET disabled=? WHERE id=?", (int(disabled), user_id)).rowcount
            if not changed:
                raise AuthError("없는 사용자입니다.", 404)
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def change_password(self, user: User, current: str, new: str) -> None:
        key = f"pw|{user.id}"
        self._reserve((key, FAIL_LIMIT_PAIR))
        row = self.db.one("SELECT password_hash FROM users WHERE id=?", (user.id,))
        if row is None or not verify_password(current, row["password_hash"]):
            raise AuthError("현재 비밀번호가 맞지 않습니다.", 403)
        self._clear(key)
        self.reset_password(user.username, new)

    def reset_password(self, username: str, new: str) -> None:
        check_credentials_format(username, new)
        hashed = hash_password(new)
        with self.db.tx() as conn:
            row = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
            if row is None:
                raise AuthError("없는 사용자입니다.", 404)
            conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed, row["id"]))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))

    # ── 초대 ──
    def create_invite(self, actor: User) -> str:
        token = secrets.token_urlsafe(32)
        with self.db.tx() as conn:
            conn.execute("DELETE FROM invites WHERE expires_at < ?", (time.time(),))
            conn.execute(
                "INSERT INTO invites (token_hash, created_by, expires_at) VALUES (?,?,?)",
                (_digest(token), actor.id, time.time() + INVITE_TTL),
            )
        return token

    def accept_invite(self, token: str, username: str, password: str, ip: str) -> User:
        key = f"invite|{ip}"
        check_credentials_format(username, password)
        if not self.db.one("SELECT 1 AS x FROM invites WHERE token_hash=? AND used_at IS NULL", (_digest(token),)):
            self._reserve((key, FAIL_LIMIT_IP))
            raise AuthError(BAD_INVITE, 403)
        hashed, now = hash_password(password), time.time()
        try:
            with self.db.tx() as conn:
                used = conn.execute(
                    "UPDATE invites SET used_at=? WHERE token_hash=? AND used_at IS NULL AND expires_at>?",
                    (now, _digest(token), now),
                ).rowcount
                user = self._insert_user(conn, username, hashed, "member") if used else None
        except sqlite3.IntegrityError as exc:
            raise AuthError("이미 있는 아이디입니다. 다른 아이디를 써주세요.", 409) from exc
        if user is None:
            raise AuthError(BAD_INVITE, 403)
        return user

    # ── 로그인과 세션 ──
    def login(self, username: str, password: str, ip: str) -> tuple[User, str]:
        pair, by_ip = f"login|{username.lower()[:40]}|{ip}", f"login|{ip}"
        # 확인 전에 먼저 한 번으로 세어, 동시에 여러 번 시도해도 제한을 넘지 못하게 한다.
        self._reserve((pair, FAIL_LIMIT_PAIR), (by_ip, FAIL_LIMIT_IP))
        row = self.db.one("SELECT * FROM users WHERE username=?", (username,))
        ok = verify_password(password[:MAX_PASSWORD], row["password_hash"] if row else _DUMMY_HASH)
        if row is None or not ok or row["disabled"]:
            raise AuthError("아이디 또는 비밀번호가 맞지 않습니다.", 401)
        self._clear(pair)
        self.db.run("DELETE FROM login_failures WHERE rowid = (SELECT MAX(rowid) FROM login_failures WHERE key=?)", (by_ip,))
        user = User(row["id"], row["username"], row["role"])
        return user, self.start_session(user)

    def start_session(self, user: User) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with self.db.tx() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE last_seen < ? OR created_at < ?", (now - SESSION_IDLE, now - SESSION_MAX)
            )
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (_digest(token), user.id, now, now))
        return token

    def resolve(self, token: str | None) -> User | None:
        if not token:
            return None
        now = time.time()
        row = self.db.one(
            "SELECT u.id, u.username, u.role, s.last_seen FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash=? AND u.disabled=0 AND s.last_seen>? AND s.created_at>?",
            (_digest(token), now - SESSION_IDLE, now - SESSION_MAX),
        )
        if row is None:
            return None
        if now - row["last_seen"] > TOUCH_INTERVAL:
            self.db.run("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, _digest(token)))
        return User(row["id"], row["username"], row["role"])

    def logout(self, token: str | None) -> None:
        if token:
            self.db.run("DELETE FROM sessions WHERE token_hash=?", (_digest(token),))

    # ── 시도 제한 ──
    def _reserve(self, *limits: tuple[str, int]) -> None:
        now = time.time()
        with self.db.tx() as conn:
            conn.execute("DELETE FROM login_failures WHERE at < ?", (now - FAIL_WINDOW,))
            for key, limit in limits:
                used = conn.execute("SELECT COUNT(*) FROM login_failures WHERE key=?", (key,)).fetchone()[0]
                if used >= limit:
                    raise AuthError("시도가 너무 많습니다. 15분 뒤에 다시 시도해주세요.", 429)
            conn.executemany("INSERT INTO login_failures VALUES (?,?)", [(key, now) for key, _ in limits])

    def _clear(self, key: str) -> None:
        self.db.run("DELETE FROM login_failures WHERE key=?", (key,))
