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
# `模块:工厂` 规格 → 已解析的 Sender 缓存（避免每次发送都重新 import）
_SPEC_RESOLVED: dict[str, Sender] = {}


def register(sender: Sender) -> None:
    """注册/替换一个通道（同名覆盖，便于测试替换）。"""
    if not getattr(sender, "name", ""):
        raise ValueError("Sender 必须有非空 name")
    _REGISTRY[sender.name] = sender


def _load_from_spec(spec: str) -> Sender | None:
    """按 `pkg.module:factory` 形式的配置动态加载并注册一个通道。

    这是让「换通道只改配置、不改代码」真正成立的一环：不必在启动流程里手动
    register()，只要把 REPORT_SENDER 填成 `模块:工厂`（工厂返回 Sender；若目标
    本身就是 Sender 对象也可直接用）。加载失败只告警、退回未配置，绝不抛。
    """
    import importlib

    module_path, _, attr = spec.partition(":")
    if not module_path:
        return None
    try:
        module = importlib.import_module(module_path)
    except Exception as e:  # noqa: BLE001 - 加载失败就是"没配好"，不该崩调度器
        logger.warning("加载推送通道模块失败 %s: %s", spec, e)
        return None
    target = getattr(module, attr or "sender", None)
    if target is None:
        logger.warning("推送通道 %s 未找到 %s", spec, attr or "sender")
        return None
    try:
        # 目标本身是 Sender 就直接用；否则当成无参工厂调用
        obj = target if hasattr(target, "send_text") else target()
    except Exception as e:  # noqa: BLE001
        logger.warning("构造推送通道失败 %s: %s", spec, e)
        return None
    if not getattr(obj, "name", ""):
        logger.warning("推送通道 %s 构造出的对象没有 name", spec)
        return None
    register(obj)
    return obj


def active_name() -> str:
    """当前通道名：`REPORT_SENDER` 指定；未指定时用唯一已注册的通道。

    没有任何通道时返回 ""——这是"未接入推送"的正常状态，不是错误。
    `模块:工厂` 形式的配置原样返回，留给 get_sender 惰性加载。
    """
    from server.app.config import Config

    raw = (getattr(Config, "REPORT_SENDER", "") or "").strip()
    if not raw:
        return next(iter(_REGISTRY), "")
    if ":" in raw:
        # 动态加载规格（含模块路径，不能小写化）
        return raw
    name = raw.lower()
    if name not in _REGISTRY:
        logger.warning("未知的 REPORT_SENDER=%s，按未配置处理", raw)
        return ""
    return name


def get_sender(name: str | None = None) -> Sender | None:
    key = name or active_name()
    if not key:
        return None
    if key in _REGISTRY:
        return _REGISTRY[key]
    if key in _SPEC_RESOLVED:
        return _SPEC_RESOLVED[key]
    if ":" in key:
        # 配置成 `模块:工厂` 但还没注册：惰性加载一次并缓存
        loaded = _load_from_spec(key)
        if loaded is not None:
            _SPEC_RESOLVED[key] = loaded
        return loaded
    return None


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
    from .report_render import MESSAGE_MAX_BYTES, clamp_for_message

    target = get_sender(sender)
    if target is None:
        return False, f"{UNCONFIGURED}，已跳过{description}"
    # 截断上限跟随通道能力：Sender 可声明 max_bytes（如企业微信文本上限 2048），
    # 没声明就退回全局保守值。截掉的正是"失败明细"这类尾部信息，必须留痕。
    limit = getattr(target, "max_bytes", None) or MESSAGE_MAX_BYTES
    payload, dropped = clamp_for_message(content, limit)
    if dropped:
        logger.info("%s 文本超通道上限，已省略 %d 行后再发送（存档仍是全文）", description, dropped)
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
