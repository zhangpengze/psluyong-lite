"""年度归档 CLI 的真实入口回归。"""

from __future__ import annotations

from types import SimpleNamespace

from server import archive
from server.app.services import archive_service


def _run(monkeypatch, argv, *, archive_year=None, verify_year=None, list_runs=None):
    monkeypatch.setattr(
        archive,
        "create_app",
        lambda config: SimpleNamespace(app_context=lambda: _NullContext()),
    )
    if archive_year is not None:
        monkeypatch.setattr(archive_service, "archive_year", archive_year)
    if verify_year is not None:
        monkeypatch.setattr(archive_service, "verify_year", verify_year)
    if list_runs is not None:
        monkeypatch.setattr(archive_service, "list_runs", list_runs)
    return archive.main(argv)


class _NullContext:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_cli_lists_runs(monkeypatch, capsys):
    run = SimpleNamespace(year=2025, status="verified", archived_records=3, expected_records=3)
    assert _run(monkeypatch, ["list"], list_runs=lambda: [run]) == 0
    assert capsys.readouterr().out.strip() == "2025\tverified\t3/3"


def test_cli_verify_returns_nonzero_for_errors(monkeypatch, capsys):
    assert _run(monkeypatch, ["verify", "2025"], verify_year=lambda year: {"errors": ["missing"]}) == 1
    assert "missing" in capsys.readouterr().out


def test_cli_run_defaults_to_previous_year_and_reports_failure(monkeypatch):
    seen = []
    result = SimpleNamespace(year=2025, status="review", archived_records=0, expected_records=1)
    assert _run(monkeypatch, [], archive_year=lambda year: seen.append(year) or result) == 1
    assert seen and seen[0] == archive.date.today().year - 1
