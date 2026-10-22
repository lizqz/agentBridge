from __future__ import annotations

import unittest
from unittest.mock import patch

from webapp.auth import (
    LOGIN_ATTEMPT_LIMIT,
    AuthConfigurationError,
    AuthSettings,
    LoginRateLimitError,
    PasswordAuth,
    hash_password,
    verify_password,
)


class PasswordAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.password = "test-access-password"
        self.epoch = 1_700_000_000.0
        self.monotonic = 500.0
        self.auth = PasswordAuth(
            AuthSettings(
                password_hash=hash_password(
                    self.password,
                    salt=b"fixed-test-salt!",
                    iterations=100_000,
                ),
                session_secret=b"test-session-secret-with-at-least-32-bytes",
                session_duration_seconds=60,
            ),
            clock=lambda: self.epoch,
            monotonic_clock=lambda: self.monotonic,
        )

    def test_hash_verification_rejects_wrong_or_malformed_values(self) -> None:
        password_hash = self.auth.settings.password_hash

        self.assertTrue(verify_password(self.password, password_hash))
        self.assertFalse(verify_password("wrong", password_hash))
        self.assertFalse(verify_password(self.password, "malformed"))
        self.assertFalse(
            verify_password(self.password, "pbkdf2_sha256$99999$bad$bad")
        )

    def test_signed_session_rejects_tampering_and_expiration(self) -> None:
        token = self.auth.login(self.password, "client-a")

        self.assertIsNotNone(token)
        self.assertTrue(self.auth.is_authenticated(token))
        self.assertFalse(self.auth.is_authenticated(f"{token}tampered"))
        self.epoch += 61
        self.assertFalse(self.auth.is_authenticated(token))

    def test_invalid_password_attempts_are_rate_limited(self) -> None:
        for _ in range(LOGIN_ATTEMPT_LIMIT):
            self.assertIsNone(self.auth.login("wrong", "client-a"))

        with self.assertRaisesRegex(LoginRateLimitError, "尝试次数过多"):
            self.auth.login(self.password, "client-a")
        self.assertIsNotNone(self.auth.login(self.password, "client-b"))

    def test_partial_or_invalid_environment_configuration_is_rejected(self) -> None:
        with patch.dict(
            "os.environ",
            {"AGENTBRIDGE_PASSWORD_HASH": "malformed"},
            clear=True,
        ):
            with self.assertRaises(AuthConfigurationError):
                AuthSettings.from_environment()

        with patch.dict(
            "os.environ",
            {
                "AGENTBRIDGE_PASSWORD_HASH": "malformed",
                "AGENTBRIDGE_SESSION_SECRET": "x" * 32,
            },
            clear=True,
        ):
            with self.assertRaisesRegex(AuthConfigurationError, "格式无效"):
                AuthSettings.from_environment()


if __name__ == "__main__":
    unittest.main()
