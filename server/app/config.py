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

if sys.platform == "win32":
    # Windows 上 Python 会采信 TZ 环境变量，但 tz 数据库缺失时 tzset() 会退化成 UTC，
    # 结果日志时间与 astimezone() 全部偏 8 小时。展示时区已由 Config.TZ + zoneinfo
    # 显式负责，这里让 TZ 不参与，日志才能显示本机真实时间。
    os.environ.pop("TZ", None)

DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data"))
IMAGES_DIR = Path(os.getenv("IMAGES_DIR", DATA_DIR / "images"))
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", DATA_DIR / "backups"))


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
    DAILY_REPORT_HOUR = int(os.getenv("DAILY_REPORT_HOUR", "18"))
    DAILY_REPORT_MINUTE = int(os.getenv("DAILY_REPORT_MINUTE", "0"))
    # 次日终版巡检时点。18:00 推出去的是「当日快报」，18:00 之后员工加班补录的
    # 记录（work_date 仍是当天）不在里面；第二天这个点重算一遍才是终版——
    # 内容变了才补推「（终版）」，没变一条消息都不发。
    # 同时兜住"18:00 服务没起来、当天完全没推"：这是 MemoryJobStore 补不回来的。
    REPORT_FINAL_HOUR = int(os.getenv("REPORT_FINAL_HOUR", "8"))
    REPORT_FINAL_MINUTE = int(os.getenv("REPORT_FINAL_MINUTE", "30"))
    # 巡检时往前看几天找"没推成功的日报"，只汇总成一条运维告警，
    # 不自动往群里补推（否则一次宕机 5 天，群里会被 5 份旧日报淹没）
    REPORT_MISS_LOOKBACK_DAYS = int(os.getenv("REPORT_MISS_LOOKBACK_DAYS", "7"))

    # 失败即时告警：录用失败立刻推群，不等当天日报
    ALERT_ON_FAILURE = os.getenv("ALERT_ON_FAILURE", "1") == "1"
    # 告警最小间隔秒数：PS 故障时批量失败不会把群刷爆
    ALERT_MIN_INTERVAL_S = int(os.getenv("ALERT_MIN_INTERVAL_S", "5"))

    # 其他
    TZ = os.getenv("TZ", "Asia/Shanghai")
    ENABLE_SCHEDULER = os.getenv("ENABLE_SCHEDULER", "1") == "1"

    # 数据库备份：每天自动一份，保留最近 N 份；手动随时 python -m server.backup
    BACKUP_KEEP = int(os.getenv("BACKUP_KEEP", "10"))
    BACKUP_HOUR = int(os.getenv("BACKUP_HOUR", "3"))
    BACKUP_MINUTE = int(os.getenv("BACKUP_MINUTE", "30"))

    # 成品图镜像目录：留空 = 不镜像。指向另一块盘 / 另一台 NAS 的共享目录。
    # 数据库有备份而图片没有，等于只保住了索引——这才是最容易丢的东西。
    IMAGES_MIRROR_DIR = os.getenv("IMAGES_MIRROR_DIR", "").strip()

    # 图片占用告警阈值（GB）：超过就推一次群，一天最多一次，避免刷屏
    DISK_ALERT_GB = float(os.getenv("DISK_ALERT_GB", "20"))

    # 回收站保留期：软删除超过 N 天的记录连同图片彻底清理；0 = 不自动清理。
    # 与磁盘告警配合，避免"回收站永远不释放空间"。
    RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "90"))
    RETENTION_HOUR = int(os.getenv("RETENTION_HOUR", "3"))
    RETENTION_MINUTE = int(os.getenv("RETENTION_MINUTE", "50"))

    # 独立告警 webhook：不经过日报通道，避免通道权限/白名单故障时
    # 日报和运维告警一起静默。支持 generic / feishu / wecom / dingtalk。
    ALERT_WEBHOOK_URL = os.getenv("ALERT_WEBHOOK_URL", "").strip()
    ALERT_WEBHOOK_TYPE = os.getenv("ALERT_WEBHOOK_TYPE", "generic").strip().lower()

    # 业务时区：所有"今日"统计与日报日期的唯一依据，与容器 TZ 解耦。
    # 改这个等于改日期边界（例如换成 UTC 会让 08:00 前的记录算前一天）。
    BUSINESS_TIMEZONE = os.getenv("BUSINESS_TIMEZONE", "Asia/Shanghai").strip() or "Asia/Shanghai"

    # 日报/告警的出站通道名（bot/notifier.py 注册表）。默认空 = 未接入推送，
    # 日报只生成存档、不发送；接入通道后改这里，业务代码不用动。
    REPORT_SENDER = os.getenv("REPORT_SENDER", "").strip().lower()

    # 外部告警开关：备份失败 / 图片镜像失败 / 磁盘超阈值 / 定时日报推送失败时推群。
    # 复用日报的推送通道，没配就只记日志 + 落本地告警流水。
    ALERT_ON_OPS_FAILURE = os.getenv("ALERT_ON_OPS_FAILURE", "1") == "1"


def ensure_dirs() -> None:
    for path in (DATA_DIR, IMAGES_DIR, BACKUP_DIR):
        path.mkdir(parents=True, exist_ok=True)
