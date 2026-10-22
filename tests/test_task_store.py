from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from webapp.task_store import GenerationTaskStore, TaskArtifact


class GenerationTaskStoreTests(unittest.TestCase):
    def test_persists_metadata_and_artifact_bytes_across_instances(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database_path = Path(temporary) / "tasks.sqlite3"
            project_bytes = b"PK\x03\x04project"
            store = GenerationTaskStore(database_path)
            store.save_task(
                task_id="task-1",
                session_id="session-1",
                source_filename="interface.md",
                task_mode="default",
                status="completed",
                validation_passed=True,
                generation_attempts=1,
                metadata={"generatedFiles": [{"path": "README.md"}]},
                artifacts=[
                    TaskArtifact(
                        "project",
                        "java-project.zip",
                        "application/zip",
                        project_bytes,
                    )
                ],
            )

            restarted = GenerationTaskStore(database_path)
            task = restarted.get_task("task-1")
            artifact = restarted.get_artifact("task-1", "project")
            integrity = restarted.integrity_check()

        self.assertIsNotNone(task)
        self.assertEqual("interface.md", task["sourceFilename"])
        self.assertEqual("README.md", task["metadata"]["generatedFiles"][0]["path"])
        self.assertEqual(
            hashlib.sha256(project_bytes).hexdigest(),
            task["artifacts"][0]["sha256"],
        )
        self.assertIsNotNone(artifact)
        self.assertEqual(project_bytes, artifact.content)
        self.assertEqual("ok", integrity)

    def test_rejects_task_without_project_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = GenerationTaskStore(Path(temporary) / "tasks.sqlite3")
            with self.assertRaisesRegex(ValueError, "缺少工程 ZIP"):
                store.save_task(
                    task_id="task-1",
                    session_id="session-1",
                    source_filename="interface.md",
                    task_mode="default",
                    status="completed",
                    validation_passed=True,
                    generation_attempts=1,
                    metadata={},
                    artifacts=[],
                )


if __name__ == "__main__":
    unittest.main()
