"""出站通道可插拔 + 独立运维 webhook。

两条底线：
1. 运维告警不能和日报同源静默——默认通道没配/挂了，webhook 仍要发出去；
2. 换通道只注册一个 Sender，日报/告警代码不动。
"""

from __future__ import annotations

import pytest

from bot import notifier
from bot import report_alert as alert_mod
from server.app.config import Config


@pytest.fixture()
def alert_cfg(fake_notifier, monkeypatch, tmp_path):
    from server.app import config as config_mod

    monkeypatch.setattr(config_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Config, "ALERT_ON_OPS_FAILURE", True)
    monkeypatch.setattr(Config, "ALERT_WEBHOOK_URL", "")
    alert_mod.reset_ops_alert_throttle()
    yield tmp_path
    alert_mod.reset_ops_alert_throttle()


class FakeHook:
    def __init__(self, status: int = 200):
        self.status = status
        self.calls: list[tuple[str, dict]] = []
        self.raise_error: Exception | None = None

    def post(self, url, json=None, timeout=None, headers=None):
        if self.raise_error is not None:
            raise self.raise_error
        self.calls.append((url, json or {}))

        class R:
            status_code = self.status
            text = "ok"

        return R()


def test_webhook_still_sent_when_channel_unconfigured(alert_cfg, fake_notifier, monkeypatch):
    """默认通道没配（最典型的"与日报同源静默"）时，webhook 必须独立报出去"""
    import requests

    hook = FakeHook()
    monkeypatch.setattr(requests, "post", hook.post)
    fake_notifier.problem = "未配置推送通道"
    monkeypatch.setattr(Config, "ALERT_WEBHOOK_URL", "https://hook.test/alert")
    monkeypatch.setattr(Config, "ALERT_WEBHOOK_TYPE", "feishu")

    ok, msg = alert_mod.push_ops_alert("备份失败", "disk full", kind="backup")

    assert ok is True, msg
    assert len(hook.calls) == 1
    url, payload = hook.calls[0]
    assert url == "https://hook.test/alert"
    assert payload["msg_type"] == "text"
    assert "备份失败" in payload["content"]["text"]


def test_webhook_failure_does_not_block_channel(alert_cfg, fake_notifier, monkeypatch):
    """webhook 挂了不影响通知通道；两条腿互为备份"""
    import requests

    from bot import ops_webhook

    monkeypatch.setattr(ops_webhook, "WEBHOOK_BACKOFF_S", (0, 0))
    hook = FakeHook(status=500)
    monkeypatch.setattr(requests, "post", hook.post)
    monkeypatch.setattr(Config, "ALERT_WEBHOOK_URL", "https://hook.test/alert")

    ok, msg = alert_mod.push_ops_alert("镜像失败", "PermissionError", kind="mirror")

    assert ok is True, msg
    assert len(fake_notifier.texts) == 1


def test_no_channel_still_records_unconfigured(alert_cfg, fake_notifier, monkeypatch):
    fake_notifier.problem = "未配置推送通道"
    monkeypatch.setattr(Config, "ALERT_WEBHOOK_URL", "")

    ok, msg = alert_mod.push_ops_alert("没通道", "", kind="ops")

    assert ok is False and "未配置" in msg


def test_custom_sender_can_be_registered(monkeypatch):
    """换通道只需要 register，不碰 report / report_alert"""
    sent: list[tuple[str, str | None, str]] = []

    class Dummy:
        name = "dummy"

        def config_problem(self, need_group: bool = True) -> str:
            return ""

        def send_text(self, content, group_id=None, description="通知"):
            sent.append((content, group_id, description))
            return True, "dummy ok"

    notifier.register(Dummy())
    try:
        monkeypatch.setattr(Config, "REPORT_SENDER", "dummy")
        ok, msg = notifier.send_text("hello", description="测试")
        assert (ok, msg) == (True, "dummy ok")
        assert sent == [("hello", None, "测试")]
    finally:
        notifier._REGISTRY.pop("dummy", None)


def test_unknown_sender_is_treated_as_unconfigured(monkeypatch):
    """写了不存在的通道名：按"未配置"处理，绝不偷偷回退到别的通道。"""
    monkeypatch.setattr(Config, "REPORT_SENDER", "does-not-exist")
    assert notifier.active_name() == ""
    ok, msg = notifier.send_text("x")
    assert ok is False and "未配置" in msg


def test_report_sender_supports_module_factory_spec(monkeypatch):
    """REPORT_SENDER 支持 `模块:工厂`：换通道只改配置、不改代码，也不必手动 register。"""
    import sys
    import types

    mod = types.ModuleType("_spec_sender_mod")

    class SpecSender:
        name = "specsender"

        def config_problem(self, need_group: bool = True) -> str:
            return ""

        def send_text(self, content, group_id=None, description="通知"):
            return True, "spec ok"

    mod.build = lambda: SpecSender()
    sys.modules["_spec_sender_mod"] = mod
    try:
        monkeypatch.setattr(Config, "REPORT_SENDER", "_spec_sender_mod:build")
        assert notifier.active_name() == "_spec_sender_mod:build"
        ok, msg = notifier.send_text("hi")
        assert (ok, msg) == (True, "spec ok")
    finally:
        sys.modules.pop("_spec_sender_mod", None)
        notifier._REGISTRY.pop("specsender", None)
