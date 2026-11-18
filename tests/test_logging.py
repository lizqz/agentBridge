from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from fastapi.testclient import TestClient

from core.logging_setup import (
    REDACTED,
    LoggingOptions,
    configure_logging,
    current_request_id,
    format_payload,
    redact_for_log,
    redact_text,
    reset_request_id,
    set_request_id,
)
from webapp.api import create_app
from webapp.request_logging import RequestLoggingMiddleware


class RedactionTests(unittest.TestCase):
    def test_sensitive_keys_are_masked(self) -> None:
        payload = {
            "password": "p@ssw0rd",
            "apiKey": "sk-abcdef123456",
            "nested": {"token": "session-token", "name": "保留"},
            "items": [{"secret": "hidden", "code": "A1"}],
        }

        redacted = redact_for_log(payload)

        self.assertEqual(redacted["password"], REDACTED)
        self.assertEqual(redacted["apiKey"], REDACTED)
        self.assertEqual(redacted["nested"]["token"], REDACTED)
        self.assertEqual(redacted["nested"]["name"], "保留")
        self.assertEqual(redacted["items"][0]["secret"], REDACTED)
        self.assertEqual(redacted["items"][0]["code"], "A1")

    def test_free_text_secrets_are_masked(self) -> None:
        text = "Authorization: Bearer abc.def.ghi api_key=sk-live123456 password='p@ss'"

        cleaned = redact_text(text)

        self.assertNotIn("abc.def.ghi", cleaned)
        self.assertNotIn("sk-live123456", cleaned)
        self.assertNotIn("p@ss", cleaned)
        self.assertIn(REDACTED, cleaned)

    def test_validation_flags_are_not_redacted(self) -> None:
        payload = {
            "validationPassed": True,
            "passed": True,
            "status": "passed",
            "result": {"passed": True, "issueCount": 0},
            "password": "p@ssw0rd",
        }

        redacted = redact_for_log(payload)

        self.assertIs(True, redacted["validationPassed"])
        self.assertIs(True, redacted["passed"])
        self.assertEqual("passed", redacted["status"])
        self.assertIs(True, redacted["result"]["passed"])
        self.assertEqual(REDACTED, redacted["password"])

    def test_identifier_containing_token_is_not_treated_as_assignment(self) -> None:
        source = 'public static final String GETTOKEN = "{\\"mode\\":\\"NONE\\"}";'

        cleaned = redact_text(source)

        self.assertIn('"{\\"mode\\":\\"NONE\\"}"', cleaned)
        self.assertNotIn(REDACTED, cleaned)

    def test_real_token_assignment_is_still_redacted(self) -> None:
        cleaned = redact_text('token = "abc123"')

        self.assertIn(REDACTED, cleaned)
        self.assertNotIn("abc123", cleaned)

    def test_payload_is_truncated(self) -> None:
        rendered = format_payload({"value": "x" * 10_000}, max_chars=200)

        self.assertLess(len(rendered), 400)
        self.assertIn("已截断", rendered)

    def test_unknown_objects_do_not_raise(self) -> None:
        rendered = format_payload({"obj": object()})

        self.assertIn("obj", rendered)


class LoggingConfigurationTests(unittest.TestCase):
    def tearDown(self) -> None:
        configure_logging(LoggingOptions(file_enabled=False), force=True)

    def test_configure_writes_rolling_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            log_dir = Path(temporary) / "logs"
            options = LoggingOptions(log_dir=log_dir, file_enabled=True)

            configure_logging(options, force=True)
            logger = logging.getLogger("tests.logging.file")
            token = set_request_id("req-file-001")
            try:
                logger.info("文件日志验证 message=%s", "ok")
            finally:
                reset_request_id(token)
            for handler in logging.getLogger().handlers:
                handler.flush()

            content = (log_dir / "agentbridge.log").read_text(encoding="utf-8")
            self.assertIn("文件日志验证", content)
            self.assertIn("req-file-001", content)
            configure_logging(LoggingOptions(file_enabled=False), force=True)

    def test_configure_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            options = LoggingOptions(log_dir=Path(temporary), file_enabled=True)
            configure_logging(options, force=True)
            first = len(logging.getLogger().handlers)

            configure_logging(options)

            self.assertEqual(first, len(logging.getLogger().handlers))
            configure_logging(LoggingOptions(file_enabled=False), force=True)

    def test_request_id_defaults_to_placeholder(self) -> None:
        self.assertEqual(current_request_id(), "-")


class RequestLoggingMiddlewareTests(unittest.TestCase):
    def _client(self) -> TestClient:
        app = FastAPI()

        @app.get("/api/health")
        def health() -> dict[str, str]:
            return {"status": "ok"}

        @app.get("/api/request-id")
        def request_id() -> dict[str, str]:
            return {"requestId": current_request_id()}

        @app.post("/api/echo")
        def echo(payload: dict[str, str]) -> dict[str, str]:
            return payload

        @app.post("/api/upload")
        async def upload(
            file: UploadFile = File(...),  # noqa: B008 - FastAPI dependency default
        ) -> dict[str, int]:
            return {"size": len(await file.read())}

        @app.get("/api/boom")
        def boom() -> dict[str, str]:
            raise RuntimeError("kaboom")

        app.add_middleware(
            RequestLoggingMiddleware,
            options=LoggingOptions(file_enabled=False),
        )
        return TestClient(app, raise_server_exceptions=False)

    def test_request_and_response_are_logged(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="INFO") as captured:
            response = client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        output = "\n".join(captured.output)
        self.assertIn("HTTP 请求开始", output)
        self.assertIn("HTTP 响应", output)
        self.assertIn("status=200", output)
        self.assertTrue(response.headers.get("x-request-id"))


    def test_request_id_is_propagated_and_echoed(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="INFO"):
            response = client.get("/api/request-id", headers={"X-Request-ID": "trace-123"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["requestId"], "trace-123")
        self.assertEqual(response.headers["x-request-id"], "trace-123")

    def test_json_request_body_is_redacted_in_logs(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="INFO") as captured:
            response = client.post("/api/echo", json={"password": "super-secret"})

        self.assertEqual(response.status_code, 200)
        output = "\n".join(captured.output)
        self.assertNotIn("super-secret", output)
        self.assertIn(REDACTED, output)

    def test_json_body_is_replayed_to_downstream_handler(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="INFO"):
            response = client.post("/api/echo", json={"transactionCode": "T001"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"transactionCode": "T001"})

    def test_multipart_upload_is_not_buffered_or_leaked(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="INFO") as captured:
            response = client.post(
                "/api/upload",
                files={"file": ("demo.txt", b"hello-upload", "text/plain")},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["size"], len(b"hello-upload"))
        output = "\n".join(captured.output)
        self.assertIn("multipart/form-data", output)
        self.assertNotIn("hello-upload", output)

    def test_unhandled_exception_is_logged_with_traceback(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="ERROR") as captured:
            response = client.get("/api/boom")

        self.assertEqual(response.status_code, 500)
        self.assertIn("HTTP 请求处理异常", "\n".join(captured.output))
        self.assertTrue(any(record.exc_info for record in captured.records))

    def test_non_api_static_paths_are_logged_at_debug(self) -> None:
        client = self._client()
        with self.assertLogs("agentbridge.http", level="DEBUG") as captured:
            response = client.get("/")

        self.assertEqual(response.status_code, 404)
        output = "\n".join(captured.output)
        self.assertIn("HTTP 响应", output)
        self.assertTrue(all(record.levelno <= logging.DEBUG for record in captured.records))


class FastApiLoggingIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temporary.name)
        self.client = TestClient(
            create_app(
                task_database=self.temp_path / "agentbridge.sqlite3",
                distiller_cache_root=self.temp_path / "cache",
                load_auth_from_environment=False,
                validate_llm_configuration=False,
            )
        )

    def tearDown(self) -> None:
        self.client.close()
        self.temporary.cleanup()

    def test_health_endpoint_emits_request_log(self) -> None:
        with self.assertLogs("agentbridge.http", level="INFO") as captured:
            response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertIn("HTTP 响应", "\n".join(captured.output))
        self.assertIn("/api/health", "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()