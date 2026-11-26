"""Password hashing (Argon2id), password policy, TOTP (RFC 6238) and rate limiting."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
import threading
import time
from collections import defaultdict, deque
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=2)

# A dummy hash so that unknown usernames cost the same time as known ones.
_DUMMY_HASH = _ph.hash(os.urandom(16).hex())


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _ph.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


_COMMON = {
    "password", "password123", "123456789", "qwerty123", "admin123", "letmein", "welcome1",
    "p@ssw0rd", "iloveyou", "12345678910", "administrator", "changeme",
}


def password_policy_errors(password: str, username: str = "") -> list[str]:
    errs: list[str] = []
    if len(password) < 12:
        errs.append("كلمة المرور يجب ألا تقل عن 12 حرفًا")
    classes = sum([
        any(c.islower() for c in password), any(c.isupper() for c in password),
        any(c.isdigit() for c in password), any(not c.isalnum() for c in password),
    ])
    if classes < 3:
        errs.append("استخدم 3 أنواع على الأقل من: حروف صغيرة، كبيرة، أرقام، رموز")
    if username and username.lower() in password.lower():
        errs.append("كلمة المرور لا يجب أن تحتوي على اسم المستخدم")
    if password.lower() in _COMMON:
        errs.append("كلمة المرور شائعة جدًا")
    if len(password) > 256:
        errs.append("كلمة المرور طويلة جدًا")
    return errs


# ------------------------------------------------------------------- TOTP ----
def new_totp_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def _hotp(secret_b32: str, counter: int, digits: int = 6) -> str:
    pad = "=" * (-len(secret_b32) % 8)
    key = base64.b32decode(secret_b32 + pad, casefold=True)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def totp_code(secret_b32: str, at: float | None = None, step: int = 30) -> str:
    return _hotp(secret_b32, int((at or time.time()) // step))


_used_steps: dict[str, int] = {}
_used_lock = threading.Lock()


def verify_totp(secret_b32: str, code: str, replay_key: str | None = None, window: int = 1, step: int = 30) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return False
    now_step = int(time.time() // step)
    for drift in range(-window, window + 1):
        s = now_step + drift
        if hmac.compare_digest(_hotp(secret_b32, s), code):
            if replay_key:
                with _used_lock:
                    if _used_steps.get(replay_key, -1) >= s:
                        return False  # replayed code
                    _used_steps[replay_key] = s
            return True
    return False


def otpauth_uri(secret_b32: str, account: str, issuer: str) -> str:
    label = quote(f"{issuer}:{account}")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


# ------------------------------------------------------------ rate limiting --
class RateLimiter:
    """In-process sliding window limiter (use a shared store such as Redis when running several workers)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_s: int) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


rate_limiter = RateLimiter()
