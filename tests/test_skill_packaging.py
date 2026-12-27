from __future__ import annotations

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parents[1]))

from scripts.package_skill import package  # noqa: E402


def _write_skill(root: Path) -> Path:
    bundle = root / "example-forge"
    profile = bundle / "profiles" / "local"
    profile.mkdir(parents=True)
    (bundle / "SKILL.md").write_text(
        "---\n"
        "name: example-forge\n"
        "description: Synthetic Forge workflow.\n"
        "---\n\n# Example Forge workflow\n",
        encoding="utf-8",
    )
    (profile / "dataflow.yaml").write_text("nodes: []\n", encoding="utf-8")
    manifest = {
        "manifest_version": 2,
        "name": "example-forge",
        "version": "1.2.3",
        "description": "Synthetic Forge workflow.",
        "skill_document": "SKILL.md",
        "gateway_url": "http://127.0.0.1:9",
        "required_tools": ["demo.query", "demo.action"],
        "profiles": {"local": {"dataflow": "profiles/local/dataflow.yaml"}},
    }
    (bundle / "skill.yaml").write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )
    return bundle


def test_skill_packaging_is_deterministic_and_excludes_build_junk(tmp_path: Path) -> None:
    skill = _write_skill(tmp_path / "source")
    (skill / "notes.txt").write_text("stable payload\n", encoding="utf-8")
    junk = skill / "node_modules" / "dependency"
    junk.mkdir(parents=True)
    (junk / "ignored.js").write_text("ignored", encoding="utf-8")

    first = package(skill, tmp_path / "out-one")
    second = package(skill, tmp_path / "out-two")

    assert first.read_bytes() == second.read_bytes()
