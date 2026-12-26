"""系统状态卡：组件行渲染、备份/归档/磁盘/维护的分档口径。

覆盖这些「不测就不知道哪天坏」的点：
  - 全部组件行都在，文案随真实信号变（没有备份 → 红色"还没有数据库备份"）
  - 备份 36 小时分档：新鲜=绿、过期=琥珀、没有=红
  - 日报归档按业务时区检查存档
  - 图片存储：阈值 80% 预警、超阈值异常，文案带阈值
  - 状态缓存跨用例要清，否则后一个用例看到前一个的环境
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta

import pytest

from server.app import status as status_mod


@pytest.fixture(autouse=True)
def _clear_caches():
    """概览缓存与状态缓存都要清：状态数据 30 秒 TTL，会串用例。

    状态缓存的初始键（at/ttl/data）是代码依赖的不变量，只能重置不能 clear。
    """
    status_mod._CACHE.update(at=0.0, ttl=0.0, data=None)
    yield
    status_mod._CACHE.update(at=0.0, ttl=0.0, data=None)


@pytest.fixture()
def sys_dirs():
    """清空并返回测试用的备份 / 图片目录。

    图片目录必须清：test_web 的上传用例会往 IMAGES_DIR 落真实文件，
    不清的话"图片 N 张"的数会被别的文件污染（全量跑才能暴露，隔离跑不出来）。
    """
    from server.app.config import BACKUP_DIR, IMAGES_DIR

    for d in (BACKUP_DIR, IMAGES_DIR):
        d.mkdir(parents=True, exist_ok=True)
    for f in BACKUP_DIR.glob("*.db.gz"):
        f.unlink()
    for f in IMAGES_DIR.rglob("*"):
        if f.is_file():
            f.unlink()
    return {"backup": BACKUP_DIR, "images": IMAGES_DIR}


def _fake_backup(dirs, age_hours: float):
    path = dirs["backup"] / f"app-{datetime.now():%Y%m%d-%H%M%S}.db.gz"
    path.write_bytes(b"x")
    mtime = datetime.now() - timedelta(hours=age_hours)
    os.utime(path, (mtime.timestamp(), mtime.timestamp()))
    return path


def _rows(client):
    with client.application.app_context():
        return status_mod.system_status()["rows"]


# ---------- 渲染 ----------

def test_all_component_rows_render(admin_client, clean_db, sys_dirs):
    html = admin_client.get("/data-health").get_data(as_text=True)
    assert "系统状态" in html
    assert "操作日志" in html
    for label in ("后台服务", "数据库", "数据库备份", "日报归档", "图片存储",
                  "图片镜像", "定时维护", "年度归档"):
        assert label in html
    assert "图片对账" not in html  # 对账功能已按需求移除
    assert html.count('class="sys-row"') == 8


def test_empty_project_without_backup_is_not_an_alert(admin_client, clean_db, sys_dirs):
    rows = _rows(admin_client)
    assert rows["backup"]["status"] == "off"
    assert "尚无录用记录" in rows["backup"]["detail"]
    html = admin_client.get("/data-health").get_data(as_text=True)
    assert "sys-dot off" in html
    assert "系统状态" not in admin_client.get("/dashboard").get_data(as_text=True)


def test_backup_missing_after_first_record_is_red(admin_client, clean_db, sys_dirs, app):
    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        db.session.add(
            Record(
                work_date=date.today(),
                employee_name="张三",
                template_name="模板A",
                journal_name="模板A",
                author="作者",
                title="标题",
                status="success",
            )
        )
        db.session.commit()
    rows = _rows(admin_client)
    assert rows["backup"]["status"] == "bad"
    assert "还没有数据库备份" in rows["backup"]["detail"]
    assert "系统状态 1 项需关注" in admin_client.get("/dashboard").get_data(as_text=True)


def test_service_row_shows_uptime(admin_client, clean_db, sys_dirs):
    rows = _rows(admin_client)
    assert rows["service"]["status"] == "ok"
    assert "已运行" in rows["service"]["detail"] or "刚启动" in rows["service"]["detail"]
    assert "运行源码" in rows["service"]["detail"]


def test_service_row_warns_when_development_source_changed(admin_client, clean_db, sys_dirs, monkeypatch):
    monkeypatch.setattr(
        "server.app.runtime.current_source_matches",
        lambda: False,
    )
    rows = status_mod.system_status()["rows"]
    assert rows["service"]["status"] == "warn"
    assert "磁盘代码已变更，需重启" in rows["service"]["detail"]


def test_database_row_shows_records(admin_client, clean_db, app, sys_dirs):
    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        db.session.add(
            Record(
                work_date=date.today(),
                employee_name="张三",
                template_name="模板A", journal_name="模板A",
                partner_name="代理甲",
                author="作者",
                title="标题",
                status="success",
            )
        )
        db.session.commit()
    rows = _rows(admin_client)
    assert "1 条" in rows["database"]["detail"]


# ---------- 备份分档 ----------

def test_fresh_backup_is_ok(admin_client, clean_db, sys_dirs):
    _fake_backup(sys_dirs, age_hours=2)
    rows = _rows(admin_client)
    assert rows["backup"]["status"] == "ok"
    assert "最后备份 2 小时前" in rows["backup"]["detail"]


def test_stale_backup_is_warn(admin_client, clean_db, sys_dirs):
    _fake_backup(sys_dirs, age_hours=48)
    rows = _rows(admin_client)
    assert rows["backup"]["status"] == "warn"
    assert "最后备份 2 天前" in rows["backup"]["detail"]


@pytest.mark.parametrize("enabled,content,expected", [
    (False, None, "off"), (True, None, "warn"), (True, {"total": 1}, "ok"),
])
def test_report_row_checks_archive_only(app, clean_db, monkeypatch, enabled, content, expected):
    monkeypatch.setattr("server.app.config.Config.ENABLE_SCHEDULER", enabled)
    day = status_mod._due_day()
    from server.app.db import db
    from server.app.models import ReportRevision

    with app.app_context():
        ReportRevision.query.delete()
        if content is not None:
            db.session.add(ReportRevision(kind="day", start=day, end=day, snapshot=content))
            db.session.commit()
        row = status_mod._report_row()
    assert row["status"] == expected
    assert "推送" not in row["detail"]


@pytest.mark.parametrize(
    "hour,minute,days_back",
    [(17, 59, 1), (18, 0, 0), (18, 30, 0), (9, 0, 1)],
)
def test_report_row_checks_the_day_that_should_be_archived(monkeypatch, hour, minute, days_back):
    from server.app.config import Config

    monkeypatch.setattr(Config, "DAILY_REPORT_HOUR", 18)
    monkeypatch.setattr(Config, "DAILY_REPORT_MINUTE", 0)
    now = datetime(2026, 10, 24, hour, minute)
    assert status_mod._due_day(now) == date(2026, 10, 24 - days_back)


# ---------- 图片存储分档 ----------

def test_images_under_threshold_is_ok(admin_client, clean_db, sys_dirs, monkeypatch):
    from server.app.config import Config

    (sys_dirs["images"] / "a.jpg").write_bytes(b"x" * 1024)
    monkeypatch.setattr(Config, "DISK_ALERT_GB", 20)
    rows = _rows(admin_client)
    assert rows["images"]["status"] == "ok"
    assert "阈值 20 GB" in rows["images"]["detail"]
    assert "图片文件 1 个（含原图与缩略图）" in rows["images"]["detail"]


def test_images_near_threshold_is_warn(admin_client, clean_db, sys_dirs, monkeypatch):
    from server.app.config import Config

    size = 1024
    (sys_dirs["images"] / "big.jpg").write_bytes(b"x" * size)
    monkeypatch.setattr(Config, "DISK_ALERT_GB", 1.1 * size / 1024**3)
    rows = _rows(admin_client)
    assert rows["images"]["status"] == "warn"


def test_images_over_threshold_is_bad(admin_client, clean_db, sys_dirs, monkeypatch):
    from server.app.config import Config

    (sys_dirs["images"] / "big.jpg").write_bytes(b"x" * 1024)
    # 阈值约 107 字节，稳稳小于文件的 1024 字节
    # （曾写成 0.000001 GB≈1073 字节，比文件还大，永远测不到异常档）
    monkeypatch.setattr(Config, "DISK_ALERT_GB", 0.0000001)
    rows = _rows(admin_client)
    assert rows["images"]["status"] == "bad"


# ---------- 接口形状 ----------

# ---------- 单行取数失败不能拖垮整张卡 ----------

@pytest.mark.parametrize(
    "row_name",
        ["database", "backup", "report", "images", "mirror", "maintenance", "archive", "service"],
)
def test_one_broken_row_degrades_only_itself(client, clean_db, sys_dirs, monkeypatch, row_name):
    """任一行取数抛错 → 该行变红并带原因，其余四行照常。

    回归的是 _database_row 里 `Record.query.count()` 没有 try/except：
    WAL 高峰期一次锁冲突就能让整张卡和 /api/v1/stats/overview 一起 500，
    而"系统好不好"恰恰是故障时最该打得开的那一页。
    """

    def boom(*_a, **_kw):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(status_mod, f"_{row_name}_row", boom)
    rows = _rows(client)

    assert set(rows) == {
        "service", "database", "backup", "report", "images",
        "mirror", "maintenance", "archive",
    }
    broken = rows[row_name]
    assert broken["status"] == "bad"
    assert "取数失败" in broken["detail"] and "RuntimeError" in broken["detail"]
    assert "database is locked" in broken["error"]
    for other in set(rows) - {row_name}:
        assert rows[other]["status"] != "bad" or "取数失败" not in rows[other]["detail"]


def test_broken_row_still_renders_dashboard(admin_client, clean_db, sys_dirs, monkeypatch):
    monkeypatch.setattr(
        status_mod, "_images_row", lambda: (_ for _ in ()).throw(OSError("stale handle"))
    )
    resp = admin_client.get("/data-health")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "取数失败" in html, "降级原因要露在页面上，否则运维看不出是磁盘还是数据库"


def test_data_health_shows_system_status_and_dashboard_alerts_admin(
    admin_client, clean_db, sys_dirs, app
):
    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        db.session.add(
            Record(
                work_date=date.today(),
                employee_name="张三",
                template_name="模板A",
                journal_name="模板A",
                author="作者",
                title="标题",
                status="success",
            )
        )
        db.session.commit()
    health = admin_client.get("/data-health").get_data(as_text=True)
    assert 'id="system-status"' in health
    assert health.count('class="sys-row"') == 8
    assert "还没有数据库备份" in health

    dashboard = admin_client.get("/dashboard").get_data(as_text=True)
    assert 'class="ac-system-alert bad"' in dashboard
    assert 'class="nav-alert bad"' in dashboard
    assert "系统状态 1 项需关注" in dashboard


def test_healthy_system_status_does_not_show_alert(admin_client, clean_db, sys_dirs):
    _fake_backup(sys_dirs, age_hours=1)
    dashboard = admin_client.get("/dashboard").get_data(as_text=True)
    assert "系统状态" not in dashboard
    assert 'class="nav-alert' not in dashboard


def test_status_attention_ignores_unconfigured_components():
    summary = status_mod.attention_summary({
        "rows": {
            "service": {"status": "ok"},
            "backup": {"status": "warn"},
            "report": {"status": "off"},
        }
    })
    assert summary == {"bad": 0, "warn": 1, "count": 1, "tone": "warn"}


def test_safe_row_passes_through_healthy_builder():
    assert status_mod._safe_row("x", lambda: {"status": "ok", "detail": "fine"}) == {
        "status": "ok",
        "detail": "fine",
    }


def test_archive_failure_state_is_visible_even_without_batch(app, clean_db, monkeypatch):
    from server.app.services import ops_state

    with app.app_context():
        ops_state.mark("archive", ok=False, detail="Permission denied")
        row = status_mod._archive_row()
        assert row["status"] == "bad"
        assert "最近归档失败" in row["detail"]
        assert "Permission denied" in row["detail"]


def test_archive_success_does_not_clear_missing_review(app, clean_db, monkeypatch):
    """已存在待核对批次时，不能因某次执行返回而亮成绿色。"""
    from server.app.db import db
    from server.app.models import ArchiveRun
    from server.app.services import ops_state

    with app.app_context():
        status_mod._CACHE.update(at=0.0, ttl=0.0, data=None)
        db.session.add(ArchiveRun(year=2025, status="needs_review", expected_records=1, missing_records=1))
        db.session.commit()
        ops_state.mark("archive", ok=True, detail="temporary")
        row = status_mod._archive_row()
        assert row["status"] == "warn"
        assert "缺失 1" in row["detail"]


# ---------- 图片镜像 / 定时维护（替代原群告警的站内展示） ----------

def test_mirror_unconfigured_is_off_not_alert(app, clean_db, monkeypatch):
    from server.app.config import Config

    monkeypatch.setattr(Config, "IMAGES_MIRROR_DIR", "")
    with app.app_context():
        row = status_mod._mirror_row()
    assert row["status"] == "off"
    assert "未配置镜像目录" in row["detail"]


def test_mirror_failure_is_red_with_context(app, clean_db, monkeypatch):
    from server.app.config import Config
    from server.app.services import ops_state

    monkeypatch.setattr(Config, "IMAGES_MIRROR_DIR", "mirror-out")
    with app.app_context():
        ops_state.mark("mirror", ok=False, detail="复制 5 · 失败 3")
        row = status_mod._mirror_row()
    assert row["status"] == "bad"
    assert "最近镜像失败" in row["detail"] and "失败 3" in row["detail"]


def test_mirror_success_is_ok(app, clean_db, monkeypatch):
    from server.app.config import Config
    from server.app.services import ops_state

    monkeypatch.setattr(Config, "IMAGES_MIRROR_DIR", "mirror-out")
    with app.app_context():
        ops_state.mark("mirror", ok=True, detail="复制 5 · 失败 0")
        row = status_mod._mirror_row()
    assert row["status"] == "ok"


def test_maintenance_failure_is_red_with_task_name(app, clean_db):
    from server.app.services import ops_state

    with app.app_context():
        ops_state.mark("data_health", ok=False, detail="RuntimeError: locked")
        row = status_mod._maintenance_row()
    assert row["status"] == "bad"
    assert "每日数据对账" in row["detail"] and "RuntimeError" in row["detail"]


def test_maintenance_all_ok(app, clean_db):
    from server.app.services import ops_state

    with app.app_context():
        for task, _label in status_mod._MAINTENANCE_TASKS:
            ops_state.mark(task, ok=True, detail="done")
        row = status_mod._maintenance_row()
    assert row["status"] == "ok"
