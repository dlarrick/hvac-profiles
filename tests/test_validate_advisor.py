"""Unit tests for scripts/validate_advisor.py."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import validate_advisor as va  # noqa: E402

VALID_MANIFEST = {
    "version": 1,
    "skills": [
        {
            "id": "sample_skill",
            "title": "Sample Skill",
            "description": "A test Advisor guide.",
            "integrations": ["hvac_fusion", "hvac_butler"],
            "min_fusion_version": "0.2.12",
            "min_butler_version": "0.3.3",
            "file": "sample_skill.md",
        }
    ],
}


class ValidateAdvisorTests(unittest.TestCase):
    def _validate(
        self,
        manifest: object,
        skill_files: dict[str, str | bytes] | None = None,
    ) -> list[str]:
        files: dict[str, str | bytes] = (
            {"sample_skill.md": "# Sample Skill\n\nContent.\n"}
            if skill_files is None
            else skill_files
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path = root / "manifest.json"
            skills_dir = root / "skills"
            skills_dir.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            for name, content in files.items():
                if isinstance(content, bytes):
                    (skills_dir / name).write_bytes(content)
                else:
                    (skills_dir / name).write_text(content, encoding="utf-8")
            errors, _ = va.validate_advisor(manifest_path, skills_dir)
            return errors

    def test_repo_advisor_manifest_passes(self) -> None:
        self.assertEqual(va.main(), 0)

    def test_valid_manifest_with_semver_bounds_passes(self) -> None:
        self.assertEqual(self._validate(VALID_MANIFEST), [])

    def test_rejects_missing_corrupt_or_non_object_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "manifest.json"
            skills_dir = root / "skills"
            skills_dir.mkdir()
            errs, parsed = va.validate_advisor(missing, skills_dir)
            self.assertIsNone(parsed)
            self.assertTrue(any("not found" in e for e in errs))

            missing.write_text("{not json", encoding="utf-8")
            errs, _ = va.validate_advisor(missing, skills_dir)
            self.assertTrue(any("invalid JSON" in e for e in errs))

            missing.write_bytes(b"\xff\xfe")
            errs, _ = va.validate_advisor(missing, skills_dir)
            self.assertTrue(any("invalid UTF-8" in e for e in errs))

            missing.write_text("[]", encoding="utf-8")
            errs, _ = va.validate_advisor(missing, skills_dir)
            self.assertTrue(any("JSON object" in e for e in errs))

            with (
                mock.patch.object(va, "MANIFEST_PATH", missing),
                mock.patch.object(va, "SKILLS_DIR", skills_dir),
            ):
                self.assertEqual(va.main(), 1)

    def test_rejects_bad_version_types_including_bool_and_float(self) -> None:
        for bad_ver in (True, 1.0, 2, "1", None):
            bad = copy.deepcopy(VALID_MANIFEST)
            bad["version"] = bad_ver
            errs = self._validate(bad)
            self.assertTrue(
                any("version must be integer 1" in e for e in errs),
                f"Should reject version={bad_ver!r}, got {errs}",
            )

    def test_rejects_unknown_keys_and_empty_skills(self) -> None:
        bad = copy.deepcopy(VALID_MANIFEST)
        bad["extra"] = True
        errs = self._validate(bad)
        self.assertTrue(any("unexpected top-level keys" in e for e in errs))

        bad_skill = copy.deepcopy(VALID_MANIFEST)
        bad_skill["skills"][0]["unknown_field"] = "nope"
        errs = self._validate(bad_skill)
        self.assertTrue(any("unexpected keys" in e for e in errs))

        empty = copy.deepcopy(VALID_MANIFEST)
        empty["skills"] = []
        errs = self._validate(empty)
        self.assertTrue(any("non-empty list" in e for e in errs))

    def test_rejects_bad_slug_trailing_newline_and_duplicate_id(self) -> None:
        for bad_id in ("BadSlug", "sample_skill\n", ""):
            bad_slug = copy.deepcopy(VALID_MANIFEST)
            bad_slug["skills"][0]["id"] = bad_id
            bad_slug["skills"][0]["file"] = "sample_skill.md"
            errs = self._validate(bad_slug)
            self.assertTrue(
                any("id must match" in e for e in errs),
                f"Should reject id={bad_id!r}, got {errs}",
            )

        dup = copy.deepcopy(VALID_MANIFEST)
        dup["skills"].append(copy.deepcopy(VALID_MANIFEST["skills"][0]))
        errs = self._validate(dup)
        self.assertTrue(any("duplicate skill id" in e for e in errs))

    def test_rejects_empty_text_and_invalid_integrations(self) -> None:
        for key in ("title", "description"):
            bad = copy.deepcopy(VALID_MANIFEST)
            bad["skills"][0][key] = "   "
            errs = self._validate(bad)
            self.assertTrue(any(f"{key} must be a non-empty string" in e for e in errs))

        bad_int = copy.deepcopy(VALID_MANIFEST)
        bad_int["skills"][0]["integrations"] = ["unknown_integration"]
        errs = self._validate(bad_int)
        self.assertTrue(any("unsupported integrations" in e for e in errs))

        dup_int = copy.deepcopy(VALID_MANIFEST)
        dup_int["skills"][0]["integrations"] = ["hvac_fusion", "hvac_fusion"]
        errs = self._validate(dup_int)
        self.assertTrue(any("duplicate entries in integrations" in e for e in errs))

    def test_rejects_bad_semver_including_null_leading_zero_and_newline(self) -> None:
        for key in ("min_fusion_version", "min_butler_version"):
            for bad_ver in ("v0.2", "01.2.3", "0.2.12\n", "\u0660.2.1", None, 123):
                bad = copy.deepcopy(VALID_MANIFEST)
                bad["skills"][0][key] = bad_ver
                errs = self._validate(bad)
                self.assertTrue(
                    any(f"{key} must be X.Y.Z semver" in e for e in errs),
                    f"Should reject {key}={bad_ver!r}, got {errs}",
                )

    def test_rejects_bad_file_paths_symlinks_encoding_and_orphans(self) -> None:
        for bad_file in (
            "../escape.md",
            "sub/sample_skill.md",
            ".hidden.md",
            "a\x00.md",
        ):
            bad_path = copy.deepcopy(VALID_MANIFEST)
            bad_path["skills"][0]["file"] = bad_file
            errs = self._validate(bad_path)
            self.assertTrue(
                any("flat '<slug>.md'" in e for e in errs),
                f"Should reject file={bad_file!r}, got {errs}",
            )

        mismatch = copy.deepcopy(VALID_MANIFEST)
        mismatch["skills"][0]["file"] = "other.md"
        errs = self._validate(mismatch, {"other.md": "# Other"})
        self.assertTrue(any("must match 'sample_skill.md'" in e for e in errs))

        errs_missing = self._validate(VALID_MANIFEST, {})
        self.assertTrue(any("missing skill file" in e for e in errs_missing))

        errs_empty = self._validate(VALID_MANIFEST, {"sample_skill.md": "   \n"})
        self.assertTrue(any("is empty" in e for e in errs_empty))

        errs_utf8 = self._validate(VALID_MANIFEST, {"sample_skill.md": b"\xff\xfe"})
        self.assertTrue(any("not valid UTF-8" in e for e in errs_utf8))

        errs_orphan = self._validate(
            VALID_MANIFEST,
            {"sample_skill.md": "# Ok", "orphan.md": "# Unlisted"},
        )
        self.assertTrue(any("Unreferenced file" in e for e in errs_orphan))

        # Symlink pointing outside skills_dir must be rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "secret.md"
            outside.write_text("# Secret", encoding="utf-8")
            manifest_path = root / "manifest.json"
            skills_dir = root / "skills"
            skills_dir.mkdir()
            manifest_path.write_text(json.dumps(VALID_MANIFEST), encoding="utf-8")
            (skills_dir / "sample_skill.md").symlink_to(outside)
            errs_sym, _ = va.validate_advisor(manifest_path, skills_dir)
            self.assertTrue(any("symlink" in e for e in errs_sym))


if __name__ == "__main__":
    unittest.main()
