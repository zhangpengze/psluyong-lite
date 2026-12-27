"""审计日志写入

一条原则：审计失败不能拖垮业务。记日志本身出错时只打 warning，
绝不让"删除记录"因为"写日志失败"而 500。
"""

from __future__ import annotations

import logging

from flask import g, request

from .auth import current_user
from .db import db

logger = logging.getLogger(__name__)

# 动作名 → 中文名（页面展示与筛选用同一份表，避免两处各写一遍）
ACTION_LABELS = {
    "account_create": "新建后台账号",
    "account_role": "调整账号角色",
    "account_status": "调整账号状态",
    "account_password": "修改账号密码",
    "client_setup": "修改客户端接入信息",
    "sync_device": "调整设备状态",
    "partner_follow": "处理代理提醒",
    "partner_profile": "修改代理档案",
    "journal_create": "新增期刊",
    "journal_rename": "期刊改名",
    "journal_alias": "归并期刊名称",
    "partner_create": "新增合作代理",
    "partner_rename": "合作代理改名",
    "partner_alias": "归并合作代理名称",
    "export_excel": "导出 Excel",
    "merge_partner": "合并代理统计",
    "split_partner": "解除代理合并统计",
    "delete_record": "删除记录",
    "restore_record": "恢复记录",
    "export_csv": "导出 CSV",
    "run_report": "生成日报",
    "archive_report": "存档周期报表",
    "archive_year": "执行年度归档",
    "verify_archive": "校验年度归档",
    "generation_issue_status": "更新生成异常状态",
    "login": "登录成功",
    "login_failed": "登录失败",
    "login_blocked": "登录请求过于频繁，已暂时限制",
}


def actor_name() -> str:
    """当前操作者：会话用户优先，其次 API Key 调用"""
    user = current_user()
    if user is not None:
        return user.username
    if getattr(g, "auth_via", None) == "api_key":
        return "api_key"
    return "-"


def log_action(
    action: str,
    target: str = "",
    detail: str = "",
    actor: str | None = None,
    commit: bool = True,
) -> None:
    """写一条审计流水。

    actor 显式传入的场景：登录成功那一刻 session 刚建立、g.user 还缓存着
    登录前的 None，自动识别会记成 "-"，所以登录相关调用必须自己带上用户名。
    """
    from .models import AuditLog

    # 后台线程（如定时任务）没有请求上下文，request.remote_addr
    # 会抛 RuntimeError——此时 ip 记 None，别让整条审计因此丢掉
    try:
        ip = (request.remote_addr or "")[:64] or None
    except RuntimeError:
        ip = None

    try:
        entry = AuditLog(
            actor=(actor or actor_name())[:64],
            action=action[:32],
            target=(target or "")[:100] or None,
            detail=(detail or "")[:500] or None,
            ip=ip,
        )
        db.session.add(entry)
        if commit:
            db.session.commit()
    except Exception as e:  # noqa: BLE001 - 审计不能成为业务的单点故障
        logger.warning("审计日志写入失败 action=%s target=%s: %s", action, target, e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass
