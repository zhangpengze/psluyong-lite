"""通知出口注册表：把「发一条文本」从日报/告警逻辑里解耦。

当前不内置任何通道：没有接入机器人时，日报只生成存档、不推送，
`send_text()` 返回 `(False, "未配置推送通道")`，不会抛异常——
日报已存档，通知失败不该把调度器带崩。

要接企业微信/自建网关/测试桩，实现 `Sender` 并在启动时 `register()`，
用 `REPORT_SENDER` 指定通道名；业务代码一行不用动。

注意运维告警另有独立 webhook（`bot/ops_webhook.py`），**不经过这里的通道**，
避免通道故障时日报和告警一起静默。
"""

from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

logger = logging.getLogger(__name__)

UNCONFIGURED = "未配置推送通道"


@runtime_checkable
class Sender(Protocol):
    """一个出站文本通道。"""

    name: str

    def config_problem(self, need_group: bool = True) -> str:
        """返回 "" 表示可用；否则返回缺什么（供日志/界面拼原因）。"""

    def send_text(
        self, content: str, group_id: str | None = None, description: str = "通知"
    ) -> tuple[bool, str]:
        """发送；返回 (是否成功, 说明)。实现内部自己处理重试与超时。"""


_REGISTRY: dict[str, Sender] = {}


def register(sender: Sender) -> None:
    """注册/替换一个通道（同名覆盖，便于测试替换）。"""
    if not getattr(sender, "name", ""):
        raise ValueError("Sender 必须有非空 name")
    _REGISTRY[sender.name] = sender


def active_name() -> str:
    """当前通道名：`REPORT_SENDER` 指定；未指定时用唯一已注册的通道。

    没有任何通道时返回 ""——这是"未接入推送"的正常状态，不是错误。
    """
    from server.app.config import Config

    name = (getattr(Config, "REPORT_SENDER", "") or "").strip().lower()
    if not name:
        return next(iter(_REGISTRY), "")
    if name not in _REGISTRY:
        logger.warning("未知的 REPORT_SENDER=%s，按未配置处理", name)
        return ""
    return name


def get_sender(name: str | None = None) -> Sender | None:
    key = name or active_name()
    return _REGISTRY.get(key) if key else None


def config_problem(need_group: bool = True) -> str:
    """当前通道是否可用（"" = 可用）。没有通道时返回 UNCONFIGURED。"""
    sender = get_sender()
    if sender is None:
        return UNCONFIGURED
    return sender.config_problem(need_group=need_group)


def send_text(
    content: str,
    group_id: str | None = None,
    description: str = "通知",
    sender: str | None = None,
) -> tuple[bool, str]:
    """把文本发到当前通道。任何异常都收敛成 (False, 原因)，绝不抛给调度器。

    发送前统一按行截断：任何通道都有消息长度上限，而日报存档仍是全文。
    """
    from .report_render import clamp_for_message

    target = get_sender(sender)
    if target is None:
        return False, f"{UNCONFIGURED}，已跳过{description}"
    payload, _ = clamp_for_message(content)
    try:
        return target.send_text(payload, group_id=group_id, description=description)
    except Exception as e:  # noqa: BLE001 - 通知失败不能拖垮日报/备份任务
        logger.exception("通知通道 %s 异常", sender or active_name())
        return False, f"通知通道异常: {e}"


__all__ = [
    "UNCONFIGURED",
    "Sender",
    "active_name",
    "config_problem",
    "get_sender",
    "register",
    "send_text",
]
