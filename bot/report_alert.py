"""告警推送与节流（拆自 report.py）。

两类告警各自独立节流：
  - push_alert：员工录用失败即时告警，间隔取 Config.ALERT_MIN_INTERVAL_S，
    一个全局哨兵（PS 挂了员工连点 5 次，是同一件事，压成一条）
  - push_ops_alert：运维告警，**按 (kind, title) 分开计时**，5 分钟窗口

为什么运维告警不能用一个全局哨兵：`nightly_job` 一次跑备份 → 镜像 → 磁盘三步，
三步都失败时是三条**互不相干**的告警。用全局哨兵时只有第一条能出去，后两条
连日志都没有——凌晨最该知道的"图没镜像"就这么没了。同理，日报未推送与备份失败
撞在同一分钟也不该互相吞。

出站统一走 `bot.notifier.send_text`（默认未接入任何通道，可注册替换）；
运维告警另有独立 webhook（`bot/ops_webhook.py`），与日报通道不同源，
通道故障时仍能报出去。函数内延迟 import 是为了让测试的 monkeypatch 生效。
"""

from __future__ import annotations

import json
import logging
import threading
import time

from server.app.timeutil import business_now

logger = logging.getLogger(__name__)


# 失败告警的最小间隔门控：PS 挂了员工连点 5 次就是 5 条失败记录，
# 不设限会把群刷爆。值取 Config.ALERT_MIN_INTERVAL_S，测试里可调。
#
# 哨兵必须是 -inf，不能是 0.0：time.monotonic() 的起点是开机（容器里是容器启动），
# 不是 Unix 纪元。用 0.0 时，机器/容器启动不足一个窗口（如 300s）内
# `now - 0.0 < interval` 恒成立，首条告警会被当成"间隔内的重复"静默丢弃——
# 而机器刚重启恰恰是最需要告警的时刻。
_ALERT_NEVER = float("-inf")

_alert_lock = threading.Lock()
_last_alert_at: float = _ALERT_NEVER


def reset_alert_throttle() -> None:
    """测试用：清空告警门控"""
    global _last_alert_at
    with _alert_lock:
        _last_alert_at = _ALERT_NEVER


def push_alert(content: str, min_interval_s: int | None = None) -> tuple[bool, str]:
    """录用失败即时告警：推到配置的通知通道。

    没配通道时静默跳过（本地开发/未接入推送时不该报错）；
    间隔内的重复告警被抑制——失败记录本身已落库，告警只是通知。
    """
    from server.app.config import Config

    from .notifier import config_problem, send_text

    global _last_alert_at
    interval = Config.ALERT_MIN_INTERVAL_S if min_interval_s is None else min_interval_s

    problem = config_problem(need_group=True)
    if problem:
        return False, f"{problem}，跳过告警"

    now = time.monotonic()
    with _alert_lock:
        if now - _last_alert_at < interval:
            return False, f"告警间隔小于 {interval}s，已抑制"

    # 发送成功后才占用节流窗口：失败也占窗口，会让"本次没发出去、300s 内同题
    # 却被告知已发过"发生，把真正的告警悄悄吃掉。
    ok, msg = send_text(content, description="失败告警")
    if ok:
        with _alert_lock:
            _last_alert_at = time.monotonic()
    return ok, msg


# ========== 运维告警 ==========

_ops_lock = threading.Lock()
# key = (kind, title) → 上次真正发出去的时刻。按主题分开计时，互不挤占。
_ops_last_sent: dict[tuple[str, str], float] = {}
# 被压掉了多少次，恢复发送时一并告知——"悄悄少了两条"比"多发一条"难查得多
_ops_suppressed: dict[tuple[str, str], int] = {}
OPS_ALERT_MIN_INTERVAL_S = 300
# 抑制计数上限：无界增长会随不同 (kind,title) 组合慢慢吃掉内存
_SUPPRESSED_MAX_KEYS = 256


def _prune_suppressed() -> None:
    """抑制计数只增不删会无界增长：超过上限就丢掉没有近期发送记录的键。"""
    if len(_ops_suppressed) <= _SUPPRESSED_MAX_KEYS:
        return
    for k in list(_ops_suppressed):
        if k not in _ops_last_sent:
            _ops_suppressed.pop(k, None)


def reset_ops_alert_throttle() -> None:
    """测试用：清空运维告警节流"""
    with _ops_lock:
        _ops_last_sent.clear()
        _ops_suppressed.clear()


def record_local_alert(kind: str, title: str, detail: str, state: str) -> None:
    """本地告警流水：`<DATA_DIR>/logs/ops-alerts.jsonl`。

    为什么群消息之外还要落一份：告警通道本身也可能挂——通道未配置、接口超时、
    群标识失效，这时"日报推不出去"这件事永远发不出群消息，最该知道的故障恰好静默。
    落一份本地文件，运维打开目录就能看到这几天到底报了些什么。
    """
    try:
        from server.app.config import DATA_DIR

        path = DATA_DIR / "logs" / "ops-alerts.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {
                "at": business_now().strftime("%Y-%m-%d %H:%M:%S"),
                "kind": kind,
                "title": title,
                "detail": detail[:500],
                "state": state,
            },
            ensure_ascii=False,
        )
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except (OSError, ValueError) as e:  # 记不下来也不能反过来把调用方搞崩
        logger.warning("本地告警流水写入失败: %s", e)


def push_ops_alert(title: str, detail: str = "", kind: str = "ops") -> tuple[bool, str]:
    """系统级问题告警。

    这些东西以前只写进日志：容器日志一轮转就消失，而"备份连续失败三天"
    "日报根本没推出去"恰恰是没人会主动去看的那类问题。宁可推一条群消息。

    kind 用来分组：同一个 kind + 同一句话才算重复。默认 "ops"，
    调用方按领域传（backup / mirror / disk / report / patrol）。
    """
    from server.app.config import Config

    from .notifier import UNCONFIGURED, config_problem, send_text
    from .ops_webhook import send_ops_webhook

    key = (kind, title)
    suppressed = 0

    if not Config.ALERT_ON_OPS_FAILURE:
        record_local_alert(kind, title, detail, "disabled")
        return False, "运维告警已关闭（ALERT_ON_OPS_FAILURE=0）"
    channel_problem = config_problem(need_group=True)
    # 独立 webhook 是另一条腿：默认通道没配/挂了也要能报出去
    webhook_url = (getattr(Config, "ALERT_WEBHOOK_URL", "") or "").strip()
    if channel_problem and not webhook_url:
        # 两条通道都没有时只记日志，不报错——本地开发不该因为这条炸掉
        logger.warning("运维告警未发送（%s）：%s｜%s", channel_problem, title, detail)
        record_local_alert(kind, title, detail, "unconfigured")
        return False, UNCONFIGURED

    now = time.monotonic()
    with _ops_lock:
        last = _ops_last_sent.get(key)
        if last is not None and now - last < OPS_ALERT_MIN_INTERVAL_S:
            _ops_suppressed[key] = _ops_suppressed.get(key, 0) + 1
            suppressed = _ops_suppressed[key]
        # 时间戳在发送成功后才打（见函数尾部）：失败不能占用节流窗口

    if suppressed:
        # 以前这里直接 return，连日志都没有：运维事后只能看到"少了两条"，
        # 无从判断是被节流了还是根本没触发
        logger.warning(
            "运维告警已抑制（%ds 窗口内同题第 %d 次）：[%s] %s｜%s",
            OPS_ALERT_MIN_INTERVAL_S,
            suppressed,
            kind,
            title,
            detail,
        )
        record_local_alert(kind, title, detail, f"suppressed#{suppressed}")
        return False, f"同类告警 {OPS_ALERT_MIN_INTERVAL_S}s 内已发过，本次已抑制（第 {suppressed} 次）"

    content = f"【系统告警】{title}\n{detail}\n时间：{business_now():%m-%d %H:%M}"
    ok_channel, msg_channel = False, f"通道未配置（{channel_problem}）"
    if not channel_problem:
        ok_channel, msg_channel = send_text(content, description="运维告警")
    ok_hook, msg_hook = False, "未配置 ALERT_WEBHOOK_URL"
    if webhook_url:
        # 独立通道：失败不影响默认通道的结果，反之亦然
        ok_hook, msg_hook = send_ops_webhook(kind, title, detail)

    ok = ok_channel or ok_hook
    if ok:
        parts = []
        if ok_channel:
            parts.append("通知通道")
        if ok_hook:
            parts.append("webhook")
        message = "推送成功（" + " + ".join(parts) + "）"
        record_local_alert(kind, title, detail, "sent")
        # 成功才占用节流窗口并清零抑制计数，顺带防抑制字典无界增长
        with _ops_lock:
            _ops_last_sent[key] = time.monotonic()
            _ops_suppressed.pop(key, None)
            _prune_suppressed()
    else:
        message = f"通道: {msg_channel}；webhook: {msg_hook}" if webhook_url else msg_channel
        record_local_alert(kind, title, detail, f"failed:{message}"[:120])
        # 没发成功不占窗口：下次还能立刻重试，不会被当成"已发过"抑制掉
    return ok, message
