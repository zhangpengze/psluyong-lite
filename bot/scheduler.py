"""定时任务：日报归档 / 次日终版巡检 / 夜间维护（备份 / 图片镜像 / 磁盘检查）

所有结果只写日志与后台状态（系统状态页展示），不做任何出站群推送。

夜间维护为什么合成一个 job：
    备份、镜像、磁盘检查是同一件事的几个步骤，分别排期会出现"备份跑完了但
    镜像还没开始"的时间窗。合成一个 job 之后，任一步失败都能在后台状态页
    带着上下文标红，日志里也只有一个时间段要查。

日报为什么是两个 job（18:00 存快报 + 次日 08:30 补终版）：
    见 bot/report_patrol.py 的文件头——18:00 之后的补录、以及"18:00 服务没起来"
    这两种情况都不是同一个 job 重跑能解决的。
"""

from __future__ import annotations

import logging
from pathlib import Path

from .report_patrol import patrol

logger = logging.getLogger(__name__)

_scheduler = None


def nightly_job(app=None) -> None:
    """备份库 → 镜像图 → 检查磁盘。结果写入后台状态与日志，只在网站展示。

    提到模块级（不依赖 app）：定时器里只是个引用，但测试要能直接调到它——
    嵌在 start_scheduler 里就只能起真调度器才能验证，那是本末倒置。
    """
    from server.app.config import BACKUP_DIR, IMAGES_DIR, Config
    from server.backup import (
        create_backup,
        db_file_path,
        dir_size_bytes,
        mirror_images,
    )
    from server.app.services.ops_state import mark as mark_ops_state

    def record_task(task: str, *, ok: bool, detail: str) -> None:
        """调度线程没有 Flask 上下文，用传入的真实 app 写后台状态。"""
        if app is None:
            return
        try:
            with app.app_context():
                mark_ops_state(task, ok=ok, detail=detail)
        except Exception:  # noqa: BLE001 - 状态记录不能影响备份/镜像主流程
            logger.exception("运维任务状态记录失败 task=%s", task)

    # 1) 数据库热备
    try:
        create_backup(db_file_path(), BACKUP_DIR, Config.BACKUP_KEEP)
        record_task("backup", ok=True, detail="每日数据库热备成功")
    except Exception as e:  # noqa: BLE001
        logger.exception("定时备份执行失败")
        record_task("backup", ok=False, detail=f"{type(e).__name__}: {e}")

    # 2) 成品图增量镜像（未配置则跳过，启动时已 warning 过一次）。
    #    失败与磁盘超阈值由系统状态页按备份状态 / 目录占用实时标红，无需另发告警。
    if Config.IMAGES_MIRROR_DIR:
        try:
            result = mirror_images(IMAGES_DIR, Path(Config.IMAGES_MIRROR_DIR))
            if result["failed"]:
                logger.warning(
                    "图片镜像有文件失败：失败 %s 个｜目标 %s",
                    result["failed"], Config.IMAGES_MIRROR_DIR,
                )
            record_task(
                "mirror", ok=not result["failed"],
                detail=f"复制 {result['copied']} · 失败 {result['failed']}",
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("图片镜像失败")
            record_task("mirror", ok=False, detail=f"{type(e).__name__}: {e}")

    # 3) 磁盘占用阈值（超阈值只记日志，系统状态页会标红）
    try:
        used_gb = dir_size_bytes(IMAGES_DIR) / 1024 / 1024 / 1024
        if Config.DISK_ALERT_GB and used_gb >= Config.DISK_ALERT_GB:
            logger.warning(
                "成品图占用已超阈值：当前 %.1f GB ≥ 阈值 %.0f GB，建议归档旧月份或扩容",
                used_gb, Config.DISK_ALERT_GB,
            )
    except Exception:  # noqa: BLE001
        logger.exception("磁盘占用检查失败")

def start_scheduler(app) -> None:
    """启动后台调度器。重复调用只生效一次。"""
    global _scheduler
    if _scheduler is not None:
        logger.info("调度器已在运行，跳过重复启动")
        return

    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.date import DateTrigger

    from bot.report import run_daily
    from bot.single_instance import warn_if_duplicate
    from server.app.config import Config

    warn_if_duplicate()

    def job() -> None:
        try:
            result = run_daily(app)
            logger.info("定时日报完成: %s", result["message"])
        except Exception:  # noqa: BLE001 - 定时任务不能因单次异常退出
            logger.exception("定时日报执行失败")

    def patrol_job() -> None:
        try:
            result = patrol(app)
            logger.info("日报终版归档完成: %s", result["date"])
        except Exception:  # noqa: BLE001
            logger.exception("日报巡检执行失败")

    def retention_job() -> None:
        """按保留期清理回收站记录与图片。"""
        from server.app.services.ops_state import mark

        try:
            with app.app_context():
                from server.app.services.retention_service import purge_expired

                result = purge_expired()
                mark(
                    "retention_cleanup", ok=True,
                    detail=f"清理 {result['records']} 条记录 / {result['images']} 个图片文件",
                )
                if result["records"]:
                    logger.info(
                        "回收站清理：%d 条记录 / %d 个图片文件（保留 %d 天）",
                        result["records"],
                        result["images"],
                        result["days"],
                    )
        except Exception as e:  # noqa: BLE001
            logger.exception("回收站清理失败")
            with app.app_context():
                mark("retention_cleanup", ok=False, detail=f"{type(e).__name__}: {e}")

    def archive_job() -> None:
        """归档上一年度；服务错过当天也会在下次启动时补跑。"""
        try:
            with app.app_context():
                from server.app.services.archive_service import run_due

                result = run_due()
                if result["ran"]:
                    logger.info("年度归档完成 year=%s status=%s", result["year"], result["status"])
        except Exception:  # noqa: BLE001
            logger.exception("年度归档失败")

    def diagnostics_retention_job() -> None:
        """清理过期生成事件；业务投稿与年度归档不在这个任务里。"""
        from server.app.services.ops_state import mark

        try:
            with app.app_context():
                from server.app.services.diagnostics_retention import purge_expired

                result = purge_expired()
                detail = (
                    f"清理 {result['events']} 条事件（保留 {result['days']} 天）"
                    if result["enabled"]
                    else "已关闭（保留天数为 0）"
                )
                mark("diagnostics_retention", ok=True, detail=detail)
        except Exception as e:  # noqa: BLE001
            logger.exception("生成诊断事件清理失败")
            with app.app_context():
                mark("diagnostics_retention", ok=False, detail=f"{type(e).__name__}: {e}")

    def period_job() -> None:
        from server.app.services.data_health import check_yesterday
        from server.app.services.period_reports import archive_latest
        from server.app.services.ops_state import mark

        try:
            with app.app_context():
                archive_latest()
                mark("period_reports", ok=True, detail="周报、月报归档成功")
        except Exception as e:  # noqa: BLE001
            logger.exception("周报、月报归档失败")
            with app.app_context():
                mark("period_reports", ok=False, detail=f"{type(e).__name__}: {e}")
        try:
            with app.app_context():
                check_yesterday()
                mark("data_health", ok=True, detail="昨日数据对账完成")
        except Exception as e:  # noqa: BLE001
            logger.exception("昨日数据对账失败")
            with app.app_context():
                mark("data_health", ok=False, detail=f"{type(e).__name__}: {e}")

    timezone = Config.BUSINESS_TIMEZONE
    _scheduler = BackgroundScheduler(timezone=timezone)
    _scheduler.add_job(
        period_job, CronTrigger(hour=9, minute=0, timezone=timezone),
        id="period_reports", replace_existing=True, misfire_grace_time=3600, coalesce=True,
    )
    _scheduler.add_job(
        job,
        CronTrigger(hour=Config.DAILY_REPORT_HOUR, minute=Config.DAILY_REPORT_MINUTE, timezone=timezone),
        id="daily_report",
        replace_existing=True,
        # 只在"进程活着但被卡住"时有意义。进程重启后 job 根本不在 MemoryJobStore
        # 里，这个参数救不了——那种情况由 report_patrol 兜（次日生成终版）。
        misfire_grace_time=3600,
        coalesce=True,
    )
    _scheduler.add_job(
        patrol_job,
        CronTrigger(hour=Config.REPORT_FINAL_HOUR, minute=Config.REPORT_FINAL_MINUTE, timezone=timezone),
        id="report_patrol",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
    )
    _scheduler.add_job(
        nightly_job,
        CronTrigger(hour=Config.BACKUP_HOUR, minute=Config.BACKUP_MINUTE, timezone=timezone),
        id="nightly_maintenance",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
        kwargs={"app": app},
    )
    if Config.RETENTION_DAYS > 0:
        _scheduler.add_job(
            retention_job,
            CronTrigger(hour=Config.RETENTION_HOUR, minute=Config.RETENTION_MINUTE, timezone=timezone),
            id="retention_cleanup",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
    if Config.ARCHIVE_ENABLED:
        _scheduler.add_job(
            archive_job,
            CronTrigger(
                month=Config.ARCHIVE_MONTH,
                day=Config.ARCHIVE_DAY,
                hour=Config.ARCHIVE_HOUR,
                minute=Config.ARCHIVE_MINUTE,
                timezone=timezone,
            ),
            id="annual_archive",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
        # 启动后的第一个整分钟扫描一次到期年度或中断批次；已完成时是空操作。
        _scheduler.add_job(
            archive_job,
            DateTrigger(timezone=timezone),
            id="annual_archive_catchup",
            replace_existing=True,
        )
    if Config.GENERATION_EVENT_RETENTION_DAYS > 0:
        _scheduler.add_job(
            diagnostics_retention_job,
            CronTrigger(
                hour=Config.GENERATION_EVENT_RETENTION_HOUR,
                minute=Config.GENERATION_EVENT_RETENTION_MINUTE,
                timezone=timezone,
            ),
            id="diagnostics_retention",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
    _scheduler.start()
    logger.info(
        "调度器已启动：日报每天 %02d:%02d、终版巡检每天 %02d:%02d、夜间维护每天 %02d:%02d（%s）",
        Config.DAILY_REPORT_HOUR,
        Config.DAILY_REPORT_MINUTE,
        Config.REPORT_FINAL_HOUR,
        Config.REPORT_FINAL_MINUTE,
        Config.BACKUP_HOUR,
        Config.BACKUP_MINUTE,
        timezone,
    )
    if not Config.IMAGES_MIRROR_DIR:
        logger.warning(
            "未配置 IMAGES_MIRROR_DIR：成品图没有第二份副本，盘坏即全部丢失。"
            "建议指向另一块盘或另一台 NAS 的共享目录。"
        )


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def scheduler_status() -> dict:
    """给 /health/ready 用的存活信息：在跑没有、几个 job、下次触发时刻。

    只读，不改任何状态。取不到 job 列表时不抛——探针不该因为 APScheduler
    内部一时抽风就把整个服务判成未就绪，那会把问题放大成"全部不可用"。
    """
    if _scheduler is None:
        return {"running": False, "jobs": 0, "next_run": None}
    try:
        jobs = _scheduler.get_jobs() or []
    except Exception as e:  # noqa: BLE001
        logger.warning("读取调度器 job 列表失败: %s", e)
        return {"running": bool(getattr(_scheduler, "running", False)), "jobs": 0, "next_run": None}
    upcoming = [j.next_run_time for j in jobs if getattr(j, "next_run_time", None)]
    return {
        "running": bool(getattr(_scheduler, "running", False)),
        "jobs": len(jobs),
        "next_run": min(upcoming).strftime("%m-%d %H:%M") if upcoming else None,
    }
