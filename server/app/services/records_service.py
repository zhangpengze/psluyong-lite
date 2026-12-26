"""录用记录的统一筛选、判重、写入与重试回填。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from sqlalchemy import func, text

from sqlalchemy.exc import IntegrityError

from ..db import db
from ..models import STATUS_SUCCESS, ArchiveItem, GenerationAttempt, GenerationEvent, Record
from ..search import LIKE_ESCAPE, like_contains
from ..storage import delete_image, save_image
from ..timeutil import business_today
from . import attempts
from .directories import journal_ref, partner_ref
from .journal_names import journal_column
from .partner_names import canonical_name, partner_column



def parse_date(value: str | None, default: date) -> date:
    if value is None or not str(value).strip():
        return default
    try:
        raw = str(value).strip()
        parsed = datetime.strptime(raw, "%Y-%m-%d").date()
        return parsed if parsed.isoformat() == raw else default
    except ValueError:
        return default


def resolve_range(start_raw: str | None, end_raw: str | None, days_back: int = 6) -> tuple[date, date]:
    """把 API 查询起止解析成 (start, end)；缺省近 N 天，反区间自动对调。"""
    today = business_today()
    start = parse_date(start_raw, today - timedelta(days=days_back))
    end = parse_date(end_raw, today)
    if start > end:
        start, end = end, start
    return start, end


def resolve_range_strict(start_raw: str | None, end_raw: str | None, days_back: int = 6) -> tuple[date, date]:
    """API 列表/导出用：显式传入却无法解析的日期直接报错，不静默换成默认区间。

    主管把 end 填成 2026-02-30 时，旧行为悄悄按“今天”查询并返回一份
    看起来正确的数据，对账永远发现不了区间错了。空值仍走默认；反区间
    沿用自动对调（与既有 API 契约一致）。
    """
    for label, raw in (("start", start_raw), ("end", end_raw)):
        if raw is not None and str(raw).strip():
            text = str(raw).strip()
            try:
                parsed = datetime.strptime(text, "%Y-%m-%d").date()
            except ValueError:
                parsed = None
            if parsed is None or parsed.isoformat() != text:
                raise ValueError(f"{label} 日期无效，请使用 YYYY-MM-DD 格式")
    return resolve_range(start_raw, end_raw, days_back)


def build_filtered_query(
    start: date,
    end: date,
    *,
    employee: str = "",
    partner: str = "",
    unassigned: bool = False,
    journal_name: str = "",
    template_id: str = "",
    journal_time: str = "",
    missing_template: bool = False,
    failure_group: str = "",
    recovered: bool = False,
    record_id: int | None = None,
    status: str = "",
    keyword: str = "",
    overview_q: str = "",
):
    """按参数构造记录查询（列表 / 导出 / 后台页共用同一套筛选语义）。

    返回 (query, params)：params 只回显当前生效的筛选值（start/end 必有），
    供导出拼文件名与审计明细用。
    """
    # records 是投稿成果表：任何历史失败/未知行都不能进入业务查询。
    # 生成诊断在 GenerationEvent 中，二者不共享统计。
    query = Record.query.filter(Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS)
    query = query.filter(Record.work_date >= start, Record.work_date <= end)
    params: dict = {"start": start, "end": end}

    if employee := (employee or "").strip():
        query = query.filter(Record.employee_name == employee)
        params["employee"] = employee
    if partner := (partner or "").strip():
        partner = canonical_name(partner)
        query = query.filter(partner_column() == partner)
        params["partner"] = partner
    elif unassigned:
        query = query.filter(db.or_(partner_column().is_(None), partner_column() == ""))
        params["unassigned"] = "1"
    if journal_name := (journal_name or "").strip():
        query = query.filter(journal_column() == journal_name)
        params["journal_name"] = journal_name
    if template_id := (template_id or "").strip():
        query = query.filter(Record.template_id == template_id)
        params["template_id"] = template_id
    if missing_template:
        query = query.filter(db.or_(journal_column() == "", journal_column().is_(None)))
        params["missing_template"] = "1"
    if journal_time := journal_time.strip():
        query = query.filter(Record.template_name == journal_time)
        params["journal_time"] = journal_time
    # 失败不再是 records 的状态；保留参数只避免旧链接报错，不再用它做
    # 任何“假装能筛失败记录”的查询。
    if recovered:
        query = query.filter(attempts.recovered_record(start, end))
        params["recovered"] = "1"
    if record_id:
        query = query.filter(Record.id == record_id)
        params["record_id"] = record_id
    if status := (status or "").strip():
        query = query.filter(Record.status == status)
        params["status"] = status
    if overview_q := overview_q.strip():
        # 首页只匹配合并后的代理或期刊。对去重后的名称做相同的 Unicode 折叠，
        # 避免普通记录关键词额外命中作者、标题、员工、旧别名或把 % 当成通配符。
        name = db.func.coalesce(partner_column(), "")
        title = db.func.coalesce(journal_column(), "")
        needle = overview_q.casefold()
        partners, journals = set(), set()
        for p, t in query.with_entities(name, title).distinct():
            if needle in (p or "未填合作代理").casefold():
                partners.add(p)
            if needle in (t or "未填期刊").casefold():
                journals.add(t)
        query = query.filter(db.or_(name.in_(partners), title.in_(journals)))
        params["overview_q"] = overview_q
    if keyword := (keyword or "").strip():
        # 必须走 like_contains + escape：直接 f"%{keyword}%" 会让 SQLite 把
        # 关键词里的 % 和 _ 当通配符，主管搜「50%」等于把全表捞出来当搜索结果
        like = like_contains(keyword)
        query = query.filter(
            db.or_(
                Record.author.like(like, escape=LIKE_ESCAPE),
                Record.title.like(like, escape=LIKE_ESCAPE),
                partner_column().like(like, escape=LIKE_ESCAPE),
                journal_column().like(like, escape=LIKE_ESCAPE),
                Record.template_name.like(like, escape=LIKE_ESCAPE),
                # 员工名也要能搜：API 侧一直支持，后台页面原来漏了，
                # 同一个词在两边给出不同结果会让人怀疑数据
                Record.employee_name.like(like, escape=LIKE_ESCAPE),
            )
        )
        params["q"] = keyword

    return query, params


_FACET_COLUMNS = {
    "employees": Record.employee_name,
    "partners": partner_column(),
    "journals": journal_column(),
    # “期刊时间”是投稿时保存的 PSD 名称，和稳定的所属期刊是两个维度。
    "templates": Record.template_name,
}


def facet_values(*names: str, scope=None) -> dict[str, list[str]]:
    """筛选下拉的可选值（只取未删除记录里出现过的）。不传 names = 三组全取。"""
    result = {}
    for name in names or tuple(_FACET_COLUMNS):
        column = _FACET_COLUMNS[name]
        base = scope.with_entities(column) if scope is not None else db.session.query(column)
        rows = (
            base
            .filter(
                Record.is_deleted.is_(False),
                Record.status == STATUS_SUCCESS,
                column.isnot(None),
                column != "",
            )
            .distinct()
            .order_by(column)
            .all()
        )
        result[name] = [r[0] for r in rows]
    return result


class DuplicateRecord(Exception):
    """同一成功记录已存在（先查挡并发前的重复提交）"""

    def __init__(self, record: Record):
        super().__init__("该工作日已为同一合作代理在该所属期刊和期刊时间录入相同作者和标题，请勿重复提交")
        self.record = record
        self.same_attempt = False


class ConcurrentDuplicate(Exception):
    """并发下先查失效，由部分唯一索引兜底拦下"""

    def __init__(self, *, same_attempt: bool | None = None):
        super().__init__("记录已存在（并发提交）")
        # False 表示幂等键指向已有记录，但本次字段与之不一致；None 是真正
        # 无法确认缘由的数据库并发冲突。
        self.same_attempt = same_attempt


class RestoreConflict(Exception):
    """恢复会撞上部分唯一索引，消息直接给用户看"""


def _next_record_id() -> int:
    """为 SQLite 显式分配一个从未被投稿或归档使用过的编号。

    旧库的 ``id INTEGER PRIMARY KEY`` 在删掉最大行后会复用编号；仅靠新库的
    AUTOINCREMENT 无法修复既有数据库。归档条目独立于 records 长期存在，
    因此新编号还必须避开 ArchiveItem 已记录的编号。
    """
    highest_record = db.session.query(func.max(Record.id)).scalar() or 0
    highest_archive = db.session.query(func.max(ArchiveItem.record_id)).scalar() or 0
    highest_sequence = 0
    if db.engine.dialect.name == "sqlite":
        try:
            highest_sequence = int(db.session.execute(
                text("SELECT seq FROM sqlite_sequence WHERE name = 'records'")
            ).scalar() or 0)
        except Exception:  # noqa: BLE001 - 旧库可能没有 sqlite_sequence
            highest_sequence = 0
    return max(highest_record, highest_archive, highest_sequence) + 1


def find_duplicate(work_date: date, employee_name: str, template_name: str, author: str, title: str,
                   partner_name: str, journal_id: int | None = None, *,
                   journal_name: str | None = None) -> Record | None:
    """去重：同一天 + 同一员工 + 同一所属期刊 + 同一期刊时间 + 同一代理 + 同作者 + 同标题。

    只跟**成功**记录比：失败记录也要留档，但拿它挡重试会让员工修好 PS 后
    再也录不进这一篇（只能改标题造假），这是必修的洞。
    """
    query = Record.query.filter_by(
        work_date=work_date,
        employee_name=employee_name,
        template_name=template_name,
        partner_name=partner_name,
        author=author,
        title=title,
        status=STATUS_SUCCESS,
        is_deleted=False,
    )
    if journal_id is not None:
        query = query.filter(Record.journal_id == journal_id)
    else:
        # SQLite 唯一索引把多个 NULL 视为互不相同。旧库若仍有无法归属的
        # 期刊文本，单靠 journal_id IS NULL 会让并发提交绕过应用判重；
        # 同文本的空实体记录仍必须视为重复。
        query = query.filter(
            Record.journal_id.is_(None),
            Record.journal_name == (journal_name or template_name),
        )
    return query.first()


def create_record(
    *,
    work_date: date,
    employee_name: str,
    template_id: str | None,
    template_name: str,
    journal_name: str,
    partner_name: str,
    author: str,
    title: str,
    status: str,
    error_message: str | None,
    client_machine: str | None,
    ps_version: str | None,
    processing_ms: int,
    warnings: list,
    generated_at: datetime | None = None,
    attempt=None,
    job_key: str | None = None,
    upload,  # werkzeug FileStorage | None：路由从请求文件里取出后传入，服务层只读它
) -> Record:
    """判重 → 存图 → 落成功投稿。抛 DuplicateRecord / ConcurrentDuplicate /
    ImageValidationError（storage 层），由路由层映射为 409 / 400。"""
    if status != STATUS_SUCCESS:
        raise ValueError("投稿成果接口只接收成功记录；生成异常应写入诊断事件")
    if db.engine.dialect.name == "sqlite":
        db.session.execute(db.update(Record).where(db.false()).values(status=status))
    attempt = attempt or {}
    journal = journal_ref(journal_name)
    journal_id = journal.id if journal else None
    seen = attempts.replayed_record(attempt)
    if seen:
        if (seen.work_date, seen.employee_name, seen.journal_id, seen.template_name, seen.author,
            seen.title, seen.partner_name) == (
            work_date, employee_name, journal_id, template_name, author, title, partner_name
        ):
            duplicate = DuplicateRecord(seen)
            duplicate.same_attempt = True
            raise duplicate
        raise ConcurrentDuplicate(same_attempt=False)
    partner = partner_ref(partner_name)
    # 判重身份必须与数据库部分唯一索引完全一致：使用员工提交时的模板名
    # 和代理名。稳定实体用于统计归并，不能拿来做业务去重——否则同一期刊
    # 下两个真实 PSD 模板会被误判为重复，合并别名也会改变历史记录身份。
    existing = find_duplicate(
        work_date, employee_name, template_name, author, title, partner_name,
        journal_id=journal_id, journal_name=journal_name,
    )
    if existing is not None:
        # 新任务与历史成果同业务键：这是可解释的业务重复，返回已有记录
        # 供客户端提示；它不同于“同一个 task_key 却提交了不同内容”。
        raise DuplicateRecord(existing)
    image_path = thumb_path = image_filename = ""
    if upload and upload.filename:
        image_path, thumb_path, image_filename = save_image(upload, work_date)

    record = Record()
    if db.engine.dialect.name == "sqlite":
        # 前面的空 UPDATE 已取得 SQLite 写锁；在这里显式编号，避免并发进程
        # 在删除最大记录后拿到同一个会与历史归档冲突的 ID。
        record.id = _next_record_id()

    record.work_date = work_date
    record.generated_at = generated_at
    record.employee_name = employee_name
    record.journal_id = journal_id
    record.partner_id = partner.id if partner else None
    record.template_id = template_id
    record.template_name = template_name
    record.journal_name = journal.name if journal else journal_name
    record.partner_name = partner_name
    record.source_template_name = template_name
    record.source_partner_name = partner_name
    record.author = author
    record.title = title
    record.image_path = image_path or None
    record.thumb_path = thumb_path or None
    record.image_filename = image_filename or None
    record.client_machine = client_machine
    record.ps_version = ps_version
    record.status = STATUS_SUCCESS
    record.error_message = error_message
    record.warnings = json.dumps(warnings, ensure_ascii=False) if warnings else None
    record.processing_ms = processing_ms
    record.is_deleted = False
    record.deleted_at = None
    db.session.add(record)
    try:
        db.session.flush()
        db.session.add(GenerationAttempt(
            record_id=record.id, status=status, processing_ms=processing_ms,
            job_key=job_key, **attempt,
        ))
        if attempt.get("task_key"):
            # 成功诊断可能比业务入库先到；在业务事务里补齐同一任务的事件关联，
            # 不要求客户端再次投递才让异常页能回查录用记录。
            GenerationEvent.query.filter_by(
                event_id=attempt["task_key"], employee_name=employee_name, record_id=None,
            ).update({"record_id": record.id}, synchronize_session=False)
        if job_key:
            # 早期失败事件可能先到且只有 job_key。成功上传已带作品标识，
            # 在当前事务中归并，不依赖诊断成功事件再次送达。
            GenerationEvent.query.filter_by(
                job_key=job_key, employee_name=employee_name, record_id=None,
            ).update({"record_id": record.id}, synchronize_session=False)
        db.session.commit()
    except IntegrityError:
        # 并发下两个请求同时通过了上面的"先查"，靠唯一索引兜底
        db.session.rollback()
        delete_image(image_path, thumb_path)
        # task_key 唯一冲突时，另一个并发请求可能已经完成；若能确认是同一
        # 任务且字段一致，把它还原成可核对的幂等重放而不是匿名并发错误。
        raced = attempts.replayed_record(attempt)
        if raced is not None and (
            raced.work_date, raced.employee_name, raced.journal_id,
            raced.template_name, raced.author, raced.title, raced.partner_name,
        ) == (
            work_date, employee_name, journal_id, template_name,
            author, title, partner_name,
        ):
            duplicate = DuplicateRecord(raced)
            duplicate.same_attempt = True
            raise duplicate from None
        raise ConcurrentDuplicate from None
    except Exception:
        # 其它提交失败（锁超时、磁盘满）：刚落盘的新图没人引用，回滚并清掉，
        # 否则在 images/ 里留一张永远删不掉的孤儿图
        db.session.rollback()
        delete_image(image_path, thumb_path)
        raise

    # 概览有缓存：不清缓存，主管盯着页面要等缓存过期才看到新记录
    return record
