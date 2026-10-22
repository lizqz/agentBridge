from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from webapp.analysis_cache import DistillationCache


class DistillationCacheTests(unittest.TestCase):
    def test_cache_is_content_addressed_and_uses_only_fixed_artifact_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "renamed.zip"
            archive.write_bytes(b"project zip bytes")
            source = root / "outside-name.json"
            source.write_text('{"template":true}', encoding="utf-8")
            cache = DistillationCache(root / "cache")

            stored = cache.store(
                archive,
                {"projectName": "demo", "rows": []},
                {"template": source},
            )

            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertEqual(digest, stored.archive_sha256)
            self.assertEqual(
                (root / "cache").resolve()
                / digest
                / "skeleton-template.v1.json",
                stored.artifact_paths["template"],
            )
            self.assertNotIn("outside-name", stored.artifact_paths["template"].name)
            self.assertIsNone(cache.load_digest("../escape"))

    def test_corrupt_cached_artifact_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "demo.zip"
            archive.write_bytes(b"project zip bytes")
            source = root / "template.json"
            source.write_text('{"template":true}', encoding="utf-8")
            cache = DistillationCache(root / "cache")
            stored = cache.store(
                archive,
                {"projectName": "demo"},
                {"template": source},
            )

            stored.artifact_paths["template"].write_text(
                "tampered", encoding="utf-8"
            )

            self.assertIsNone(cache.load_archive(archive))
            repaired = cache.store(
                archive,
                {"projectName": "demo"},
                {"template": source},
            )
            self.assertEqual(
                '{"template":true}',
                repaired.artifact_paths["template"].read_text(),
            )


if __name__ == "__main__":
    unittest.main()
