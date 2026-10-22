"""Password authentication for the AgentBridge web interface."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Deque


PASSWORD_HASH_ENV = "AGENTBRIDGE_PASSWORD_HASH"
SESSION_SECRET_ENV = "AGENTBRIDGE_SESSION_SECRET"
SECURE_COOKIE_ENV = "AGENTBRIDGE_COOKIE_SECURE"
SESSION_COOKIE = "agentbridge_session"
PASSWORD_SCHEME = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 600_000
SESSION_DURATION_SECONDS = 8 * 60 * 60
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_ATTEMPT_WINDOW_SECONDS = 15 * 60


class AuthConfigurationError(RuntimeError):
    """Raised when only part of the required authentication config is present."""


class LoginRateLimitError(RuntimeError):
    """Raised when one client submits too many invalid passwords."""


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(
    password: str,
    *,
    salt: bytes | None = None,
    iterations: int = PASSWORD_ITERATIONS,
) -> str:
    """Create a portable PBKDF2-SHA256 password hash."""
    if not password:
        raise ValueError("访问密码不能为空")
    resolved_salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        resolved_salt,
        iterations,
    )
    return f"{PASSWORD_SCHEME}${iterations}${_encode(resolved_salt)}${_encode(digest)}"


def _password_hash_parts(encoded_hash: str) -> tuple[int, bytes, bytes] | None:
    try:
        scheme, iterations_text, salt_text, digest_text = encoded_hash.split("$", 3)
        if scheme != PASSWORD_SCHEME:
            return None
        iterations = int(iterations_text)
        if iterations < 100_000:
            return None
        salt = _decode(salt_text)
        expected = _decode(digest_text)
        if len(salt) < 16 or len(expected) != hashlib.sha256().digest_size:
            return None
    except (TypeError, ValueError):
        return None
    return iterations, salt, expected


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a password without exposing timing differences in the digest."""
    parts = _password_hash_parts(encoded_hash)
    if parts is None:
        return False
    iterations, salt, expected = parts
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(actual, expected)


def _parse_boolean(value: str, *, default: bool) -> bool:
    if not value:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise AuthConfigurationError(f"{SECURE_COOKIE_ENV} 必须是 true 或 false")


@dataclass(frozen=True)
class AuthSettings:
    password_hash: str
    session_secret: bytes
    secure_cookie: bool = False
    session_duration_seconds: int = SESSION_DURATION_SECONDS

    @classmethod
    def from_environment(cls) -> AuthSettings | None:
        password_hash = os.getenv(PASSWORD_HASH_ENV, "").strip()
        session_secret = os.getenv(SESSION_SECRET_ENV, "").strip()
        if not password_hash and not session_secret:
            return None
        if not password_hash or not session_secret:
            raise AuthConfigurationError(
                f"必须同时配置 {PASSWORD_HASH_ENV} 和 {SESSION_SECRET_ENV}"
            )
        if len(session_secret) < 32:
            raise AuthConfigurationError(f"{SESSION_SECRET_ENV} 至少需要 32 个字符")
        if _password_hash_parts(password_hash) is None:
            raise AuthConfigurationError(f"{PASSWORD_HASH_ENV} 格式无效")
        return cls(
            password_hash=password_hash,
            session_secret=session_secret.encode("utf-8"),
            secure_cookie=_parse_boolean(
                os.getenv(SECURE_COOKIE_ENV, ""),
                default=False,
            ),
        )


class PasswordAuth:
    """Issue signed session cookies and limit repeated password failures."""

    def __init__(
        self,
        settings: AuthSettings,
        *,
        clock: Callable[[], float] = time.time,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ):
        self.settings = settings
        self._clock = clock
        self._monotonic_clock = monotonic_clock
        self._attempts: dict[str, Deque[float]] = defaultdict(deque)
        self._attempt_lock = threading.Lock()

    @classmethod
    def from_environment(cls) -> PasswordAuth | None:
        settings = AuthSettings.from_environment()
        return cls(settings) if settings else None

    def login(self, password: str, client_id: str) -> str | None:
        now = self._monotonic_clock()
        with self._attempt_lock:
            attempts = self._attempts[client_id]
            cutoff = now - LOGIN_ATTEMPT_WINDOW_SECONDS
            while attempts and attempts[0] < cutoff:
                attempts.popleft()
            if len(attempts) >= LOGIN_ATTEMPT_LIMIT:
                raise LoginRateLimitError("尝试次数过多，请稍后再试")

        if not verify_password(password, self.settings.password_hash):
            with self._attempt_lock:
                self._attempts[client_id].append(now)
            return None

        with self._attempt_lock:
            self._attempts.pop(client_id, None)
        return self._issue_session()

    def is_authenticated(self, token: str | None) -> bool:
        if not token:
            return False
        try:
            payload_text, signature_text = token.split(".", 1)
            expected = hmac.new(
                self.settings.session_secret,
                payload_text.encode("ascii"),
                hashlib.sha256,
            ).digest()
            if not hmac.compare_digest(expected, _decode(signature_text)):
                return False
            payload = json.loads(_decode(payload_text))
            return (
                payload.get("v") == 1
                and isinstance(payload.get("exp"), int)
                and payload["exp"] > int(self._clock())
            )
        except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError):
            return False

    def _issue_session(self) -> str:
        now = int(self._clock())
        payload = {
            "v": 1,
            "iat": now,
            "exp": now + self.settings.session_duration_seconds,
            "nonce": secrets.token_urlsafe(12),
        }
        payload_text = _encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        )
        signature = hmac.new(
            self.settings.session_secret,
            payload_text.encode("ascii"),
            hashlib.sha256,
        ).digest()
        return f"{payload_text}.{_encode(signature)}"
