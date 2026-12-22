"""Unit tests for scripts/build_site.py."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import build_site as bs  # noqa: E402


class BuildSiteTests(unittest.TestCase):
    def test_build_site_generates_compact_index_profiles_schema_and_advisor(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "_site"
            count = bs.build_site(out_dir)
            self.assertGreaterEqual(count, 5)

            self.assertTrue((out_dir / "index.html").is_file())
            index_path = out_dir / "v1" / "index.json"
            self.assertTrue(index_path.is_file())

            index_data = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(index_data["version"], 1)
            self.assertEqual(index_data["url_template"], "producers/{id}.json")
            self.assertEqual(
                index_data["fields"], ["id", "make", "series", "model", "type", "fuel"]
            )
            self.assertEqual(len(index_data["rows"]), count)

            rows_by_id = {row[0]: row for row in index_data["rows"]}
            # Propane and natural_gas both normalize to "gas"
            self.assertEqual(rows_by_id["bradford_white/bmfthw"][5], "gas")
            self.assertEqual(rows_by_id["burnham/alta"][5], "gas")
            # Heat pumps normalize to "electric"
            self.assertEqual(rows_by_id["mitsubishi/mxz_xcxxnahz2"][5], "electric")

            # Every indexed profile must exist under v1/producers/
            for profile_id in rows_by_id:
                profile_file = out_dir / "v1" / "producers" / f"{profile_id}.json"
                self.assertTrue(profile_file.is_file(), f"Missing {profile_file}")
                json.loads(profile_file.read_text(encoding="utf-8"))

            # Published v1 JSON Schema matches source bytes and declared $id
            schema_file = out_dir / "schema" / "v1" / "producer.schema.json"
            self.assertTrue(schema_file.is_file())
            self.assertEqual(schema_file.read_bytes(), bs.SCHEMA_V1_PATH.read_bytes())
            schema_data = json.loads(schema_file.read_text(encoding="utf-8"))
            self.assertEqual(
                schema_data["$id"],
                "https://dlarrick.github.io/hvac-profiles/schema/v1/producer.schema.json",
            )

            # Published Advisor skills index and Markdown files with matching SHA-256
            advisor_index_path = out_dir / "advisor" / "v1" / "index.json"
            self.assertTrue(advisor_index_path.is_file())
            advisor_index = json.loads(advisor_index_path.read_text(encoding="utf-8"))
            self.assertEqual(advisor_index["version"], 1)
            self.assertEqual(advisor_index["url_template"], "skills/{id}.md")
            skills = advisor_index["skills"]
            self.assertGreaterEqual(len(skills), 1)
            for skill in skills:
                self.assertTrue(skill["title"])
                self.assertTrue(skill["description"])
                self.assertIsInstance(skill["integrations"], list)
                md_path = out_dir / "advisor" / "v1" / skill["url"]
                self.assertTrue(md_path.is_file(), f"Missing {md_path}")
                digest = hashlib.sha256(md_path.read_bytes()).hexdigest()
                self.assertEqual(skill["sha256"], digest)

            index_html = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn("schema/v1/producer.schema.json", index_html)
            self.assertIn("advisor/v1/index.json", index_html)

    def test_build_site_propagates_version_bounds_and_rejects_bad_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "_site"
            skills_dir = root / "skills"
            skills_dir.mkdir()
            (skills_dir / "test_guide.md").write_text(
                "# Guide\nBody.\n", encoding="utf-8"
            )
            manifest_path = root / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "skills": [
                            {
                                "id": "test_guide",
                                "title": "Test Guide",
                                "description": "Desc.",
                                "integrations": ["hvac_fusion", "hvac_butler"],
                                "min_fusion_version": "0.2.12",
                                "min_butler_version": "0.3.3",
                                "file": "test_guide.md",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(bs, "ADVISOR_MANIFEST_PATH", manifest_path),
                mock.patch.object(bs, "ADVISOR_SKILLS_DIR", skills_dir),
            ):
                bs.build_site(out_dir)
                idx = json.loads(
                    (out_dir / "advisor" / "v1" / "index.json").read_text(
                        encoding="utf-8"
                    )
                )
                skill = idx["skills"][0]
                self.assertEqual(skill["min_fusion_version"], "0.2.12")
                self.assertEqual(skill["min_butler_version"], "0.3.3")

            # Missing schema fails fast instead of deploying broken links
            with mock.patch.object(bs, "SCHEMA_V1_PATH", root / "missing.json"):
                with self.assertRaises(FileNotFoundError):
                    bs.build_site(out_dir)

            # Path traversal in manifest is rejected by build_site
            bad_manifest = root / "bad_manifest.json"
            bad_manifest.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "skills": [
                            {
                                "id": "escape",
                                "title": "Escape",
                                "description": "Bad.",
                                "integrations": ["hvac_fusion"],
                                "file": "../escape.md",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(bs, "ADVISOR_MANIFEST_PATH", bad_manifest),
                mock.patch.object(bs, "ADVISOR_SKILLS_DIR", skills_dir),
            ):
                with self.assertRaises(ValueError):
                    bs.build_site(out_dir)


if __name__ == "__main__":
    unittest.main()
