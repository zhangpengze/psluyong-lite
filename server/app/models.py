"""
数据模型

主要数据表：
  partner_aliases  主管维护的统计别名
  admin_users  后台账号
  records      录用记录（= 工作日志）

模板与合作代理名单由员工在本机客户端维护，不经服务器，所以这里没有
templates / dict_items 两张表——后台只负责查看数据，不代管这些配置。
"""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import db, iso_utc, utcnow

# 记录状态
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"


class Journal(db.Model):
    """稳定的期刊实体；本机 PSD 只是生成素材，可以用多个模板生成同一期刊。"""
    __tablename__ = "journals"

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class JournalAlias(db.Model):
    """客户端仍使用本机模板名；目录改名后，旧名继续归到同一期刊。"""
    __tablename__ = "journal_aliases"

    alias = Column(String(200), primary_key=True)
    journal_id = Column(Integer, ForeignKey("journals.id", ondelete="CASCADE"), nullable=False, index=True)


class Partner(db.Model):
    """稳定的合作代理实体。记录同时保留提交名称，用于追溯原始输入。"""
    __tablename__ = "partners"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class ClientSync(db.Model):
    __tablename__ = "client_sync"

    device = Column(String(32), primary_key=True)
    employee = Column(String(100), nullable=False)
    machine = Column(String(100), nullable=False)
    pending = Column(Integer, nullable=False)
    pending_age = Column(Integer)  # 上报时最早一条的等待秒数，旧客户端未知
    retired = Column(Boolean, nullable=False, default=False)
    dead = Column(Integer, nullable=False)
    unsynced = Column(Integer, nullable=False)
    seen = Column(DateTime, nullable=False, default=utcnow)


class DailyCheck(db.Model):
    __tablename__ = "daily_checks"

    day = Column(Date, primary_key=True)
    result = Column(db.JSON, nullable=False)
    checked = Column(DateTime, nullable=False, default=utcnow)


class OverviewPin(db.Model):
    """只影响本账号的总览排序，不改代理档案或业务数据。"""
    __tablename__ = "overview_pins"

    account = Column(Integer, primary_key=True)
    kind = Column(String(10), primary_key=True)
    name = Column(String(200), primary_key=True)


class PartnerProfile(db.Model):
    __tablename__ = "partner_profiles"

    name = Column(String(100), primary_key=True)
    tier = Column(String(10), nullable=False, default="普通")
    tags = Column(String(200), nullable=False, default="")
    note = Column(Text, nullable=False, default="")
    handled = Column(String(100))
    snooze_until = Column(Date)


class ReportRevision(db.Model):
    """只追加汇总快照。已发出的版本不会被重算或补传覆盖。"""
    __tablename__ = "report_revisions"
    __table_args__ = (Index("idx_report_history", "kind", "start", "id"),)

    id = Column(Integer, primary_key=True)
    kind = Column(String(8), nullable=False)
    start = Column(Date, nullable=False)
    end = Column(Date, nullable=False)
    snapshot = Column(db.JSON, nullable=False)
    updated = Column(DateTime, nullable=False, default=utcnow)


class PartnerAlias(db.Model):
    __tablename__ = "partner_aliases"

    alias = Column(String(100), primary_key=True)
    canonical = Column(String(100), nullable=False, index=True)
    # merge 可由主管解除；rename 是改名留下的识别关系，不能当作合并拆掉。
    kind = Column(String(16), nullable=False, default="merge")


class AdminUser(db.Model):
    __tablename__ = "admin_users"

    id = Column(Integer, primary_key=True)
    username = Column(String(64), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    # admin 可删除/恢复记录、重新归档日报；viewer 只读。
    # 「只读」指的是不改数据：查看、筛选、导出 CSV 两种角色都放行——
    # 导出不写库、只在 audit_logs 留一条流水，挡下来只会让人截图抄表格。
    role = Column(String(16), nullable=False, default="viewer")
    is_active = Column(Boolean, nullable=False, default=True)
    last_login_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    def set_password(self, raw: str) -> None:
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw: str) -> bool:
        return check_password_hash(self.password_hash, raw)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "role": self.role,
            "is_active": self.is_active,
            "last_login_at": iso_utc(self.last_login_at),
        }


class ArchiveRun(db.Model):
    """一个年度的正式归档批次。重跑沿用它，不重复创建年度批次。"""

    __tablename__ = "archive_runs"

    id = Column(Integer, primary_key=True)
    year = Column(Integer, nullable=False, unique=True, index=True)
    status = Column(String(20), nullable=False, default="pending")
    expected_records = Column(Integer, nullable=False, default=0)
    archived_records = Column(Integer, nullable=False, default=0)
    missing_records = Column(Integer, nullable=False, default=0)
    total_bytes = Column(Integer, nullable=False, default=0)
    manifest_path = Column(String(500))
    db_snapshot_path = Column(String(500))
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    error_message = Column(Text)


class ArchiveItem(db.Model):
    """归档图片的自包含条目。

    不把 record_id 做成外键：年度归档必须独立于当前数据库和回收站长期存在，
    记录日后被永久清理也不能反过来删掉归档索引。
    """

    __tablename__ = "archive_items"
    __table_args__ = (
        Index("idx_archive_items_run_record", "run_id", "record_id", unique=True),
        Index("idx_archive_items_record", "record_id"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, nullable=False)
    record_id = Column(Integer, nullable=False)
    work_date = Column(Date, index=True)
    employee_name = Column(String(100), nullable=False, default="")
    # 归档时所属期刊与 PSD 期刊时间分开保存；旧条目此列为空时由
    # record_snapshot 回退。
    journal_name = Column(String(200), nullable=False, default="", server_default="")
    template_name = Column(String(200), nullable=False, default="")
    partner_name = Column(String(100), nullable=False, default="")
    author = Column(String(200), nullable=False, default="")
    title = Column(String(200), nullable=False, default="")
    image_filename = Column(String(255))
    # 归档当时的记录完整快照。以后 records 被回收站清理，历史清单仍能
    # 单独说明“这是什么投稿”，不依赖当前数据库里的行还在。
    record_snapshot = Column(Text)
    source_image_path = Column(String(500))
    source_thumb_path = Column(String(500))
    archive_image_path = Column(String(500))
    archive_thumb_path = Column(String(500))
    sha256 = Column(String(64))
    thumb_sha256 = Column(String(64))
    size_bytes = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="pending")
    created_at = Column(DateTime, nullable=False, default=utcnow)


class OpsTaskState(db.Model):
    """无外告警时也能在后台看到的最近一次运维任务结果。"""

    __tablename__ = "ops_task_states"

    task = Column(String(64), primary_key=True)
    status = Column(String(20), nullable=False, default="ok")
    last_success_at = Column(DateTime)
    last_failure_at = Column(DateTime)
    detail = Column(String(500), nullable=False, default="")


class ClientConnectInfo(db.Model):
    """主管维护的客户端连接信息（单行，id 恒为 1）。

    只存"发给员工的外部地址"，不存密钥：连接密钥的唯一来源是 .env 的
    API_KEY，两处存放必然漂移，员工照旧地址连不上时排查成本翻倍。
    """

    __tablename__ = "client_connect_info"

    id = Column(Integer, primary_key=True)
    server_url = Column(String(200), nullable=False, default="")
    note = Column(String(200), nullable=False, default="")
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    updated_by = Column(String(64), nullable=False, default="")


class Record(db.Model):
    """一次生成 = 一条工作日志"""
    __tablename__ = "records"

    id = Column(Integer, primary_key=True)
    work_date = Column(Date, nullable=False, default=date.today, index=True)
    # 仅由成功任务的终态提供，旧记录不可用入库时间回填。
    generated_at = Column(DateTime, nullable=True)

    # 提交人（客户端配置的员工名），与"作者"不同：作者是稿件作者，员工是操作人
    employee_name = Column(String(100), nullable=False, index=True)
    journal_id = Column(Integer, ForeignKey("journals.id", ondelete="SET NULL"), index=True)
    partner_id = Column(Integer, ForeignKey("partners.id", ondelete="SET NULL"), index=True)
    journal = db.relationship("Journal", lazy="joined")
    partner = db.relationship("Partner", lazy="joined")

    # 模板由员工本机维护，template_id 存的是本机 PSD 文件名，因此放宽到 255
    template_id = Column(String(255), index=True)
    template_name = Column(String(200), nullable=False)
    journal_name = Column(String(200), nullable=True, default="")
    partner_name = Column(String(100), nullable=False, default="", index=True)
    # 员工提交时的原文；template_name / partner_name 随标准目录改名，用于稳定统计和判重。
    source_template_name = Column(String(200), nullable=False, default="")
    source_partner_name = Column(String(100), nullable=False, default="")

    author = Column(String(200), nullable=False, default="", index=True)  # 替换1
    title = Column(String(200), nullable=False, default="", index=True)  # 替换2

    image_path = Column(String(500))
    thumb_path = Column(String(500))  # 列表页缩略图，上传时生成，避免列表拉原图
    image_filename = Column(String(255))

    client_machine = Column(String(100))
    ps_version = Column(String(64))
    status = Column(String(16), nullable=False, default=STATUS_SUCCESS, index=True)
    error_message = Column(String(500))
    warnings = Column(Text)  # 生成告警（字体缺失/文本溢出），JSON 数组字符串
    processing_ms = Column(Integer, default=0)

    is_deleted = Column(Boolean, nullable=False, default=False, index=True)
    deleted_at = Column(DateTime)  # 软删除时间：回收站排序 + 保留期清理的截止时间（RETENTION_DAYS）
    created_at = Column(DateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        Index("idx_records_date_status", "work_date", "status"),
        Index("idx_records_employee_date", "employee_name", "work_date"),
        Index("idx_records_partner_date", "partner_name", "work_date"),
        Index("idx_records_created_at_id", "created_at", "id"),
        # 去重以提交时的代理名为准，统计别名的变化不得改变记录身份。
        # 只允许一条未删除的**成功**记录。路由层的"先查后插"挡不住并发，必须由数据库兜底。
        #
        # 键的构成有讲究，三个都踩过：
        #   - 带上 employee_name：原来只按 (work_date, author, title) 判重，
        #     两个员工同一天做同一篇稿子时，第二个人被判"重复提交"，
        #     白跑一次 PS 还拿不到记录。
        #   - 带上 template_name：同一员工同一天用两个期刊模板出同一篇稿
        #     是真实业务，不能拦。拦了员工只能改标题造假，比重复记录更糟。
        #   - 带上 status = 'success'：失败的尝试也要入库（否则"今天怎么这么慢"
        #     查不出原因），但失败记录不能参与判重——PS 没开导致失败后，员工
        #     修好再点一次同一篇稿，会被自己刚才那条失败记录挡成 409
        #     "请勿重复提交"，只能改标题造假或等管理员删记录。这是必修的洞。
        #
        # 剩下的语义是"同一个人用同一个模板重复做成了同一件事"——那才是误操作。
        Index(
            "uq_records_journal_partner_success",
            "work_date",
            "employee_name",
            "journal_id",
            "template_name",
            "partner_name",
            "author",
            "title",
            unique=True,
            sqlite_where=text("is_deleted = 0 AND status = 'success'"),
        ),
    )

    # SQLite 的 INTEGER PRIMARY KEY 在删除最大编号后会再次分配同一值。归档条目
    # 刻意不与 records 建立可级联删除的外键，因此必须保证已归档编号永不重用，
    # 否则新投稿可能回退到旧投稿的归档图片。SQLite 的 AUTOINCREMENT 正为此而设。
    __table_args__ = tuple(__table_args__) + ({"sqlite_autoincrement": True},)

    @property
    def has_image(self) -> bool:
        return bool(self.image_path)

    def to_dict(self, with_warnings: bool = False) -> dict:
        data = {
            "id": self.id,
            "work_date": self.work_date.isoformat() if self.work_date else None,
            "generated_at": iso_utc(self.generated_at) if self.generated_at else None,
            "employee_name": self.employee_name,
            "journal_id": self.journal_id,
            "partner_id": self.partner_id,
            "template_id": self.template_id,
            "template_name": self.template_name,
            "journal_time": self.template_name,
            "journal_name": self.journal.name if self.journal else self.journal_name,
            "standard_journal_name": self.journal.name if self.journal else self.journal_name,
            "partner_name": self.partner_name,
            "standard_template_name": self.journal.name if self.journal else self.template_name,
            "standard_partner_name": self.partner.name if self.partner else self.partner_name,
            "author": self.author,
            "title": self.title,
            "image_filename": self.image_filename,
            "has_image": self.has_image,
            "client_machine": self.client_machine,
            "ps_version": self.ps_version,
            "status": self.status,
            "error_message": self.error_message,
            "processing_ms": self.processing_ms,
            "created_at": iso_utc(self.created_at),
        }
        if with_warnings:
            try:
                data["warnings"] = json.loads(self.warnings) if self.warnings else []
            except (TypeError, ValueError):
                data["warnings"] = []
        return data


class GenerationAttempt(db.Model):
    """每次生成产生一行，离线队列重送同一任务只保留一行。"""
    __tablename__ = "generation_attempts"

    id = Column(Integer, primary_key=True)
    record_id = Column(Integer, db.ForeignKey("records.id", ondelete="CASCADE"), nullable=False, index=True)
    task_key = Column(String(32), unique=True)
    # 同一作品可能先失败后成功。即使成功的诊断事件没有送达，后续迟到的
    # 失败事件也要靠这个标识回到最终投稿，不能只把 job_key 当成一次性参数。
    job_key = Column(String(64), index=True, server_default="")
    started = Column(DateTime, nullable=False, default=utcnow)
    received = Column(DateTime, nullable=False, default=utcnow)
    version = Column(String(64))
    status = Column(String(16), nullable=False)
    processing_ms = Column(Integer, nullable=False, default=0)


class GenerationEvent(db.Model):
    """一次实际生成尝试的运行事实，与成功投稿业务记录分离。

    event_id 由客户端一次运行生成一次，离线重送和网络重试都复用同一个值。
    失败、取消和结果未知都能落在这里；只有真正通过校验并上传成功的图片
    才进入 records。record_id 可空：失败尚未产生成功投稿时没有业务记录。
    """
    __tablename__ = "generation_events"

    id = Column(Integer, primary_key=True)
    event_id = Column(String(40), nullable=False, unique=True, index=True)
    task_id = Column(String(64), index=True)
    job_key = Column(String(64), index=True)
    record_id = Column(Integer, db.ForeignKey("records.id", ondelete="SET NULL"), nullable=True, index=True)
    employee_name = Column(String(100), nullable=False, default="")
    machine = Column(String(100), nullable=False, default="")
    outcome = Column(String(20), nullable=False, default="unknown")
    phase = Column(String(32), nullable=False, default="unknown")
    error_code = Column(String(64), nullable=False, default="UNKNOWN")
    message = Column(String(500), nullable=False, default="")
    detail = Column(Text)
    client_version = Column(String(64), nullable=False, default="")
    sidecar_version = Column(String(64), nullable=False, default="")
    ps_version = Column(String(64), nullable=False, default="")
    template_name = Column(String(200), nullable=False, default="")
    journal_name = Column(String(200), nullable=False, default="")
    partner_name = Column(String(100), nullable=False, default="")
    template_version = Column(String(64), nullable=False, default="")
    duration_ms = Column(Integer, nullable=False, default=0)
    retryable = Column(Boolean, nullable=False, default=False)
    uncertain = Column(Boolean, nullable=False, default=False)
    started_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    received_at = Column(DateTime, nullable=False, default=utcnow)
    issue_key = Column(String(160), index=True)

    __table_args__ = (
        Index("idx_generation_events_issue_time", "issue_key", "started_at"),
        Index("idx_generation_events_outcome_time", "outcome", "started_at"),
    )

    def to_dict(self, datetimes: bool = False) -> dict:
        started_at = self.started_at if datetimes else iso_utc(self.started_at)
        received_at = self.received_at if datetimes else iso_utc(self.received_at)
        return {
            "id": self.id, "event_id": self.event_id, "task_id": self.task_id,
            "job_key": self.job_key,
            "outcome": self.outcome, "phase": self.phase, "error_code": self.error_code,
            "message": self.message, "employee_name": self.employee_name,
            "machine": self.machine, "client_version": self.client_version,
            "sidecar_version": self.sidecar_version, "ps_version": self.ps_version,
            "template_name": self.template_name, "journal_name": self.journal_name,
            "partner_name": self.partner_name,
            "template_version": self.template_version,
            "duration_ms": self.duration_ms, "retryable": self.retryable,
            "uncertain": self.uncertain, "started_at": started_at,
            "received_at": received_at, "issue_key": self.issue_key,
            "record_id": self.record_id,
        }


class GenerationIssue(db.Model):
    """按稳定错误码 + 阶段归并的问题，不按带路径的自由文本分组。"""
    __tablename__ = "generation_issues"

    issue_key = Column(String(160), primary_key=True)
    error_code = Column(String(64), nullable=False, default="UNKNOWN")
    phase = Column(String(32), nullable=False, default="unknown")
    message = Column(String(500), nullable=False, default="")
    first_seen = Column(DateTime, nullable=False, default=utcnow)
    last_seen = Column(DateTime, nullable=False, default=utcnow, index=True)
    occurrences = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="open")

    def to_dict(self, datetimes: bool = False) -> dict:
        first_seen = self.first_seen if datetimes else iso_utc(self.first_seen)
        last_seen = self.last_seen if datetimes else iso_utc(self.last_seen)
        return {
            "issue_key": self.issue_key, "error_code": self.error_code,
            "phase": self.phase, "message": self.message,
            "first_seen": first_seen, "last_seen": last_seen,
            "occurrences": self.occurrences, "status": self.status,
        }


class GenerationIssueDaily(db.Model):
    """清理原始生成事件前留下的按日计数，不随 90 天清理消失。"""

    __tablename__ = "generation_issue_daily"

    issue_key = Column(String(160), primary_key=True)
    day = Column(Date, primary_key=True)
    error_code = Column(String(64), nullable=False)
    phase = Column(String(32), nullable=False)
    occurrences = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False, default=utcnow)


class AuditLog(db.Model):
    """后台写操作的审计流水。

    为什么值得单独一张表：删除/恢复/导出/归档这类动作以前只写 logger，
    容器日志被轮转掉就永久消失。误删一批记录、追查"谁动过"，那时候
    再想补是补不回来的。
    """

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True)
    at = Column(DateTime, nullable=False, default=utcnow, index=True)
    actor = Column(String(64), nullable=False, default="-")  # 用户名，或 api_key
    action = Column(String(32), nullable=False, index=True)  # delete_record / restore_record / export_csv / login_failed
    target = Column(String(100))  # 如 record:123
    detail = Column(String(500))
    ip = Column(String(64))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "at": iso_utc(self.at),
            "actor": self.actor,
            "action": self.action,
            "target": self.target,
            "detail": self.detail,
            "ip": self.ip,
        }


def init_seed(app) -> None:
    """首次启动：建管理员。已存在则跳过。"""
    from .config import Config

    if not AdminUser.query.filter_by(username=Config.ADMIN_USERNAME).first():
        admin = AdminUser(username=Config.ADMIN_USERNAME, role="admin")
        admin.set_password(Config.ADMIN_PASSWORD)
        db.session.add(admin)

    db.session.commit()
