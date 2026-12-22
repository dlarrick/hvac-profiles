#!/usr/bin/env python3
"""Build the static GitHub Pages site with profiles, v1 JSON Schema, and Advisor skills."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_advisor import validate_advisor  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent
PRODUCERS_DIR = REPO_ROOT / "producers"
SCHEMA_V1_PATH = REPO_ROOT / "schema" / "v1" / "producer.schema.json"
ADVISOR_MANIFEST_PATH = REPO_ROOT / "advisor" / "manifest.json"
ADVISOR_SKILLS_DIR = REPO_ROOT / "advisor" / "skills"

INDEX_FIELDS = ["id", "make", "series", "model", "type", "fuel"]


def _normalize_fuel(data: dict) -> str:
    """Map equipment fuel_type into a coarse index category."""
    if data.get("producer_type") == "inverter_heat_pump":
        return "electric"
    fuel = str(data.get("fuel_type", "")).lower()
    if fuel in ("natural_gas", "propane"):
        return "gas"
    return fuel


def _build_advisor_site(output_dir: Path, generated_at: str) -> list[dict[str, object]]:
    """Validate and publish advisor/v1/index.json and advisor/v1/skills/*.md."""
    errors, manifest = validate_advisor(ADVISOR_MANIFEST_PATH, ADVISOR_SKILLS_DIR)
    if errors or manifest is None:
        detail = "; ".join(errors) if errors else "invalid advisor manifest"
        raise ValueError(f"Advisor validation failed: {detail}")

    advisor_v1_dir = output_dir / "advisor" / "v1"
    skills_out_dir = advisor_v1_dir / "skills"
    skills_out_dir.mkdir(parents=True, exist_ok=True)
    resolved_out = skills_out_dir.resolve()
    resolved_src = ADVISOR_SKILLS_DIR.resolve()

    published_skills: list[dict[str, object]] = []
    for entry in manifest["skills"]:
        skill_id = str(entry["id"])
        file_name = str(entry["file"])
        src_skill = ADVISOR_SKILLS_DIR / file_name
        dst_skill = skills_out_dir / f"{skill_id}.md"
        if not src_skill.resolve().is_relative_to(resolved_src):
            raise ValueError(f"Skill source path escapes skills dir: {file_name!r}")
        if not dst_skill.resolve().is_relative_to(resolved_out):
            raise ValueError(f"Skill output path escapes output dir: {skill_id!r}")

        raw_bytes = src_skill.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        dst_skill.write_bytes(raw_bytes)

        skill_record: dict[str, object] = {
            "id": skill_id,
            "title": str(entry["title"]),
            "description": str(entry["description"]),
            "integrations": list(entry["integrations"]),
            "sha256": sha256,
            "url": f"skills/{skill_id}.md",
        }
        for ver_key in ("min_fusion_version", "min_butler_version"):
            if ver_key in entry:
                skill_record[ver_key] = str(entry[ver_key])
        published_skills.append(skill_record)

    advisor_index = {
        "version": 1,
        "generated_at": generated_at,
        "url_template": "skills/{id}.md",
        "skills": published_skills,
    }
    (advisor_v1_dir / "index.json").write_text(
        json.dumps(advisor_index, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    return published_skills


def build_site(output_dir: Path) -> int:
    if not SCHEMA_V1_PATH.is_file():
        raise FileNotFoundError(f"Required v1 JSON Schema missing: {SCHEMA_V1_PATH}")
    # Verify schema is valid JSON before publishing
    schema_bytes = SCHEMA_V1_PATH.read_bytes()
    json.loads(schema_bytes.decode("utf-8"))

    v1_dir = output_dir / "v1"
    v1_producers_dir = v1_dir / "producers"
    if output_dir.exists():
        shutil.rmtree(output_dir)
    v1_producers_dir.mkdir(parents=True, exist_ok=True)

    generated_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    rows: list[list[str]] = []
    for src_path in sorted(PRODUCERS_DIR.rglob("*.json")):
        rel_path = src_path.relative_to(PRODUCERS_DIR)
        profile_id = rel_path.with_suffix("").as_posix()

        data = json.loads(src_path.read_text(encoding="utf-8"))
        rows.append(
            [
                profile_id,
                str(data.get("make", "")),
                str(data.get("series", "")),
                str(data.get("model", "")),
                str(data.get("producer_type", "")),
                _normalize_fuel(data),
            ]
        )

        dst_path = v1_producers_dir / rel_path
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        # Write minified JSON for published profiles
        dst_path.write_text(
            json.dumps(data, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )

    index_payload = {
        "version": 1,
        "generated_at": generated_at,
        "url_template": "producers/{id}.json",
        "fields": INDEX_FIELDS,
        "rows": rows,
    }
    (v1_dir / "index.json").write_text(
        json.dumps(index_payload, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )

    schema_dst = output_dir / "schema" / "v1" / "producer.schema.json"
    schema_dst.parent.mkdir(parents=True, exist_ok=True)
    schema_dst.write_bytes(schema_bytes)

    _build_advisor_site(output_dir, generated_at)

    (output_dir / "index.html").write_text(
        """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>HVAC Profiles</title></head>
<body>
  <h1>HVAC Profiles</h1>
  <p>Machine-readable equipment profile index: <a href="v1/index.json">v1/index.json</a></p>
  <p>Producer profile JSON Schema (v1): <a href="schema/v1/producer.schema.json">schema/v1/producer.schema.json</a></p>
  <p>Advisor skills index: <a href="advisor/v1/index.json">advisor/v1/index.json</a></p>
  <p>Source &amp; License (CC BY-SA 4.0): <a href="https://github.com/dlarrick/hvac-profiles">github.com/dlarrick/hvac-profiles</a></p>
</body>
</html>
""",
        encoding="utf-8",
    )
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "_site",
        help="Output directory for generated static site (default: _site)",
    )
    args = parser.parse_args()
    count = build_site(args.output)
    print(f"Built site at {args.output} with {count} profile(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
