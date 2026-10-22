"""Persistent SQLite storage for generated AgentBridge tasks."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TaskArtifact:
    kind: str
    filename: str
    media_type: str
    content: bytes


class GenerationTaskStore:
    """Store generated projects and reports atomically in SQLite."""

    def __init__(self, database_path: Path):
        self.database_path = database_path.resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS generation_tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    source_filename TEXT NOT NULL,
                    task_mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    validation_passed INTEGER NOT NULL CHECK (validation_passed IN (0, 1)),
                    generation_attempts INTEGER NOT NULL CHECK (generation_attempts >= 0),
                    created_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS generation_artifacts (
                    task_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
                    sha256 TEXT NOT NULL,
                    content BLOB NOT NULL,
                    PRIMARY KEY (task_id, kind),
                    FOREIGN KEY (task_id) REFERENCES generation_tasks(task_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_generation_tasks_created_at
                    ON generation_tasks(created_at DESC);
                """
            )
            connection.execute("PRAGMA user_version = 1")

    def save_task(
        self,
        *,
        task_id: str,
        session_id: str,
        source_filename: str,
        task_mode: str,
        status: str,
        validation_passed: bool,
        generation_attempts: int,
        metadata: dict[str, Any],
        artifacts: list[TaskArtifact],
    ) -> dict[str, Any]:
        if not artifacts or not any(item.kind == "project" for item in artifacts):
            raise ValueError("持久化生成任务时缺少工程 ZIP。")
        if len({item.kind for item in artifacts}) != len(artifacts):
            raise ValueError("同一生成任务不能包含重复类型的附件。")

        created_at = (
            datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
        metadata_json = json.dumps(
            metadata,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO generation_tasks (
                    task_id, session_id, source_filename, task_mode, status,
                    validation_passed, generation_attempts, created_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    session_id,
                    Path(source_filename).name,
                    task_mode,
                    status,
                    int(validation_passed),
                    generation_attempts,
                    created_at,
                    metadata_json,
                ),
            )
            connection.executemany(
                """
                INSERT INTO generation_artifacts (
                    task_id, kind, filename, media_type, size_bytes, sha256, content
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        task_id,
                        artifact.kind,
                        Path(artifact.filename).name,
                        artifact.media_type,
                        len(artifact.content),
                        hashlib.sha256(artifact.content).hexdigest(),
                        artifact.content,
                    )
                    for artifact in artifacts
                ],
            )
        task = self.get_task(task_id)
        if task is None:  # pragma: no cover - the committed row must be readable
            raise RuntimeError("生成任务写入 SQLite 后无法读取。")
        return task

    def list_tasks(self, *, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT task_id, source_filename, task_mode, status,
                       validation_passed, generation_attempts, created_at
                FROM generation_tasks
                ORDER BY created_at DESC, task_id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._task_summary(row) for row in rows]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM generation_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return None
            artifacts = connection.execute(
                """
                SELECT kind, filename, media_type, size_bytes, sha256
                FROM generation_artifacts
                WHERE task_id = ?
                ORDER BY kind
                """,
                (task_id,),
            ).fetchall()
        return {
            **self._task_summary(row),
            "sessionId": row["session_id"],
            "metadata": json.loads(row["metadata_json"]),
            "artifacts": [
                {
                    "kind": artifact["kind"],
                    "filename": artifact["filename"],
                    "mediaType": artifact["media_type"],
                    "sizeBytes": artifact["size_bytes"],
                    "sha256": artifact["sha256"],
                }
                for artifact in artifacts
            ],
        }

    def get_artifact(self, task_id: str, kind: str) -> TaskArtifact | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT kind, filename, media_type, content
                FROM generation_artifacts
                WHERE task_id = ? AND kind = ?
                """,
                (task_id, kind),
            ).fetchone()
        if row is None:
            return None
        return TaskArtifact(
            kind=row["kind"],
            filename=row["filename"],
            media_type=row["media_type"],
            content=bytes(row["content"]),
        )

    def integrity_check(self) -> str:
        with closing(self._connect()) as connection:
            row = connection.execute("PRAGMA integrity_check").fetchone()
        return str(row[0])

    @staticmethod
    def _task_summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "taskId": row["task_id"],
            "sourceFilename": row["source_filename"],
            "taskMode": row["task_mode"],
            "status": row["status"],
            "validationPassed": bool(row["validation_passed"]),
            "generationAttempts": row["generation_attempts"],
            "createdAt": row["created_at"],
        }
