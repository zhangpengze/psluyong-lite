"""独立的运维告警 webhook（不经过日报默认通道）。

为什么单独出一条通道：通道未配置、凭证失效、出口 IP 被拦——这些故障发生时，
**告警本身也发不出去**，运维只能等员工反馈。
所以运维告警额外 POST 到一个与日报不同源的 HTTP 端点（企业微信/飞书/钉钉
群机器人或自建网关），只要网络通就能收到。

配置（`.env`）：
  ALERT_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/xxxx
  ALERT_WEBHOOK_TYPE=feishu   # generic / feishu / wecom / dingtalk

约束：
  - 失败只记日志，不抛异常、不重试太久（2 次，2s/5s 退避）——凌晨的备份任务
    不能被告警通道拖住；
  - 不复用日报通道的任何配置或凭证，两条腿互不影响；
  - 端点由用户提供，是否加密（https）由用户确认，这里不假设。
"""

from __future__ import annotations

import logging
import time

from server.app.timeutil import business_now

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_S = 8
WEBHOOK_ATTEMPTS = 2
WEBHOOK_BACKOFF_S = (2, 5)


def _text(title: str, detail: str) -> str:
    return f"【系统告警】{title}\n{detail}\n时间：{business_now():%Y-%m-%d %H:%M}\n来源：psluyong-lite"


def build_payload(kind: str, title: str, detail: str, hook_type: str) -> dict:
    """按群机器人类型拼 body。未知类型按 generic 处理。"""
    text = _text(title, detail)
    if hook_type == "feishu":
        return {"msg_type": "text", "content": {"text": text}}
    if hook_type in ("wecom", "dingtalk"):
        return {"msgtype": "text", "text": {"content": text}}
    return {
        "source": "psluyong-lite",
        "kind": kind,
        "title": title,
        "detail": detail,
        "text": text,
        "at": business_now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def send_ops_webhook(kind: str, title: str, detail: str = "") -> tuple[bool, str]:
    """把运维告警 POST 到 ALERT_WEBHOOK_URL。未配置返回 (False, "未配置...")。"""
    from server.app.config import Config

    url = (getattr(Config, "ALERT_WEBHOOK_URL", "") or "").strip()
    if not url:
        return False, "未配置 ALERT_WEBHOOK_URL"
    if not url.lower().startswith(("http://", "https://")):
        return False, "ALERT_WEBHOOK_URL 必须以 http:// 或 https:// 开头（已跳过）"

    hook_type = (getattr(Config, "ALERT_WEBHOOK_TYPE", "generic") or "generic").strip().lower()
    payload = build_payload(kind, title, detail, hook_type)

    import requests

    last = "未知错误"
    for attempt in range(1, WEBHOOK_ATTEMPTS + 1):
        try:
            resp = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_S)
        except requests.RequestException as e:
            last = f"请求异常: {e}"
        else:
            status = int(getattr(resp, "status_code", 0) or 0)
            if 200 <= status < 300:
                logger.info("运维告警 webhook 发送成功（%s）", hook_type)
                return True, "webhook 推送成功"
            last = f"HTTP {status}: {str(getattr(resp, 'text', '') or '')[:160]}"
            # 4xx 是配置/权限问题，重试没有意义
            if 400 <= status < 500:
                break

        if attempt < WEBHOOK_ATTEMPTS:
            wait = WEBHOOK_BACKOFF_S[min(attempt - 1, len(WEBHOOK_BACKOFF_S) - 1)]
            time.sleep(wait)

    logger.error("运维告警 webhook 失败: %s", last)
    return False, f"webhook 推送失败: {last}"


__all__ = ["build_payload", "send_ops_webhook"]
