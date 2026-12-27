"""生成运行事件接收与问题归并。

这里只记录"软件怎么跑"的事实，不创建投稿成果。成功图片由 records 接口
事务落库；失败、取消和结果未知走这里，避免业务统计被运行故障污染。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

from sqlalchemy import select

from ..db import db, utcnow
from ..models import GenerationEvent, GenerationIssue, Record

logger = logging.getLogger(__name__)

EVENT_ID_RE = re.compile(r"[0-9a-f]{32}")
CODE_RE = re.compile(r"[A-Z][A-Z0-9_.-]{1,63}")
OUTCOMES = frozenset({"succeeded", "cancelled", "faulted", "interrupted", "rejected"})
PHASES = frozenset({
    "input", "prepare", "connect", "open", "replace", "render",
    "export", "verify", "save", "deliver", "upload", "unknown",
})
MAX_DETAIL = 4000

# 展示用中文标签：页面筛选下拉一直是中文，表格却直接渲染英文枚举，
# 同一页两套说法，主管看到 faulted / rejected 得自己猜。口径与筛选一致，
# 原始值仍保留在 title 里供排查对照。
OUTCOME_LABELS = {
    "succeeded": "成功",
    "cancelled": "已取消",
    "faulted": "失败",
    "interrupted": "结果未知",
    "rejected": "已拒绝",
}
PHASE_LABELS = {
    "input": "校验输入",
    "prepare": "准备环境",
    "connect": "连接 Photoshop",
    "open": "打开模板",
    "replace": "替换文字",
    "render": "渲染",
    "export": "导出成品",
    "verify": "校验成品",
    "save": "保存文件",
    "deliver": "交付成品",
    "upload": "上传服务器",
    "unknown": "未知阶段",
}


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _time(value) -> datetime:
    if isinstance(value, str) and value:
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo:
                stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
            return min(max(stamp, utcnow().replace(year=2000)), utcnow())
        except (ValueError, OverflowError):
            pass
    return utcnow()


def _duration(value) -> int:
    """只接受有限范围内的整数毫秒；坏值按 0 记录，避免诊断本身报异常。"""
    if isinstance(value, bool):
        return 0
    try:
        number = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    return number if 0 <= number <= 2_147_483_647 else 0


def parse_event(payload: dict) -> dict:
    """只接收白名单字段，拒绝任意大对象和不可识别状态。"""
    if not isinstance(payload, dict):
        raise ValueError("诊断数据格式错误")
    event_id = _text(payload.get("event_id"), 40).lower()
    if not EVENT_ID_RE.fullmatch(event_id):
        raise ValueError("event_id 无效")
    outcome = _text(payload.get("outcome"), 20)
    if outcome not in OUTCOMES:
        raise ValueError("生成结果类型无效")
    phase = _text(payload.get("phase"), 32) or "unknown"
    if phase not in PHASES:
        phase = "unknown"
    code = _text(payload.get("error_code"), 64) or "UNKNOWN"
    if not CODE_RE.fullmatch(code):
        code = "UNKNOWN"
    job_key = _text(payload.get("job_key"), 64)
    if job_key and not re.fullmatch(r"[0-9a-f]{64}", job_key):
        # 置空会让这条事件退出「重试后恢复」的按作品分组（recovery_summary
        # 只统计非空 job_key），必须留痕，否则漏计无从追查。
        logger.warning(
            "job_key 非 64 位十六进制已置空 event_id=%s got_len=%s", event_id, len(job_key)
        )
        job_key = ""
    detail = payload.get("detail")
    if detail is not None:
        try:
            detail = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))[:MAX_DETAIL]
        except (TypeError, ValueError):
            detail = ""
    return {
        "event_id": event_id,
        "task_id": _text(payload.get("task_id"), 64),
        "job_key": job_key,
        "employee_name": _text(payload.get("employee_name"), 100),
        "machine": _text(payload.get("machine"), 100),
        "outcome": outcome,
        "phase": phase,
        "error_code": code,
        "message": _text(payload.get("message"), 500),
        "detail": detail or None,
        "client_version": _text(payload.get("client_version"), 64),
        "sidecar_version": _text(payload.get("sidecar_version"), 64),
        "ps_version": _text(payload.get("ps_version"), 64),
        "template_name": _text(payload.get("template_name"), 200),
        "journal_name": _text(payload.get("journal_name"), 200),
        "partner_name": _text(payload.get("partner_name"), 100),
        "template_version": _text(payload.get("template_version"), 64),
        "duration_ms": _duration(payload.get("duration_ms")),
        "retryable": bool(payload.get("retryable")),
        "uncertain": bool(payload.get("uncertain")),
        "started_at": _time(payload.get("started_at")),
    }


def _issue_key(event: dict) -> str:
    # 同类问题按错误码与阶段归并；不同客户端版本共用一个问题，
    # 版本差异由事件明细追踪，后续验证修复时再按版本聚合。
    return f"{event['error_code']}:{event['phase']}"[:160]


def record_event(payload: dict) -> tuple[dict, bool]:
    """幂等写入一条运行事件并更新问题计数。

    返回值第二个元素表示是否新建。重复的 event_id 直接返回现有记录，
    保证网络重试不会让异常次数翻倍。
    """
    event = parse_event(payload)
    event["issue_key"] = _issue_key(event) if event["outcome"] in ("faulted", "interrupted", "rejected") else None
    record_id = payload.get("record_id")
    linked_record = db.session.get(Record, record_id) if type(record_id) is int and record_id > 0 else None
    # 诊断记录可以不带员工（旧客户端），但只要双方都有身份就必须一致。
    # 否则错误/错号的 record_id 会把别人的投稿挂到本次事件下。
    if linked_record is not None and event["employee_name"] and (
        linked_record.employee_name != event["employee_name"]
    ):
        linked_record = None
    event["record_id"] = linked_record.id if linked_record is not None else None
    if event["record_id"] is None and event["job_key"] and event["employee_name"]:
        # 较早的一次失败可能晚于成功上传才补到。若同员工、同作品的其它
        # 事件已关联唯一投稿，沿用它；多个候选时不猜。
        linked = {
            row.record_id for row in GenerationEvent.query.filter(
                GenerationEvent.job_key == event["job_key"],
                GenerationEvent.employee_name == event["employee_name"],
                GenerationEvent.record_id.isnot(None),
            )
        }
        if len(linked) == 1:
            event["record_id"] = next(iter(linked))
    if event["record_id"] is None and event["job_key"] and event["employee_name"]:
        # 成功投稿本身会保存 job_key，因此迟到的失败事件即使从未收到
        # “成功”诊断事件，也能归到唯一投稿；多个候选时仍不猜。
        from ..models import GenerationAttempt

        linked = {
            row_id for row_id, in db.session.query(GenerationAttempt.record_id)
            .join(Record, Record.id == GenerationAttempt.record_id)
            .filter(
                GenerationAttempt.job_key == event["job_key"],
                Record.employee_name == event["employee_name"],
            )
            .distinct()
        }
        if len(linked) == 1:
            event["record_id"] = next(iter(linked))
    seen = GenerationEvent.query.filter_by(event_id=event["event_id"]).first()
    if seen:
        # 首次送达可能早于成功投稿出记录编号，稍后重送时补上关联。
        # 只填空缺，不覆盖已有编号；业务内容仍以第一次事件为准。
        same_owner = (
            not seen.employee_name
            or not event["employee_name"]
            or seen.employee_name == event["employee_name"]
        )
        if seen.record_id is None and event["record_id"] is not None and same_owner:
            seen.record_id = event["record_id"]
            db.session.commit()
        return seen.to_dict(), False
    row = GenerationEvent(**event)
    db.session.add(row)
    try:
        db.session.flush()
        if event["issue_key"]:
            issue = GenerationIssue.query.filter_by(issue_key=event["issue_key"]).first()
            if issue:
                is_latest = event["started_at"] >= issue.last_seen
                issue.first_seen = min(issue.first_seen, event["started_at"])
                issue.last_seen = max(issue.last_seen, event["started_at"])
                issue.occurrences += 1
                # 迟到补传的旧事件不能覆盖最近一次同类问题的说明。
                if is_latest and event["message"]:
                    issue.message = event["message"]
                # 标成“已修复待验证”的同类问题再次发生，不能继续显示
                # 为已修复；重新回到待分析，提示验证失败。
                if issue.status == "fixed" and is_latest:
                    issue.status = "open"
            else:
                db.session.add(GenerationIssue(
                    issue_key=event["issue_key"], error_code=event["error_code"],
                    phase=event["phase"], message=event["message"],
                    first_seen=event["started_at"], last_seen=event["started_at"], occurrences=1,
                ))
        db.session.commit()
    except Exception:
        db.session.rollback()
        row = GenerationEvent.query.filter_by(event_id=event["event_id"]).first()
        if row:
            return row.to_dict(), False
        raise
    return row.to_dict(), True


def list_events(limit: int = 100, offset: int = 0, *, datetimes: bool = False,
                outcome: str = "", code: str = "") -> list[dict]:
    query = GenerationEvent.query
    if outcome in OUTCOMES:
        query = query.filter(GenerationEvent.outcome == outcome)
    if code:
        query = query.filter(GenerationEvent.error_code == code)
    rows = query.order_by(GenerationEvent.started_at.desc(), GenerationEvent.id.desc()).offset(offset).limit(min(limit, 200)).all()
    return [row.to_dict(datetimes=datetimes) for row in rows]


def list_issues(limit: int = 50, *, datetimes: bool = False,
                code: str = "", outcome: str = "") -> list[dict]:
    query = GenerationIssue.query
    if code:
        query = query.filter(GenerationIssue.error_code == code)
    if outcome in OUTCOMES:
        # 问题分组没有 outcome 列；它的事实来源是事件，所以按"该问题在
        # 这个结果下出现过"来筛，KPI 与事件表才不会给出两套范围。
        seen = (
            select(GenerationEvent.issue_key)
            .where(
                GenerationEvent.outcome == outcome,
                GenerationEvent.issue_key.isnot(None),
                GenerationEvent.issue_key != "",
            )
        )
        query = query.filter(GenerationIssue.issue_key.in_(seen))
    rows = query.order_by(GenerationIssue.last_seen.desc()).limit(min(limit, 200)).all()
    return [row.to_dict(datetimes=datetimes) for row in rows]


ISSUE_STATUSES = frozenset({"open", "triaged", "fixed", "ignored"})


def set_issue_status(issue_key: str, status: str) -> bool:
    if status not in ISSUE_STATUSES:
        raise ValueError("问题状态无效")
    issue = db.session.get(GenerationIssue, issue_key)
    if not issue:
        return False
    issue.status = status
    db.session.commit()
    return True


def recovery_summary(*, code: str = "", outcome: str = "") -> dict:
    """按同一作品 job_key 判断：先异常、后成功算已恢复。

    只在有 job_key 的事件里判断；旧记录没有此标识时不猜测，避免把同名稿件误合并。

    筛选只决定"统计哪些任务"，命中的任务仍按它的完整事件历史判定恢复与否：
    按错误码筛选时成功那次的错误码为空，若直接筛事件会把已恢复误判成未恢复。
    """
    base = GenerationEvent.query.filter(GenerationEvent.job_key != "")
    wanted = None
    if code or outcome in OUTCOMES:
        probe = base
        if code:
            probe = probe.filter(GenerationEvent.error_code == code)
        if outcome in OUTCOMES:
            probe = probe.filter(GenerationEvent.outcome == outcome)
        wanted = {
            (row.employee_name, row.machine, row.job_key) for row in probe.all()
        }
    events = base.order_by(GenerationEvent.started_at, GenerationEvent.id).all()
    grouped = {}
    for event in events:
        # job_key 只标识同一员工的本机作品。不同员工或设备即使生成算法
        # 意外碰撞同一串，也不能被拼成一个恢复故事。
        key = (event.employee_name, event.machine, event.job_key)
        if wanted is not None and key not in wanted:
            continue
        grouped.setdefault(key, []).append(event)
    recovered = unresolved = 0
    for rows in grouped.values():
        last = rows[-1].outcome
        if any(row.outcome in ("faulted", "interrupted", "rejected") for row in rows):
            if last == "succeeded":
                recovered += 1
            elif last in ("faulted", "interrupted", "rejected"):
                unresolved += 1
    return {"jobs": len(grouped), "recovered": recovered, "unresolved": unresolved}
