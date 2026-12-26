"""系统自身状态：服务 / 数据库 / 备份 / 日报归档 / 图片存储。
从 web/views.py 拆出共享，routes 包不反向依赖 web 包。每行是状态点 + 组件名
+ 状态 + 真实指标；没有网关就不编延迟数字。状态分档口径集中在本模块。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

# 进程启动时刻：服务行的"已运行多久"（waitress 单进程多线程，import 即启动）
_STARTED_AT = time.monotonic()

_CACHE: dict = {"at": 0.0, "ttl": 0.0, "data": None}
# waitress 8 个线程会同时打这个接口（后台页面刷新），
# 边读边写 _CACHE 会读到 at 更新了但 data 还是旧的那一半
_CACHE_LOCK = threading.Lock()
_TTL = 30.0
_TTL_EMPTY = 5.0

# 备份超过 36 小时没备上就该看（每天一备）
_BACKUP_STALE_H = 36
# 磁盘占用达到阈值 80% 开始预警
_DISK_WARN_RATIO = 0.8

STATUS_OK = "ok"
STATUS_WARN = "warn"
STATUS_BAD = "bad"
STATUS_OFF = "off"  # 未配置 / 不适用

# 组件 key → 展示名（顺序即页面顺序）
SYS_COMPONENTS = [
    ("service", "后台服务"),
    ("database", "数据库"),
    ("backup", "数据库备份"),
    ("report", "日报归档"),
    ("images", "图片存储"),
    ("mirror", "图片镜像"),
    ("maintenance", "定时维护"),
    ("archive", "年度归档"),
]


def _filesize(value) -> str:
    if not value:
        return "-"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _human_age(hours: float) -> str:
    if hours < 1:
        return f"{max(1, int(hours * 60))} 分钟前"
    if hours < 24:
        return f"{int(hours)} 小时前"
    return f"{int(hours // 24)} 天前"


def _uptime_text() -> str:
    seconds = int(time.monotonic() - _STARTED_AT)
    if seconds < 60:
        return "刚启动"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"已运行 {days} 天 {hours} 小时"
    if hours:
        return f"已运行 {hours} 小时 {minutes} 分"
    return f"已运行 {minutes} 分钟"


def _db_file() -> Path | None:
    from .config import Config

    uri = Config.SQLALCHEMY_DATABASE_URI
    prefix = "sqlite:///"
    if uri.startswith(prefix):
        return Path(uri[len(prefix):])
    return None


def _service_row() -> dict:
    # 页面能渲染出来，服务就是活的——这行不是摆设，是给"重启后多久了"一个答案
    from bot.single_instance import describe
    from .runtime import current as current_runtime, current_source_matches

    uptime = _uptime_text()
    single, note = describe()
    runtime = current_runtime()
    source_changed = not current_source_matches()
    identity = f"运行源码 {runtime.short}" + (" · 磁盘代码已变更，需重启" if source_changed else "")
    if source_changed:
        return {"status": STATUS_WARN, "detail": f"{uptime} · {identity}"}
    if single:
        return {"status": STATUS_OK, "detail": f"{uptime} · {identity}"}
    # 多副本：页面还能用，但定时任务会重复执行——黄点提醒，别用红点当事故吓人
    return {"status": STATUS_WARN, "detail": f"{uptime} · {note} · {identity}"}


def _database_row() -> dict:
    from .models import Record

    records = Record.query.filter(Record.is_deleted.is_(False)).count() or 0
    size_text = "-"
    db_file = _db_file()
    if db_file and db_file.exists():
        try:
            size_text = _filesize(db_file.stat().st_size)
        except OSError:
            size_text = "读不到"
    return {"status": STATUS_OK, "detail": f"{records:,} 条 · {size_text}"}


def _backup_row() -> dict:
    from .config import BACKUP_DIR
    from .models import Record
    from .services.ops_state import get as get_ops_state

    backups = (
        sorted(
            BACKUP_DIR.glob("*.db.gz"),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        if BACKUP_DIR.exists()
        else []
    )
    state = get_ops_state("backup")
    if state is not None and state.status == "failed" and state.last_failure_at:
        return {
            "status": STATUS_BAD,
            "detail": f"最近备份失败 · {state.detail[:80]}",
            "backups": len(backups),
        }
    if not backups:
        # 空项目还没有可保护的投稿数据。首次打开就标红“异常”会让主管误以为
        # 系统故障；一旦有了业务记录（包括回收站中的软删除记录），没有备份
        # 才是真正的风险。
        if not Record.query.count():
            return {
                "status": STATUS_OFF,
                "detail": "尚无录用记录，首次录入后请联系运维建立备份",
                "backups": 0,
            }
        # 界面上不写命令行：看仪表盘的是业务/值班人员，让他们去找运维，
        # 而不是把一条要登服务器才能执行的命令摊在他们面前
        return {
            "status": STATUS_BAD,
            "detail": "还没有数据库备份，请联系运维执行一次数据备份",
            "backups": 0,
        }
    latest = backups[0]
    try:
        mtime = datetime.fromtimestamp(latest.stat().st_mtime)
    except OSError:
        return {"status": STATUS_WARN, "detail": "备份文件时间读不到，请检查磁盘", "backups": len(backups)}
    age_h = (datetime.now() - mtime).total_seconds() / 3600
    return {
        "status": STATUS_WARN if age_h > _BACKUP_STALE_H else STATUS_OK,
        "detail": f"最后备份 {_human_age(age_h)}（{mtime:%m-%d %H:%M}）· 共 {len(backups)} 份",
        "backups": len(backups),
    }


def _due_day(now: datetime | None = None) -> date:
    """按业务时区确定最近应归档的日期。"""
    from .config import Config
    from .timeutil import business_now

    now = now or business_now()
    due_today = (now.hour, now.minute) >= (Config.DAILY_REPORT_HOUR, Config.DAILY_REPORT_MINUTE)
    return now.date() if due_today else now.date() - timedelta(days=1)


def _report_row() -> dict:
    from .config import Config
    from .models import ReportRevision

    if not Config.ENABLE_SCHEDULER:
        return {"status": STATUS_OFF, "detail": "定时归档未启用，可在报表页手动存档"}
    day = _due_day()
    archived = ReportRevision.query.filter_by(kind="day", start=day).first()
    if archived is None:
        return {"status": STATUS_WARN, "detail": f"{day} 日报尚未归档"}
    return {"status": STATUS_OK, "detail": f"{day} 日报已存档"}


def _images_row() -> dict:
    from .config import Config, IMAGES_DIR
    from .dir_usage import dir_usage

    count, size_bytes = dir_usage(IMAGES_DIR)
    threshold = Config.DISK_ALERT_GB
    limit_bytes = threshold * 1024**3 if threshold else 0
    if limit_bytes and size_bytes >= limit_bytes:
        status = STATUS_BAD
    elif limit_bytes and size_bytes >= limit_bytes * _DISK_WARN_RATIO:
        status = STATUS_WARN
    else:
        status = STATUS_OK
    # dir_usage 统计所有落盘文件；每次成功上传通常有原图和缩略图各一份，
    # 不能把文件数直接叫作“图片张数”。保留物理文件口径，但把包含关系说清楚。
    detail = f"图片文件 {count:,} 个（含原图与缩略图） · {_filesize(size_bytes)}"
    if threshold:
        detail += f"（阈值 {threshold:g} GB）"
    return {"status": status, "detail": detail, "count": count}


def _mirror_row() -> dict:
    from .config import Config
    from .services.ops_state import get as get_ops_state

    if not Config.IMAGES_MIRROR_DIR:
        return {"status": STATUS_OFF, "detail": "未配置镜像目录，成品图只有单份副本"}
    state = get_ops_state("mirror")
    if state is None:
        return {"status": STATUS_WARN, "detail": "尚未执行过镜像，等待夜间维护"}
    if state.status == "failed":
        return {"status": STATUS_BAD, "detail": f"最近镜像失败 · {state.detail[:80]}"}
    return {"status": STATUS_OK, "detail": f"最近镜像成功 · {state.detail[:80]}"}


# 夜间/周期维护任务 → 展示名。任一失败都在状态卡标红，替代原群告警。
_MAINTENANCE_TASKS = [
    ("period_reports", "周报月报归档"),
    ("data_health", "每日数据对账"),
    ("retention_cleanup", "回收站清理"),
    ("diagnostics_retention", "诊断事件清理"),
]


def _maintenance_row() -> dict:
    from .services.ops_state import get as get_ops_state

    failed = []
    for task, label in _MAINTENANCE_TASKS:
        state = get_ops_state(task)
        if state is not None and state.status == "failed" and state.last_failure_at:
            failed.append(f"{label}：{state.detail[:60]}")
    if failed:
        return {"status": STATUS_BAD, "detail": "；".join(failed)[:200]}
    return {"status": STATUS_OK, "detail": "周期归档 / 对账 / 清理任务无失败记录"}


def _archive_row() -> dict:
    from .models import ArchiveRun
    from .services.ops_state import archive_snapshot

    runs = ArchiveRun.query.order_by(ArchiveRun.year.desc()).all()
    state = archive_snapshot()
    if state is not None and state.status == "failed" and state.last_failure_at:
        return {"status": STATUS_BAD, "detail": f"最近归档失败 · {state.detail[:100]}"}
    if not runs:
        return {"status": STATUS_OFF, "detail": "尚未执行年度归档"}
    latest = next((run for run in runs if run.status != "verified"), runs[0])
    if latest.status == "verified":
        return {
            "status": STATUS_OK,
            "detail": f"{latest.year} 年已校验 · {latest.archived_records} 条",
        }
    if latest.status == "needs_review":
        return {
            "status": STATUS_WARN,
            "detail": f"{latest.year} 年待核对 · 缺失 {latest.missing_records} 条",
        }
    return {"status": STATUS_BAD, "detail": f"{latest.year} 年 · {latest.status}"}


def _safe_row(name: str, builder) -> dict:
    """取数失败的单行降级成红色行，不牵连整张卡。

    状态卡与数据核对页共用同一份数据：以前 _database_row 里的
    `Record.query.count()` 没有 try/except（同文件的 _images_row / _backup_row
    都做了降级），WAL 下高峰期一次锁冲突就让整张卡连同概览接口一起 500——
    而"系统到底好不好"恰恰是最该在故障时能打开的那一页。
    """
    try:
        return builder()
    except Exception as e:  # noqa: BLE001 - 单行取数失败不能拖垮整卡
        logger.warning("系统状态行取数失败（%s）: %s", name, e, exc_info=True)
        return {
            "status": STATUS_BAD,
            "detail": f"取数失败 · {type(e).__name__}",
            "error": str(e)[:200],
        }


def system_status() -> dict:
    """仪表盘底部那张"系统自己好不好"。

    目录遍历有成本，30 秒内复用同一份结果；数据还空着时只缓存 5 秒——
    刚灌完第一批记录就刷新页面，不该看到"图片 0 张"这种明显过期的数字。
    """
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE["data"] is not None and now - _CACHE["at"] < _CACHE["ttl"]:
            return _CACHE["data"]

    rows = {
        "service": _safe_row("service", _service_row),
        "database": _safe_row("database", _database_row),
        "backup": _safe_row("backup", _backup_row),
        "report": _safe_row("report", _report_row),
        "images": _safe_row("images", _images_row),
        "mirror": _safe_row("mirror", _mirror_row),
        "maintenance": _safe_row("maintenance", _maintenance_row),
        "archive": _safe_row("archive", _archive_row),
    }
    has_data = rows["images"].get("count") or rows["backup"].get("backups")
    data = {"rows": rows}
    with _CACHE_LOCK:
        _CACHE.update(at=now, ttl=_TTL if has_data else _TTL_EMPTY, data=data)
    return data


def attention_summary(data: dict | None = None) -> dict:
    """汇总需要页面提示的状态项；未配置不算异常。"""
    rows = (data or system_status())["rows"].values()
    bad = sum(row.get("status") == STATUS_BAD for row in rows)
    warn = sum(row.get("status") == STATUS_WARN for row in rows)
    return {
        "bad": bad,
        "warn": warn,
        "count": bad + warn,
        "tone": STATUS_BAD if bad else STATUS_WARN if warn else "",
    }
