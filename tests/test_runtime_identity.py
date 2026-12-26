"""运行身份：源码修改只改变磁盘指纹，不会改已在内存中的进程身份。"""

from __future__ import annotations

from datetime import datetime, timezone
from server.app import runtime as runtime_mod


def test_fingerprint_changes_with_backend_source(tmp_path, monkeypatch):
    (tmp_path / "server").mkdir()
    source = tmp_path / "server" / "item.py"
    source.write_text("one = 1\n", encoding="utf-8")
    monkeypatch.setattr(runtime_mod, "ROOT", tmp_path)
    first = runtime_mod.source_fingerprint(("server",))
    source.write_text("one = 2\n", encoding="utf-8")
    second = runtime_mod.source_fingerprint(("server",))
    assert first != second


def test_runtime_identity_is_immutable_after_import(monkeypatch):
    fixed = runtime_mod.Runtime(
        fingerprint="a" * 64,
        git="123456789abc",
        started_at=datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc),
        mode="development",
        pid=123,
    )
    monkeypatch.setattr(runtime_mod, "_RUNTIME", fixed)
    monkeypatch.setattr(runtime_mod, "current_source_matches", lambda: False)
    info = runtime_mod.runtime_info()
    assert info["fingerprint"] == "a" * 64
    assert info["source_changed"] is True


def test_production_does_not_watch_source(monkeypatch):
    fixed = runtime_mod.Runtime(
        fingerprint="b" * 64,
        git="abcdef123456",
        started_at=datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc),
        mode="production",
        pid=456,
    )
    monkeypatch.setattr(runtime_mod, "_RUNTIME", fixed)
    assert runtime_mod.current_source_matches() is True


def test_dev_server_refuses_unknown_listener(tmp_path, monkeypatch):
    import scripts.dev_server as dev_server

    original_root = dev_server.ROOT
    try:
        dev_server.ROOT = tmp_path
        monkeypatch.setattr(dev_server, "_listener_pid", lambda _port: 99999)
        monkeypatch.setattr(dev_server, "_port_free", lambda _port: False)
        try:
            dev_server.restart(65432, 0.1)
        except RuntimeError as exc:
            assert "没有本启动器登记标记" in str(exc)
        else:
            raise AssertionError("未登记的占口进程必须被拒绝")
    finally:
        dev_server.ROOT = original_root
