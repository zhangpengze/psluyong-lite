"""用已接收的生成尝试分析重试。同一工作记录仍只贡献一条最终结果。"""
import re
from collections import defaultdict
from datetime import datetime, timezone

from ..db import db, iso_utc, utcnow
from ..models import GenerationAttempt as Attempt
from ..models import GenerationEvent, Record, STATUS_FAILED, STATUS_SUCCESS
from .journal_names import journal_column


def parse_attempt(form):
    key = form.get("attempt_key", "") or None
    version = form.get("template_version", "") or None
    if key and not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("任务标识无效")
    if version and not re.fullmatch("[0-9a-f]{64}", version):
        raise ValueError("模板版本标识无效")
    started = utcnow()
    if form.get("attempt_at"):
        try:
            stamp = datetime.fromisoformat(form["attempt_at"])
            if not stamp.tzinfo:
                raise ValueError()
            started = stamp.astimezone(timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError) as exc:
            raise ValueError("任务时间无效") from exc
    return dict(task_key=key, version=version, started=started)


def parse_job_key(form):
    """作品标识只用于归并重试，缺省兼容旧客户端。"""
    key = (form.get("job_key") or "").strip() or None
    if key and not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("作品标识无效")
    return key


def event_history(record_id):
    """详情使用与稳定性/筛选同一份去重后的尝试时间线。"""
    record = db.session.get(Record, record_id)
    if record is None:
        return []
    records, attempts = _history(record.work_date, record.work_date, record_id=record_id)
    if record_id not in records:
        return []
    return [
        dict(
            started=iso_utc(item["started"]),
            received=iso_utc(item.get("received")),
            status=item["status"],
            processing_ms=item.get("processing_ms") or 0,
            version=item.get("version"),
        )
        for item in sorted(
            attempts[record_id].values(),
            key=lambda value: (value["started"], value["status"]),
        )
    ]


def _event_status(outcome):
    if outcome == "succeeded":
        return STATUS_SUCCESS
    if outcome in ("faulted", "rejected"):
        return STATUS_FAILED
    # 取消和结果未知不是失败，不降低首次成功率。
    return None


def _history(start=None, end=None, template=None, *, record_id=None):
    """返回工作记录集合及去重后的尝试次序。

    成功仍由 GenerationAttempt 承载；新的失败、拒绝与成功结束事件由
    GenerationEvent 承载。两表按 task_key/event_id 去重，并通过 job_key
    把同作品此前或稍后到达的失败事件归到最终成功记录。
    """
    query = db.session.query(
        Attempt.record_id, Attempt.id, Attempt.task_key, Attempt.started, Attempt.received,
        Attempt.status, Attempt.version, Attempt.processing_ms, Record.work_date, Record.status,
        Record.employee_name, Attempt.job_key,
    ).join(Record, Record.id == Attempt.record_id).filter(
        Record.status == STATUS_SUCCESS,
    )
    if record_id is not None:
        query = query.filter(Record.id == record_id)
    else:
        query = query.filter(Record.is_deleted.is_(False))
    if start is not None and record_id is None:
        query = query.filter(Record.work_date.between(start, end))
    if template and record_id is None:
        query = query.filter(journal_column() == template)

    records = {}
    attempts = defaultdict(dict)
    task_records = {}
    for (rid, aid, task_key, started, received, status, version, processing_ms,
         day, final, employee, job_key) in query.order_by(
        Attempt.started, Attempt.id
    ):
        records.setdefault(rid, dict(
            first=status, final=final, day=day, employee=employee, count=0, jobs=set(),
        ))
        identity = ("task", task_key) if task_key else ("attempt", aid)
        attempts[rid][identity] = dict(
            started=started, received=received, status=status, version=version,
            processing_ms=processing_ms,
        )
        if task_key:
            task_records[task_key] = rid
        if job_key:
            # 成功尝试本身就是“该作品已归到这条投稿”的可靠事实。不能只等
            # 成功诊断事件；它可能因断网或旧版本没有上报。
            records[rid]["jobs"].add(job_key)

    if records:
        direct = GenerationEvent.query.filter(db.or_(
            GenerationEvent.record_id.in_(records),
            GenerationEvent.event_id.in_(task_records),
        )).all()
        job_records = defaultdict(set)
        for rid, row in records.items():
            for job_key in row.get("jobs", ()):
                job_records[job_key].add(rid)
        for event in direct:
            rid = event.record_id if event.record_id in records else task_records.get(event.event_id)
            status = _event_status(event.outcome)
            if rid is None or status is None:
                continue
            if event.employee_name and event.employee_name != records[rid]["employee"]:
                continue
            identity = ("task", event.event_id)
            attempts[rid][identity] = {
                **attempts[rid].get(identity, {}),
                "started": event.started_at, "received": event.received_at,
                "status": status, "version": event.template_version or None,
                "processing_ms": event.duration_ms,
            }
            if event.job_key:
                job_records[event.job_key].add(rid)

        if job_records:
            for event in GenerationEvent.query.filter(
                GenerationEvent.job_key.in_(job_records)
            ).all():
                status = _event_status(event.outcome)
                choices = job_records.get(event.job_key, set())
                if event.record_id in records:
                    rid = event.record_id
                elif len(choices) == 1:
                    rid = next(iter(choices))
                else:
                    continue
                if status is None or (
                    event.employee_name and event.employee_name != records[rid]["employee"]
                ):
                    continue
                identity = ("task", event.event_id)
                attempts[rid][identity] = {
                    **attempts[rid].get(identity, {}),
                    "started": event.started_at, "received": event.received_at,
                    "status": status, "version": event.template_version or None,
                    "processing_ms": event.duration_ms,
                }

    for rid, row in records.items():
        row["count"] = len(attempts[rid])
        ordered = sorted(
            attempts[rid].values(), key=lambda item: (item["started"], item["status"])
        )
        if ordered:
            row["first"] = ordered[0]["status"]
    return records, attempts


def recovered_record(start=None, end=None):
    """与稳定性汇总共用尝试历史，供“本期重试后成功”明细筛选。"""
    records, _attempts = _history(start, end)
    ids = [
        rid for rid, row in records.items()
        if row["first"] == STATUS_FAILED and row["final"] == STATUS_SUCCESS
    ]
    return Record.id.in_(ids)


def stability(start, end, template=None):
    records, attempts = _history(start, end, template)

    versions = defaultdict(lambda: dict(attempts=0, failed=0))
    for rid, row in records.items():
        day = row["day"]
        for attempt in attempts[rid].values():
            status = attempt["status"]
            version = attempt["version"]
            if template:
                v = versions[version or "未知"]
                v["first"] = min(v.get("first", day), day)
                v["last"] = max(v.get("last", day), day)
                v["attempts"] += 1
                v["failed"] += int(status != STATUS_SUCCESS)
    n = len(records)
    first = sum(row["first"] == STATUS_SUCCESS for row in records.values())
    result = dict(covered=n, first_success=first, first_rate=round(first * 100 / n, 1) if n else None,
                  retries=sum(row["count"]-1 for row in records.values()),
                  recovered=sum(row["first"] != STATUS_SUCCESS and row["final"] == STATUS_SUCCESS
                                for row in records.values()),
                  unresolved=sum(row["final"] != STATUS_SUCCESS for row in records.values()),
                  technical=True)
    if template:
        for v in versions.values():
            total = v["attempts"]
            success = total - v["failed"]
            v["success"] = success
            v["rate"] = round(success * 100 / total, 1) if total else None
            v["low_sample"] = total < 5
        result["versions"] = dict(versions)
        monthly = defaultdict(lambda: dict(count=0, first=0, final=0))
        for row in records.values():
            m = monthly[str(row["day"])[:7]]
            m["count"] += 1
            m["first"] += int(row["first"] == STATUS_SUCCESS)
            m["final"] += int(row["final"] == STATUS_SUCCESS)
        result["months"] = sorted(monthly.items())
    return result


def replayed_record(attempt):
    key = attempt.get("task_key")
    if key:
        seen = Attempt.query.filter_by(task_key=key).first()
        if seen:
            return db.session.get(Record, seen.record_id)
    return None
