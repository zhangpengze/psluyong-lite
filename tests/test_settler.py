"""任务结算（settler）测试

守的是这条账：**生成出来的图，必须对应一条进到服务器或离线队列的记录**。

旧版把上报写在 GET /export/status 里当副作用，只有前端还在轮询时才发生。
员工生成完就关软件、切窗口、或前端 fetch 断掉，图躺在输出目录、后台一条
记录都没有，且事后查不出是谁做的哪一篇。所以这里的用例全部围绕"没人轮询"
和"进程被杀之后"这两个真实场景。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from client.sidecar import queue, reporter, settler
from client.sidecar.api_client import ServerError
from client.sidecar.config import ClientConfig

TASK_ID = "20261024-101010-abcd1234"


class FakeClient:
    def upload_limit_bytes(self):
        return 1024 * 1024

    def __init__(self, fail_status: int | None = None, payload: dict | None = None):
        self.fail_status = fail_status
        self.payload = payload or {}
        self.submitted: list[dict] = []
        self.events: list[dict] = []

    def submit_record(self, fields, image_path):
        if self.fail_status is not None:
            raise ServerError("服务器炸了", self.fail_status, self.payload)
        self.submitted.append({"fields": fields, "image": str(image_path) if image_path else None})
        return {"id": len(self.submitted)}

    def report_generation_event(self, event):
        if self.fail_status is not None:
            raise ServerError("服务器炸了", self.fail_status, self.payload)
        self.events.append(event)
        return {"event_id": event["event_id"]}


@pytest.fixture(autouse=True)
def _reset_settler():
    """_STARTED/_INFLIGHT 是模块级状态，用例之间必须归零"""
    settler._STARTED = False
    settler._INFLIGHT.clear()
    yield
    settler._STARTED = False
    settler._INFLIGHT.clear()


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    from client.sidecar import image_buffer

    root = tmp_path / "client"
    monkeypatch.setattr(image_buffer, "BUFFER_DIR", root / "buffer")
    root.mkdir()
    monkeypatch.setattr(settler, "app_data_dir", lambda: root)
    monkeypatch.setattr(queue, "QUEUE_DIR", root / "pending")
    monkeypatch.setattr(queue, "DEAD_DIR", root / "dead")
    return root


@pytest.fixture()
def cfg(monkeypatch):
    config = ClientConfig(server_url="http://192.168.1.10:8080", api_key="k", employee_name="张三")
    monkeypatch.setattr(settler, "load_config", lambda: config)
    return config


def make_task(root: Path, task_id: str = TASK_ID, **status_over) -> Path:
    """按 worker 的真实文件协议造一个"跑完了"的任务目录"""
    task_dir = root / "executions" / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    params = {
        "server_url": "http://192.168.1.10:8080",
        "author": "李四",
        "title": "深度学习",
        "template_id": "tpl-1.psd",
        "template_name": "中国收藏",
        "partner_name": "甲",
        "employee_name": "张三",
        "work_date": "2026-10-24",
    }
    (task_dir / "params.json").write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    status = {
        "state": "done",
        "success": True,
        "image_path": str(root / "out" / "李四.jpg"),
        "message": "",
        "warnings": [],
        "duration_ms": 5200,
    }
    status.update(status_over)
    (root / "out").mkdir(exist_ok=True)
    (root / "out" / "李四.jpg").write_bytes(b"test")
    (task_dir / "status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    return task_dir


def result_of(task_dir: Path) -> dict | None:
    path = task_dir / "result.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ========== 核心：没人轮询也必须报上去 ==========
def test_settles_task_that_nobody_polled(data_dir, cfg):
    """员工点完生成就把软件关了：下次启动对账要把它补报上去

    旧版这条记录不存在——上报只发生在 /export/status 里，没人轮询就没人报。
    """
    task_dir = make_task(data_dir)
    fake = FakeClient()

    counts = settler.settle_pending(lambda c: fake, cfg=cfg)

    assert counts["settled"] == 1 and counts["remaining"] == 0
    assert len(fake.submitted) == 1
    sent = fake.submitted[0]["fields"]
    assert sent["author"] == "李四"
    assert sent["template_name"] == "中国收藏"
    assert sent["work_date"] == "2026-10-24", "日期必须是生成那天，不是补报那天"
    assert sent["status"] == "success"
    assert fake.submitted[0]["image"].endswith("李四.jpg"), "图片要跟着记录一起上传"
    assert result_of(task_dir)["uploaded"] is True


def test_local_backup_happens_without_changing_upload_path(data_dir, cfg):
    backup_dir = data_dir / "archive"
    task_dir = make_task(data_dir)
    params_path = task_dir / "params.json"
    params = json.loads(params_path.read_text(encoding="utf-8"))
    params.update({"backup_enabled": True, "backup_dir": str(backup_dir)})
    params_path.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    fake = FakeClient()

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["uploaded"] is True
    assert fake.submitted[0]["image"].endswith("李四.jpg")
    archived = backup_dir / "2026年" / "10月" / "24日" / "甲" / "中国收藏" / "李四.jpg"
    assert archived.read_bytes() == b"test"


def test_backup_failure_does_not_block_offline_queue(data_dir, cfg):
    task_dir = make_task(data_dir)
    params_path = task_dir / "params.json"
    params = json.loads(params_path.read_text(encoding="utf-8"))
    params.update({"backup_enabled": True, "backup_dir": "relative-backup"})
    params_path.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    fake = FakeClient(fail_status=500)

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["queued"] is True
    assert any("自动备份失败" in warning for warning in payload["warnings"])
    assert len(queue.pending()) == 1


def test_backup_success_still_queues_original_for_retry(data_dir, cfg):
    backup_dir = data_dir / "archive"
    task_dir = make_task(data_dir)
    params_path = task_dir / "params.json"
    params = json.loads(params_path.read_text(encoding="utf-8"))
    params.update({"backup_enabled": True, "backup_dir": str(backup_dir)})
    params_path.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    fake = FakeClient(fail_status=500)

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["queued"] is True
    item = queue.load(queue.pending()[0])
    assert item and Path(item["buffered_image"]).read_bytes() == b"test"
    assert (backup_dir / "2026年" / "10月" / "24日" / "甲" / "中国收藏" / "李四.jpg").exists()


def test_polling_reports_the_same_psd_version_as_background_settlement(data_dir, cfg):
    from client.sidecar.executor import _map_final

    task = make_task(data_dir, template_version="a" * 64)
    status = _map_final(json.loads((task / "status.json").read_text(encoding="utf-8")))
    fake = FakeClient()
    settler.settle_task(TASK_ID, lambda c: fake, status=status, cfg=cfg)
    assert fake.submitted[0]["fields"]["template_version"] == "a" * 64


def test_settle_is_idempotent(data_dir, cfg):
    """对账跑两遍不能报两条：启动对账与后台兜底会反复扫同一个目录"""
    make_task(data_dir)
    fake = FakeClient()

    settler.settle_pending(lambda c: fake, cfg=cfg)
    settler.settle_pending(lambda c: fake, cfg=cfg)
    settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert len(fake.submitted) == 1


def test_settle_returns_cached_payload(data_dir, cfg):
    """result.json 同时是 /export/status 的响应缓存：内容必须一模一样"""
    make_task(data_dir)
    fake = FakeClient()

    first = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)
    second = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert first == second
    assert first["task_id"] == TASK_ID and first["finished"] is True


def test_running_task_is_left_alone(data_dir, cfg):
    """还在跑（没有 status.json）的任务不能被结算，更不能报一条空记录"""
    task_dir = data_dir / "executions" / TASK_ID
    task_dir.mkdir(parents=True)
    (task_dir / "params.json").write_text("{}", encoding="utf-8")
    (task_dir / "heartbeat").touch()
    fake = FakeClient()

    assert settler.settle_pending(lambda c: fake, cfg=cfg)["settled"] == 0
    assert fake.submitted == []
    assert result_of(task_dir) is None


# ========== 不该上报的三种终态 ==========
@pytest.mark.parametrize("state", ["cancelled", "uncertain", "timeout"])
def test_cancelled_and_uncertain_are_marked_but_not_reported(data_dir, cfg, state):
    """取消是"不想等了"、崩溃是"不知道成没成"，都不能算失败记录"""
    task_dir = make_task(data_dir, state=state, success=False, message="说明")
    fake = FakeClient()

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert fake.submitted == []
    assert result_of(task_dir) is not None, "必须留标记，否则每一轮扫描都会再看一遍"
    assert payload[state] is True


def test_hard_timeout_keeps_the_ps_warning(data_dir, cfg):
    """硬超时的提醒（PS 里可能留着没关的文档）必须传到界面上——

    那条提醒是"暂存盘不足"的唯一线索，丢了就等于没修。
    超时不报 failed：图可能已经导出来了，报失败会让失败率多一条假数据。
    """
    warn = "生成被强制中止：Photoshop 里可能留下这个模板的未保存文档"
    make_task(data_dir, state="timeout", success=False, message="等了 5 分钟还没结束", warnings=[warn])
    fake = FakeClient()

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["uncertain"] is True
    assert fake.submitted == []
    assert payload["warnings"] == [warn]


def test_worker_exception_is_reported_as_diagnostic(data_dir, cfg):
    """worker 抛错（state=error）以前根本没人报，客户端整批坏掉时后台一片安静"""
    make_task(data_dir, state="error", success=False, message="生成模块异常: COM 调用失败")
    fake = FakeClient()

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert fake.submitted == []
    assert fake.events[0]["outcome"] == "faulted"
    assert "COM 调用失败" in fake.events[0]["message"]
    assert payload["ok"] is False
    assert payload["diagnostic_queued"] is False


def test_failed_export_replay_preserves_original_error(data_dir, cfg):
    make_task(data_dir, success=False, image_path="", message="缺少占位文字")
    offline = FakeClient(fail_status=0)
    pending = settler.settle_task(TASK_ID, lambda c: offline, cfg=cfg)
    assert pending["diagnostic_queued"] and not pending["uploaded"]
    assert len(list((data_dir / "diagnostics").glob("*.json"))) == 1
    assert not queue.pending() and not queue.dead_letters()


# ========== 断网 / 磁盘故障 ==========
def test_offline_record_lands_in_queue_and_counts_as_settled(data_dir, cfg):
    """连不上服务器：记录进离线队列，任务算结算（不会丢），且不重复提交"""
    stamp = "2026-10-24T02:03:15+00:00"
    task_dir = make_task(data_dir, generated_at=stamp)
    fake = FakeClient(fail_status=0)

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["queued"] is True and payload["uploaded"] is False
    items = queue.pending()
    assert len(items) == 1
    queued = queue.load(items[0])
    assert queued["fields"]["author"] == "李四"
    assert queued["fields"]["generated_at"] == stamp
    assert queued["image_path"].endswith("李四.jpg"), "断网时图片路径必须一起留下"
    assert result_of(task_dir)["queued"] is True

    assert settler.settle_pending(lambda c: fake, cfg=cfg)["settled"] == 0


def test_queue_write_failure_keeps_task_unsettled(data_dir, cfg, monkeypatch):
    """队列也写不进去（磁盘满）时绝不能标已结算，否则这条记录真的没了"""
    task_dir = make_task(data_dir)
    fake = FakeClient(fail_status=0)

    def boom(*_a, **_kw):
        raise OSError("磁盘已满")

    monkeypatch.setattr(queue, "enqueue", boom)

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["unsettled"] is True
    assert payload["finished"] is True, "前端不能再无限轮询下去"
    assert "图片在" in payload["error"], "必须把图片路径告诉员工"
    assert result_of(task_dir) is None
    assert settler.unsettled_task_ids() == [TASK_ID], "留给下一轮重试"


def test_failed_export_with_diagnostic_error_does_not_claim_image_exists(data_dir, cfg, monkeypatch):
    make_task(data_dir, success=False, image_path="", message="模板缺少文字图层")

    def boom(*_a, **_kw):
        raise OSError("磁盘已满")

    monkeypatch.setattr(reporter, "submit_diagnostic", boom)
    payload = settler.settle_task(TASK_ID, lambda c: FakeClient(fail_status=0), cfg=cfg)
    assert payload["diagnostic_queued"] is True and "模板缺少文字图层" in payload["error"]
    assert not payload.get("image_path") and "图片已生成" not in payload["error"]


def test_diagnostic_queue_flushes_when_only_diagnostics_exist(data_dir, cfg):
    event = {
        "event_id": "a" * 32, "outcome": "faulted", "phase": "open",
        "error_code": "TEMPLATE.OPEN_FAILED", "message": "打不开",
    }
    root = data_dir / "diagnostics"
    root.mkdir()
    (root / "a.json").write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")

    fake = FakeClient()
    result = settler.settle_pending(lambda c: fake, cfg=cfg)

    assert result["settled"] == 0
    assert fake.submitted == [], "诊断补传不能提交投稿"
    assert any(item["event_id"] == "a" * 32 for item in fake.events)
    assert not (root / "a.json").exists()


def test_diagnostic_queue_is_scoped_to_server_and_employee(data_dir, cfg):
    event = {
        "event_id": "b" * 32, "outcome": "faulted", "phase": "open",
        "error_code": "TEMPLATE.OPEN_FAILED", "employee_name": cfg.employee_name,
        "server_url": cfg.server_url,
    }
    root = data_dir / "diagnostics"
    root.mkdir()
    (root / "b.json").write_text(json.dumps(event, ensure_ascii=False), encoding="utf-8")
    fake = FakeClient()
    other = ClientConfig(server_url="http://other", api_key="k", employee_name="张三")
    assert reporter.flush_diagnostics(other, lambda _cfg: fake)["sent"] == 0
    assert not fake.events and (root / "b.json").exists()
    assert reporter.flush_diagnostics(cfg, lambda _cfg: fake)["sent"] == 1
    assert fake.events[0]["event_id"] == event["event_id"]
    assert "server_url" not in fake.events[0]


def test_diagnostic_queue_quarantines_permanent_rejection_and_continues(data_dir, cfg):
    root = data_dir / "diagnostics"
    root.mkdir(parents=True)
    for name in ("a", "b"):
        (root / f"{name}.json").write_text(json.dumps({
            "event_id": f"{ord(name) - 96}" * 32, "outcome": "faulted",
        }), encoding="utf-8")

    class RejectFirst(FakeClient):
        def __init__(self):
            super().__init__()
            self.rejected = False

        def report_generation_event(self, event):
            if not self.rejected:
                self.rejected = True
                raise ServerError("无效诊断", 422)
            return super().report_generation_event(event)

    fake = RejectFirst()
    result = reporter.flush_diagnostics(cfg, lambda _cfg: fake)
    assert result["sent"] == 1 and result["remaining"] == 0
    assert (root / "a.json.rejected").is_file()
    assert not (root / "b.json").exists()


def test_diagnostic_queue_temp_failure_rotates_head_without_losing_it(data_dir, cfg):
    root = data_dir / "diagnostics"
    root.mkdir(parents=True)
    (root / "a.json").write_text(json.dumps({"event_id": "a" * 32}), encoding="utf-8")
    fake = FakeClient(fail_status=500)
    result = reporter.flush_diagnostics(cfg, lambda _cfg: fake)
    assert result["sent"] == 0 and result["remaining"] == 1
    assert (root / "~retry-a.json").is_file()


@pytest.mark.parametrize("status", [400, 409, 422])
def test_rejected_image_kept_once_after_restart(data_dir, cfg, status):
    make_task(data_dir)
    fake = FakeClient(fail_status=status, payload={"duplicate": "false"})
    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)
    assert payload["ok"] and payload["dead_lettered"]
    assert not any(payload[key] for key in ("queued", "uploaded", "duplicate"))
    settler.settle_pending(lambda c: fake, cfg=cfg)
    letter, = queue.dead_letters()
    assert Path(queue.load(letter)["buffered_image"]).is_file()


def test_duplicate_409_counts_as_already_reported(data_dir, cfg):
    """上一次其实报成功了、只是没来得及写 result.json（进程被杀）：
    服务端返回 409 duplicate，必须按已上报收尾，否则永远收不了尾"""
    make_task(data_dir)
    fake = FakeClient(fail_status=409, payload={"duplicate": True})

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["duplicate"] is True
    assert payload["queued"] is False
    assert queue.pending() == [], "已经报过的记录不能再进补传队列"
    assert result_of(data_dir / "executions" / TASK_ID) is not None


def test_duplicate_409_keeps_server_record_id(data_dir, cfg):
    make_task(data_dir)
    fake = FakeClient(fail_status=409, payload={
        "duplicate": True, "data": {"id": 17},
    })
    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)
    assert payload["record_id"] == 17
    assert payload["duplicate"] is True


def test_same_attempt_without_record_id_is_not_marked_synced(data_dir, cfg):
    """新服务端明确为同任务重放却不给编号，不能静默当成已同步。"""
    make_task(data_dir)
    fake = FakeClient(fail_status=409, payload={
        "duplicate": True, "same_attempt": True, "data": {},
    })
    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)
    assert payload["duplicate"] is False and payload["dead_lettered"] is True
    assert queue.dead_letters()


def test_idempotency_conflict_goes_to_dead_letter(data_dir, cfg):
    make_task(data_dir)
    fake = FakeClient(fail_status=409, payload={
        "duplicate": True, "code": "RECORD.IDEMPOTENCY_CONFLICT",
    })
    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)
    assert payload["duplicate"] is False and payload["dead_lettered"] is True
    assert queue.dead_letters()


def test_deleted_original_is_not_treated_as_live_sync(data_dir, cfg):
    make_task(data_dir)
    fake = FakeClient(fail_status=409, payload={
        "duplicate": True, "same_attempt": True, "deleted": True,
        "data": {"id": 17, "has_image": True},
    })
    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)
    assert payload["duplicate"] is False and payload["dead_lettered"] is True


# ========== 待补报清单 ==========
def test_unsynced_only_counts_old_enough_tasks(data_dir, cfg):
    """刚跑完、正在结算的不算"待补报"，否则界面每次生成完闪一下"""
    task_dir = make_task(data_dir)

    assert settler.unsettled_task_ids() == [TASK_ID]
    assert settler.unsettled_task_ids(min_age_s=60) == []

    settler.settle_task(TASK_ID, lambda c: FakeClient(), cfg=cfg)
    assert settler.unsettled_task_ids() == [], "结算完就从清单里消失"


def test_startup_recovers_task_killed_without_any_terminal_file(data_dir, cfg):
    task_dir = make_task(data_dir)
    (task_dir / "status.json").unlink()
    (task_dir / "result.json").unlink(missing_ok=True)
    old = time.time() - 301
    import os
    os.utime(task_dir / "params.json", (old, old))
    assert settler.unsettled_task_ids() == []

    assert settler.recover_orphaned_tasks(cfg) == 1
    status = json.loads((task_dir / "status.json").read_text(encoding="utf-8"))
    assert status["state"] == "uncertain" and status["success"] is False
    assert settler.unsettled_task_ids() == [TASK_ID]


# ========== 后台兜底线程 ==========
def test_background_settler_settles_without_any_poll(data_dir, cfg):
    """前端彻底不问的时候（组件卸载/窗口关了），后台线程自己把账结掉"""
    stop = threading.Event()
    fake = FakeClient()
    assert settler.start_settler(lambda c: fake, interval=0.05, stop=stop) is True

    # 线程起来之后才有任务跑完——模拟"运行中前端不轮询"
    task_dir = make_task(data_dir)

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and result_of(task_dir) is None:
        time.sleep(0.02)
    stop.set()

    assert fake.submitted, "后台结算没跟上，这条记录就丢了"
    assert result_of(task_dir)["uploaded"] is True


def test_start_settler_only_once(data_dir, cfg):
    """重复启动会变成两个线程抢同一批任务，必须只启一次"""
    stop = threading.Event()
    try:
        assert settler.start_settler(lambda c: FakeClient(), interval=5, stop=stop) is True
        assert settler.start_settler(lambda c: FakeClient(), interval=5, stop=stop) is False
    finally:
        stop.set()


def test_startup_reconcile_reports_what_it_found(data_dir, cfg, caplog):
    """启动对账要留下日志：员工报"昨天的记录没了"时能查到补了几条"""
    task_dir = make_task(data_dir)
    stop = threading.Event()
    try:
        with caplog.at_level("INFO", logger=settler.__name__):
            settler.start_settler(lambda c: FakeClient(), interval=5, stop=stop)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and (
                result_of(task_dir) is None or "启动对账" not in caplog.text
            ):
                time.sleep(0.02)
    finally:
        stop.set()
    assert result_of(task_dir) is not None, "启动对账没把上一轮的任务补上"
    assert "启动对账" in caplog.text


# ========== 装配：main() 必须真的把结算拉起来 ==========
def test_sidecar_main_starts_task_settler(monkeypatch):
    """这一行被重构掉，前面所有兜底（启动对账 + 后台扫描）就都不存在了。

    main() 会真的探测默认端口；开发客户端正在运行时不能因此误报失败，
    这个用例只验证装配，不验证端口占用（后者有独立测试）。
    """
    from types import SimpleNamespace

    from client.sidecar import server as sc_server

    started: list = []
    monkeypatch.setattr(settler, "start_settler", lambda f, **kw: started.append(f) is None or True)
    monkeypatch.setattr(sc_server, "_attach_file_logger", lambda _name: None)
    monkeypatch.setattr(sc_server, "create_sidecar", lambda: SimpleNamespace(run=lambda **_kw: None))
    monkeypatch.setattr(sc_server, "probe_port", lambda _port: "")

    sc_server.main()

    assert started, "sidecar 启动时没有拉起任务结算：关窗丢记录的问题会原样回来"


def test_429_on_settle_keeps_the_record_in_the_offline_queue(data_dir, cfg):
    """服务端限流（429）不是"这条数据有问题"，必须入队而不是丢掉

    服务端刚给 `POST /api/v1/records` 加了上传闸门，429 从此是正常路径上会出现
    的一种回答。侧边这里如果按"业务拒绝"处理，员工那张图对应的记录就永久没了——
    而图还在输出目录里躺着，谁也不会发现少了一条。
    """
    make_task(data_dir)
    fake = FakeClient(fail_status=429)

    payload = settler.settle_task(TASK_ID, lambda c: fake, cfg=cfg)

    assert payload["uploaded"] is False
    assert payload["queued"] is True
    assert len(queue.pending()) == 1, "429 之后记录必须留在本地队列里"
    assert "429" in payload["upload_message"]
    item = queue.load(queue.pending()[0])
    assert item["blocked_reason"], "受阻原因要落盘，界面才能告诉员工在等什么"


def test_settle_task_ignores_illegal_task_id(data_dir, cfg):
    """结算入口也要挡：这个函数是路由与后台扫描共用的"""
    assert settler.settle_task("../../x", lambda c: FakeClient(), cfg=cfg) is None


def test_uploading_a_record_does_not_flush_the_offline_queue(data_dir, cfg, monkeypatch):
    """结算路径不顺带补传。

    上报成功后"顺手"跑一遍整批补传：积压一多，前端轮询 /export/status 会被
    拖到超时，员工看到"生成失败"再点一次；补传抛异常还会把刚上传成功的这条
    标成未结算。补传另有主窗启动、60 秒轮询、手动按钮三个触发点，不缺这一处。
    """
    from client.sidecar import reporter

    queue.enqueue({"author": "旧记录", "title": "昨天没传上去的"}, None)
    flushed: list = []
    monkeypatch.setattr(queue, "flush", lambda client: flushed.append(client) or queue.empty_result())

    client = FakeClient()
    image = data_dir / "test.jpg"
    image.write_bytes(b"test")
    payload = reporter.submit_fields(
        cfg, {"author": "李四", "title": "深度学习"}, str(image), True, lambda _cfg: client
    )

    assert payload["uploaded"] is True and client.submitted
    assert flushed == [], "结算路径不该触发补传"
    assert "flushed" not in payload, "没有任何读取方的字段不该再下发"


def test_origin_isolation_and_delivery_receipt(data_dir, cfg):
    make_task(data_dir)
    other = ClientConfig(server_url="http://other", employee_name=cfg.employee_name)
    client = FakeClient()
    assert not settler.settle_pending(lambda _: client, other)["settled"]
    assert not client.submitted
    assert settler.settle_task(TASK_ID, lambda _: FakeClient(0), cfg=cfg)["queued"]
    for wrong in (other, ClientConfig(server_url=cfg.server_url, employee_name="其他")):
        assert queue.flush(client, wrong)["sent"] == 0
        assert len(queue.pending()) == 1 and not client.submitted
    assert queue.flush(client, cfg)["sent"] == 1
    result = settler.settle_task(TASK_ID, lambda _: client, cfg=cfg)
    assert result["uploaded"] and not result["queued"] and len(client.submitted) == 1


def test_missing_image_never_sent(data_dir, cfg):
    make_task(data_dir, image_path=str(data_dir / "missing.jpg"))
    client = FakeClient()
    result = settler.settle_task(TASK_ID, lambda _: client, cfg=cfg)
    assert not client.submitted and not result["ok"] and "图片缺失" in result["error"]
    assert len(queue.dead_letters()) == 1
    (data_dir / "missing.jpg").touch()
    queue.retry_dead(cfg)
    assert queue.flush(client, cfg)["sent"] == 0 and not client.submitted
    (data_dir / "missing.jpg").write_bytes(b"restored")
    queue.retry_dead(cfg)
    assert queue.flush(client, cfg)["sent"] == 1
    recovered = settler.settle_task(TASK_ID, lambda _: client, cfg=cfg)
    assert recovered["ok"] and recovered["uploaded"] and not recovered["dead_lettered"]
    assert recovered["image_name"] == "missing.jpg" and not recovered["error"]


def test_reassign_pending_task_after_server_change(data_dir, cfg):
    from client.sidecar import queue_origins

    folder = make_task(data_dir)
    previous = cfg.server_url
    cfg.server_url = "http://new"
    assert not settler.unsettled_task_ids(cfg=cfg)
    assert queue_origins.origins(cfg) == [{"source": previous, "count": 1}]
    queue_origins.reassign(cfg, dict(source=previous, count=1, employee=cfg.employee_name,
                                    target=cfg.server_url, confirmed=True))
    assert settler.unsettled_task_ids(cfg=cfg) == [folder.name]


# ========== 仅本机使用（未配置服务器） ==========

def test_local_only_submit_queues_without_network(data_dir, monkeypatch):
    """没填服务器 = 本机模式：不发任何网络请求，记录直接入队并提示去向"""
    local = ClientConfig(server_url="", api_key="", employee_name="张三")
    monkeypatch.setattr(settler, "load_config", lambda: local)
    image = data_dir / "out.jpg"
    image.write_bytes(b"img")

    def no_client(_cfg):
        raise AssertionError("未配置服务器时不能创建/使用网络客户端")

    payload = reporter.submit_fields(
        local, {"author": "李四", "title": "深度学习"}, str(image), True, no_client
    )
    assert payload["ok"] and payload["queued"] and not payload["uploaded"]
    assert "未连接服务器" in payload["upload_message"]
    assert len(queue.pending()) == 1
    item = queue.load(queue.pending()[0])
    assert item["server_url"] == "" and item["buffered_image"], "本机模式也要留图副本"


def test_local_only_factory_loopback_counts_as_unconfigured(data_dir, monkeypatch):
    """出厂回环默认值等同没填：不能把记录发向员工自己的电脑"""
    local = ClientConfig(server_url="http://127.0.0.1:8080", api_key="k", employee_name="张三")
    monkeypatch.setattr(settler, "load_config", lambda: local)
    image = data_dir / "out.jpg"
    image.write_bytes(b"img")
    payload = reporter.submit_fields(
        local, {"author": "李四", "title": "t"}, str(image), True,
        lambda _cfg: pytest.fail("回环默认值不能发起网络请求"),
    )
    assert payload["queued"] and len(queue.pending()) == 1


def test_local_only_flush_and_diagnostics_stay_local(data_dir, monkeypatch):
    """本机模式下补传/诊断都不发请求，积压原样保留"""
    local = ClientConfig(server_url="", employee_name="张三")
    monkeypatch.setattr(settler, "load_config", lambda: local)
    queue.enqueue({"author": "a", "title": "b", "status": "success"}, None, cfg=local)
    root = data_dir / "diagnostics"
    root.mkdir()
    (root / ("c" * 32 + ".json")).write_text(
        json.dumps({"event_id": "c" * 32, "outcome": "faulted"}), encoding="utf-8")

    result = queue.flush(lambda _cfg: pytest.fail("不能发请求"), local)
    assert result["sent"] == 0 and result["remaining"] == 1
    diag = reporter.flush_diagnostics(local, lambda _cfg: pytest.fail("不能发请求"))
    assert diag == {"sent": 0, "remaining": 1}


def test_local_records_auto_upload_after_first_connect(data_dir, cfg, monkeypatch):
    """本机模式攒下的记录，首次填好服务器后自动补传，不需要手动转移"""
    local = ClientConfig(server_url="", employee_name=cfg.employee_name)
    monkeypatch.setattr(settler, "load_config", lambda: local)
    image = data_dir / "local.jpg"
    image.write_bytes(b"img")
    reporter.submit_fields(
        local, {"author": "李四", "title": "本机时期", "status": "success"},
        str(image), True, lambda _cfg: pytest.fail("不能发请求"),
    )
    # 员工在设置里填好地址和密钥（cfg fixture 即已配置状态）
    from client.sidecar import queue_origins

    assert queue_origins.origins(cfg) == [], "空来源的本机记录不该要求手动确认转移"
    client = FakeClient()
    assert queue.flush(client, cfg)["sent"] == 1
    assert client.submitted[0]["fields"]["title"] == "本机时期"
