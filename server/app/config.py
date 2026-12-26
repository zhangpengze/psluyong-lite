"""
服务端配置

所有可变项走环境变量，密钥类没有弱默认值——缺了就启动失败，
避免"能跑起来但用着弱口令"这种更危险的状态。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent  # server/
# 统一在仓库根目录放 .env，不论从哪个目录启动都能读到
load_dotenv(BASE_DIR.parent / ".env")
DISPLAY_TIMEZONE = os.getenv("TZ", "Asia/Shanghai").strip() or "Asia/Shanghai"

if sys.platform == "win32":
    # Windows 上 Python 会采信 TZ 环境变量，但 tz 数据库缺失时 tzset() 会退化成 UTC，
    # 结果日志时间与 astimezone() 全部偏 8 小时。展示时区已由 Config.TZ + zoneinfo
    # 显式负责，这里让 TZ 不参与，日志才能显示本机真实时间。
    os.environ.pop("TZ", None)

DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
IMAGES_DIR = Path(os.getenv("IMAGES_DIR", DATA_DIR / "images"))
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", DATA_DIR / "backups"))
# 年度归档默认仍落在数据卷内。部署到独立盘时只改环境变量，不在后台改物理路径。
ARCHIVE_DIR = Path(os.getenv("ARCHIVE_DIR", DATA_DIR / "archive"))


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"环境变量 {name} 未设置。请复制 .env.example 为 .env 并填写后再启动。"
        )
    return value


class Config:
    # Flask
    SECRET_KEY = os.getenv("SECRET_KEY") or _required("SECRET_KEY")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("FORCE_HTTPS", "0") == "1"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12  # 12 小时
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_UPLOAD_MB", "64")) * 1024 * 1024
    # 只有明确部署在反向代理后面才打开；直接暴露 8080 时开启会让客户端
    # 伪造 X-Forwarded-For 绕过限流。TRUST_PROXY_HOPS 从外到内的代理层数。
    TRUST_PROXY = os.getenv("TRUST_PROXY", "0") == "1"
    TRUST_PROXY_HOPS = max(1, int(os.getenv("TRUST_PROXY_HOPS", "1")))

    # 数据库
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'app.db'}")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # 认证
    API_KEY = os.getenv("API_KEY") or _required("API_KEY")
    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or _required("ADMIN_PASSWORD")

    # 日报
    REPORT_FAILURE_COUNT = max(1, int(os.getenv("REPORT_FAILURE_COUNT", "3")))
    REPORT_DROP_PERCENT = max(1, min(100, int(os.getenv("REPORT_DROP_PERCENT", "30"))))
    REPORT_QUALITY_DROP = max(1, int(os.getenv("REPORT_QUALITY_DROP", "5")))
    DAILY_REPORT_HOUR = int(os.getenv("DAILY_REPORT_HOUR", "18"))
    DAILY_REPORT_MINUTE = int(os.getenv("DAILY_REPORT_MINUTE", "0"))
    REPORT_FINAL_HOUR = int(os.getenv("REPORT_FINAL_HOUR", "8"))
    REPORT_FINAL_MINUTE = int(os.getenv("REPORT_FINAL_MINUTE", "30"))

    # 其他
    TZ = DISPLAY_TIMEZONE
    ENABLE_SCHEDULER = os.getenv("ENABLE_SCHEDULER", "1") == "1"

    # 数据库备份：每天自动一份，保留最近 N 份；手动随时 python -m server.backup
    BACKUP_KEEP = int(os.getenv("BACKUP_KEEP", "30"))
    BACKUP_HOUR = int(os.getenv("BACKUP_HOUR", "3"))
    BACKUP_MINUTE = int(os.getenv("BACKUP_MINUTE", "30"))

    # 成品图镜像目录：留空 = 不镜像。指向另一块盘 / 另一台 NAS 的共享目录。
    # 数据库有备份而图片没有，等于只保住了索引——这才是最容易丢的东西。
    IMAGES_MIRROR_DIR = os.getenv("IMAGES_MIRROR_DIR", "").strip()

    # 年度归档。首选路径由部署层的 ARCHIVE_DIR 决定；后台不提供修改入口。
    ARCHIVE_ENABLED = os.getenv("ARCHIVE_ENABLED", "1") == "1"
    ARCHIVE_MONTH = int(os.getenv("ARCHIVE_MONTH", "1"))
    ARCHIVE_DAY = int(os.getenv("ARCHIVE_DAY", "2"))
    ARCHIVE_HOUR = int(os.getenv("ARCHIVE_HOUR", "2"))
    ARCHIVE_MINUTE = int(os.getenv("ARCHIVE_MINUTE", "30"))
    ARCHIVE_BATCH_SIZE = max(1, int(os.getenv("ARCHIVE_BATCH_SIZE", "200")))
    ARCHIVE_MIN_FREE_PERCENT = max(0, min(100, float(os.getenv("ARCHIVE_MIN_FREE_PERCENT", "20"))))

    # 图片占用告警阈值（GB）：超过在系统状态页标红并记日志，只站内展示
    DISK_ALERT_GB = float(os.getenv("DISK_ALERT_GB", "20"))

    # 回收站保留期：软删除超过 N 天的记录连同图片彻底清理；0 = 不自动清理。
    # 与磁盘告警配合，避免"回收站永远不释放空间"。
    RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "90"))
    RETENTION_HOUR = int(os.getenv("RETENTION_HOUR", "3"))
    RETENTION_MINUTE = int(os.getenv("RETENTION_MINUTE", "50"))

    # 生成诊断原始事件只保留近期排障所需窗口；长期问题聚合留在 generation_issues。
    GENERATION_EVENT_RETENTION_DAYS = int(os.getenv("GENERATION_EVENT_RETENTION_DAYS", "90"))
    GENERATION_EVENT_RETENTION_HOUR = int(os.getenv("GENERATION_EVENT_RETENTION_HOUR", "3"))
    GENERATION_EVENT_RETENTION_MINUTE = int(os.getenv("GENERATION_EVENT_RETENTION_MINUTE", "40"))

    # 业务时区：所有"今日"统计与日报日期的唯一依据，与容器 TZ 解耦。
    # 改这个等于改日期边界（例如换成 UTC 会让 08:00 前的记录算前一天）。
    BUSINESS_TIMEZONE = os.getenv("BUSINESS_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai"


def ensure_dirs() -> None:
    for path in (DATA_DIR, IMAGES_DIR, BACKUP_DIR, ARCHIVE_DIR):
        path.mkdir(parents=True, exist_ok=True)
