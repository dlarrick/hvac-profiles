#!/usr/bin/env python3
"""Validate advisor/manifest.json and referenced advisor/skills/*.md guides."""

from __future__ import annotations

from enum import StrEnum
import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
ADVISOR_DIR = REPO_ROOT / "advisor"
MANIFEST_PATH = ADVISOR_DIR / "manifest.json"
SKILLS_DIR = ADVISOR_DIR / "skills"

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
SEMVER_RE = re.compile(r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")


class AdvisorIntegration(StrEnum):
    """Canonical integration targets for hosted Advisor skills."""

    HVAC_FUSION = "hvac_fusion"
    HVAC_BUTLER = "hvac_butler"
    PRE_INSTALL = "pre_install"


VALID_INTEGRATIONS = frozenset(item.value for item in AdvisorIntegration)
ALLOWED_TOP_KEYS = frozenset({"version", "skills"})
ALLOWED_SKILL_KEYS = frozenset(
    {
        "id",
        "title",
        "description",
        "integrations",
        "file",
        "min_fusion_version",
        "min_butler_version",
    }
)


def validate_advisor(
    manifest_path: Path | None = None, skills_dir: Path | None = None
) -> tuple[list[str], dict | None]:
    """Validate the Advisor manifest and skill Markdown files.

    Returns `(errors, parsed_manifest_or_none)`.
    """
    manifest_path = MANIFEST_PATH if manifest_path is None else manifest_path
    skills_dir = SKILLS_DIR if skills_dir is None else skills_dir
    errors: list[str] = []
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return [f"Advisor manifest not found at {manifest_path}"], None

    try:
        raw_manifest = manifest_path.read_text(encoding="utf-8")
        manifest = json.loads(raw_manifest)
    except UnicodeDecodeError as err:
        return [f"{manifest_path.name}: invalid UTF-8 ({err})"], None
    except json.JSONDecodeError as err:
        return [f"{manifest_path.name}: invalid JSON ({err})"], None

    if not isinstance(manifest, dict):
        return [f"{manifest_path.name}: root must be a JSON object"], None

    extra_top = set(manifest) - ALLOWED_TOP_KEYS
    if extra_top:
        errors.append(
            f"{manifest_path.name}: unexpected top-level keys: {sorted(extra_top)}"
        )

    version = manifest.get("version")
    if type(version) is not int or version != 1:
        errors.append(f"{manifest_path.name}: version must be integer 1")

    skills = manifest.get("skills")
    if not isinstance(skills, list) or not skills:
        errors.append(f"{manifest_path.name}: skills must be a non-empty list")
        return errors, None

    resolved_skills_dir = skills_dir.resolve()
    seen_ids: set[str] = set()
    referenced_files: set[str] = set()

    for idx, entry in enumerate(skills):
        label = f"skills[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{label}: entry must be an object")
            continue

        extra_keys = set(entry) - ALLOWED_SKILL_KEYS
        if extra_keys:
            errors.append(f"{label}: unexpected keys: {sorted(extra_keys)}")

        skill_id = entry.get("id")
        if not isinstance(skill_id, str) or not SLUG_RE.fullmatch(skill_id):
            errors.append(
                f"{label}: id must match ^[a-z0-9][a-z0-9_-]*$ (got {skill_id!r})"
            )
        else:
            label = f"skill '{skill_id}'"
            if skill_id in seen_ids:
                errors.append(f"{label}: duplicate skill id")
            seen_ids.add(skill_id)

        for text_key in ("title", "description"):
            val = entry.get(text_key)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{label}: {text_key} must be a non-empty string")

        integrations = entry.get("integrations")
        if (
            not isinstance(integrations, list)
            or not integrations
            or not all(isinstance(i, str) for i in integrations)
        ):
            errors.append(f"{label}: integrations must be a non-empty list of strings")
        else:
            invalid_int = [i for i in integrations if i not in VALID_INTEGRATIONS]
            if invalid_int:
                errors.append(
                    f"{label}: unsupported integrations {invalid_int} "
                    f"(allowed: {sorted(VALID_INTEGRATIONS)})"
                )
            if len(set(integrations)) != len(integrations):
                errors.append(f"{label}: duplicate entries in integrations")

        for ver_key in ("min_fusion_version", "min_butler_version"):
            if ver_key in entry:
                ver_val = entry[ver_key]
                if not isinstance(ver_val, str) or not SEMVER_RE.fullmatch(ver_val):
                    errors.append(
                        f"{label}: {ver_key} must be X.Y.Z semver (got {ver_val!r})"
                    )

        file_name = entry.get("file")
        if (
            not isinstance(file_name, str)
            or "\x00" in file_name
            or not file_name.endswith(".md")
            or "/" in file_name
            or "\\" in file_name
            or file_name.startswith(".")
        ):
            errors.append(
                f"{label}: file must be a flat '<slug>.md' filename (got {file_name!r})"
            )
            continue

        if isinstance(skill_id, str) and file_name != f"{skill_id}.md":
            errors.append(f"{label}: file {file_name!r} must match '{skill_id}.md'")

        referenced_files.add(file_name)
        skill_path = skills_dir / file_name
        if skill_path.is_symlink():
            errors.append(f"{label}: symlink skill file {file_name!r} is not allowed")
            continue
        if not skill_path.resolve().is_relative_to(resolved_skills_dir):
            errors.append(f"{label}: file {file_name!r} escapes {skills_dir.name}/")
            continue
        if not skill_path.is_file():
            errors.append(f"{label}: missing skill file {skill_path}")
            continue
        try:
            content = skill_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as err:
            errors.append(f"{label}: skill file {file_name} is not valid UTF-8 ({err})")
            continue
        if not content.strip():
            errors.append(f"{label}: skill file {file_name} is empty")

    if skills_dir.is_dir():
        for item in sorted(skills_dir.iterdir()):
            if item.is_symlink():
                errors.append(
                    f"Unexpected symlink in {skills_dir.name}/: {item.name!r}"
                )
            elif not item.is_file():
                errors.append(
                    f"Unexpected subdirectory in {skills_dir.name}/: {item.name!r}"
                )
            elif item.name not in referenced_files:
                errors.append(f"Unreferenced file in {skills_dir.name}/: {item.name!r}")

    return errors, (manifest if not errors else None)


def main() -> int:
    errors, manifest = validate_advisor()
    if errors or manifest is None:
        print(f"Advisor validation FAILED ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"Validated {len(manifest['skills'])} advisor skill(s) successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
