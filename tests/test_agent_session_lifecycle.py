from __future__ import annotations

import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import webapp.api as api
from webapp.api import WorkflowConfirmation


class _FakeWorkflow:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir


def _record(sha: str, task_mode: str, run_dir: Path) -> api.AgentRecord:
    return api.AgentRecord(
        workflow=_FakeWorkflow(run_dir),
        partial_ir={},
        pending=[],
        document_path=run_dir / "doc.docx",
        task_mode=task_mode,
        document_sha256=sha,
    )


class ReleaseSessionsForDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        with api._LOCK:
            api._AGENT_SESSIONS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        with api._LOCK:
            api._AGENT_SESSIONS.clear()
        self.temp.cleanup()

    def test_sha256_file_matches_hashlib(self) -> None:
        path = self.root / "a.bin"
        path.write_bytes(b"agentbridge")

        self.assertEqual(
            hashlib.sha256(b"agentbridge").hexdigest(),
            api._sha256_file(path),
        )

    def test_only_matching_document_and_mode_are_released(self) -> None:
        with api._LOCK:
            api._AGENT_SESSIONS["same-doc"] = _record("abc", "mode-a", self.root)
            api._AGENT_SESSIONS["other-mode"] = _record("abc", "mode-b", self.root)
            api._AGENT_SESSIONS["other-doc"] = _record("def", "mode-a", self.root)

        released = api._release_sessions_for_document("abc", "mode-a")

        self.assertEqual(["same-doc"], released)
        self.assertNotIn("same-doc", api._AGENT_SESSIONS)
        self.assertIn("other-mode", api._AGENT_SESSIONS)
        self.assertIn("other-doc", api._AGENT_SESSIONS)

    def test_expired_session_is_purged(self) -> None:
        with api._LOCK:
            stale = _record("abc", "mode-a", self.root)
            stale.created_at = time.monotonic() - 7201
            stale.last_used_at = time.monotonic() - 7201
            api._AGENT_SESSIONS["stale"] = stale
            api._AGENT_SESSIONS["fresh"] = _record("def", "mode-a", self.root)

        purged = api._purge_expired_sessions(ttl_seconds=7200)

        self.assertEqual(["stale"], purged)
        self.assertNotIn("stale", api._AGENT_SESSIONS)
        self.assertIn("fresh", api._AGENT_SESSIONS)

    def test_inactive_session_expires_even_if_recently_created(self) -> None:
        with api._LOCK:
            record = _record("abc", "mode-a", self.root)
            record.created_at = time.monotonic()
            record.last_used_at = time.monotonic() - 7201
            api._AGENT_SESSIONS["idle"] = record

        purged = api._purge_expired_sessions(ttl_seconds=7200)

        self.assertEqual(["idle"], purged)

    def test_touch_renews_ttl(self) -> None:
        with api._LOCK:
            record = _record("abc", "mode-a", self.root)
            record.created_at = time.monotonic() - 7201
            record.last_used_at = time.monotonic() - 7201
            api._AGENT_SESSIONS["sid"] = record

        api._touch_session_by_path("/api/agent/sid/continue")
        purged = api._purge_expired_sessions(ttl_seconds=7200)

        self.assertEqual([], purged)
        self.assertIn("sid", api._AGENT_SESSIONS)

    def test_session_id_is_extracted_from_agent_path(self) -> None:
        self.assertEqual(
            "sid", api._session_id_from_agent_path("/api/agent/sid/continue")
        )
        self.assertIsNone(api._session_id_from_agent_path("/api/agent/start"))
        self.assertIsNone(api._session_id_from_agent_path("/api/health"))

    def test_reclaim_memory_is_safe(self) -> None:
        api._reclaim_memory()


class ContinueFailureReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        with api._LOCK:
            api._AGENT_SESSIONS.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        with api._LOCK:
            api._AGENT_SESSIONS.clear()
        self.temp.cleanup()

    def test_failed_continue_releases_session(self) -> None:
        app = api.create_app()
        endpoint = next(
            route.endpoint
            for route in app.routes
            if getattr(route, "path", "") == "/api/agent/{session_id}/continue"
        )
        with api._LOCK:
            api._AGENT_SESSIONS["sid"] = _record(
                "abc", api.DEFAULT_TASK_MODE, self.root
            )

        with (
            patch("webapp.api._missing_entry_transactions", return_value=False),
            patch("webapp.api.reconcile_pending_confirmations", return_value=[]),
            patch("webapp.api.actionable_pending", return_value=False),
            patch(
                "webapp.api.prepare_ir_for_automatic_confirmation",
                return_value=({}, {}),
            ),
            patch(
                "webapp.api.stream_agent_workflow_session",
                side_effect=RuntimeError("工作流异常"),
            ),
            self.assertRaises(HTTPException) as caught,
        ):
            endpoint("sid", WorkflowConfirmation(partialIr={}))

        self.assertEqual(400, caught.exception.status_code)
        self.assertNotIn("sid", api._AGENT_SESSIONS)

    def test_successful_continue_also_releases_session(self) -> None:
        app = api.create_app()
        endpoint = next(
            route.endpoint
            for route in app.routes
            if getattr(route, "path", "") == "/api/agent/{session_id}/continue"
        )
        with api._LOCK:
            api._AGENT_SESSIONS["sid"] = _record(
                "abc", api.DEFAULT_TASK_MODE, self.root
            )
        project = self.root / "project"
        project.mkdir()
        final = {
            "validationPassed": True,
            "validationStatus": "passed",
            "status": "validated",
            "generationAttempts": 1,
            "generatedProjectPath": str(project),
            "validationReport": {"status": "passed", "summary": {}, "checks": []},
            "events": [],
        }

        with (
            patch("webapp.api._missing_entry_transactions", return_value=False),
            patch("webapp.api.reconcile_pending_confirmations", return_value=[]),
            patch("webapp.api.actionable_pending", return_value=False),
            patch(
                "webapp.api.prepare_ir_for_automatic_confirmation",
                return_value=({}, {}),
            ),
            patch("webapp.api.stream_agent_workflow_session", return_value=[]),
            patch("webapp.api.workflow_session_state", return_value=final),
            patch(
                "webapp.api._archive_generated_project",
                return_value=self.root / "java-project.zip",
            ),
            patch("webapp.api._generated_files", return_value=[]),
            patch("webapp.api._persistent_downloads", return_value={}),
            patch.object(app.state.task_store, "save_task"),
        ):
            result = endpoint("sid", WorkflowConfirmation(partialIr={}))

        self.assertEqual("complete", result["stage"])
        self.assertNotIn("sid", api._AGENT_SESSIONS)


if __name__ == "__main__":
    unittest.main()