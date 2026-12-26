"""发布前脚本 scripts/check_versions.py 的行为测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "check_versions", REPO / "scripts" / "check_versions.py"
)
assert SPEC and SPEC.loader
versions = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(versions)


def test_current_repository_versions_are_consistent():
    found = versions.find_versions()
    assert len(set(found.values())) == 1
    assert "client/src-tauri/Cargo.lock" in found


def test_matching_tag_passes(capsys):
    current = next(iter(versions.find_versions().values()))
    assert versions.main(["--tag", f"v{current}"]) == 0
    assert "[OK]" in capsys.readouterr().out


def test_mismatched_tag_fails(capsys):
    assert versions.main(["--tag", "v999.999.999"]) == 1
    assert "不一致" in capsys.readouterr().out


def test_internal_version_drift_is_reported(monkeypatch, capsys):
    monkeypatch.setattr(
        versions,
        "find_versions",
        lambda: {"client/package.json": "1.2.0", "client/src-tauri/Cargo.toml": "1.1.0"},
    )
    assert versions.main([]) == 1
    out = capsys.readouterr().out
    assert "版本号不一致" in out
    assert "1.2.0" in out
