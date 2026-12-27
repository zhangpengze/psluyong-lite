"""员工客户端 sidecar 测试

worker 子进程与服务器提交都打桩，验证 sidecar 自己的编排逻辑：
参数校验、启动/轮询协议、忙时拒绝、离线入队、补传、路径穿越防护。
worker 文件协议本身的真实性由 test_executor.py 用真子进程覆盖。
"""

from __future__ import annotations

import io
import json
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from client.sidecar import server as sidecar_server
from client.sidecar.api_client import ServerError
from client.sidecar.config import ClientConfig, load_config, save_config
from client.sidecar.executor import Executor


# 一个假 worker：按 FAKE_WORKER_RESULT 环境变量决定写什么终态。
# 走真实文件协议（params.json / status.json），只把 COM 调用换掉。
FAKE_WORKER = r"""
import json, os, sys
from pathlib import Path

task_dir = Path(sys.argv[-1])
params = json.loads((task_dir / "params.json").read_text(encoding="utf-8"))
result = os.environ.get("FAKE_WORKER_RESULT", "success")
out = Path(params["output_dir"])
out.mkdir(parents=True, exist_ok=True)

if result == "crash":
    sys.exit(2)

if result == "success":
    img = out / "fake.jpg"
    img.write_bytes(b"fakejpg")
    status = {
        "state": "done", "success": True, "image_path": str(img),
        "message": "", "warnings": ["图层「标题」字体不可用"], "duration_ms": 5200,
    }
else:
    status = {
        "state": "done", "success": False, "image_path": "",
        "message": "Photoshop 未运行，请先启动 Photoshop 再点执行",
        "warnings": [], "duration_ms": 100,
    }
(task_dir / "status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
"""


@pytest.fixture()
def sc():
    app = sidecar_server.create_sidecar()
    app.config.update(TESTING=True)
    return app.test_client()


@pytest.fixture()
def configured(tmp_path):
    """配好客户端 + 本机已有一个可用模板（模板归员工本机管）"""
    template_dir = tmp_path / "templates"
    template_dir.mkdir(parents=True, exist_ok=True)
    (template_dir / "tpl-1.psd").write_bytes(PSD_HEAD)

    cfg = ClientConfig(
        server_url="http://192.168.1.10:8080",
        api_key="k",
        employee_name="张三",
        output_dir=str(tmp_path),
        template_dir=str(template_dir),
        partners=["甲", "乙"],
    )
    save_config(cfg)
    return cfg


def _stub_worker(monkeypatch) -> None:
    def spawn(self, task_dir):
        return subprocess.Popen(
            [sys.executable, "-c", FAKE_WORKER, str(task_dir)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    monkeypatch.setattr(Executor, "_spawn_worker", spawn)


def _poll_final(sc, task_id: str, timeout_s: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        data = sc.get(f"/export/status?task_id={task_id}").get_json()
        if data.get("finished"):
            return data
        assert data["state"] == "running"
        time.sleep(0.2)
    raise AssertionError(f"{timeout_s}s 内未出终态")


def _poll_until(sc, url: str, predicate, timeout_s: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = sc.get(url).get_json()
        if predicate(last):
            return last
        time.sleep(0.1)
    raise AssertionError(f"{timeout_s}s 内未满足条件，最后响应: {last}")


class FakeClient:
    """替身：记录提交内容，可配置是否失败"""

    def __init__(self, fail_status: int | None = None):
        self.fail_status = fail_status
        self.submitted: list[dict] = []
        self.events: list[dict] = []
        self.list_calls: list[tuple] = []
        self.filter_calls: list[dict] = []
        # 业务日期：测试可改成固定值，验证"以服务端为准"
        self.today = None

    def health(self):
        return self.fail_status is None

    def business_today(self, *, timeout=3):
        from datetime import date

        return self.today or date.today()

    def submit_record(self, fields, image_path):
        if self.fail_status is not None:
            raise ServerError("服务器炸了", self.fail_status)
        self.submitted.append({"fields": fields, "image": str(image_path) if image_path else None})
        return {"id": len(self.submitted)}

    def report_generation_event(self, event):
        if self.fail_status is not None:
            raise ServerError("服务器炸了", self.fail_status)
        self.events.append(event)
        return {"event_id": event["event_id"]}

    def list_journals(self):
        return [{"id": 1, "name": "中国烹饪"}]

    def rename_journal(self, old, name):
        self.renamed = (old, name)
        return {"ok": True, "renamed": True}

    def upload_limit_bytes(self) -> int:
        return 63 * 1024 * 1024

    def upload_limit_mb(self) -> float:
        return 63.0

    def list_records(self, employee, size=60, start="", end="", page=1, **filters):
        self.list_calls.append((employee, size, start, end, page))
        self.filter_calls.append(filters)
        return {
            "items": [{"id": 1, "author": "李四", "title": "深度学习"}],
            "total": 42,
            "page": page,
            "pages": 1,
            "size": size,
        }


def test_status_endpoint(sc, configured, monkeypatch):
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    data = sc.get("/status").get_json()
    assert data["ok"] is True
    assert data["config"]["employee_name"] == "张三"
    assert data["pending"] == 0


def test_status_exposes_blocked_queue_reason(sc, configured, monkeypatch, tmp_path):
    """配置受阻（401/403/404）的积压必须在 /status 里露出来

    旧版补传把这些记录直接删掉：界面"待补传 3 条"变 0，看着像补传成功，
    员工永远不会去检查 API Key。现在记录保留 + 给出原因，底栏才能提示。
    """
    from client.sidecar import queue

    monkeypatch.setattr(queue, "QUEUE_DIR", tmp_path / "pending")
    monkeypatch.setattr(queue, "DEAD_DIR", tmp_path / "dead")
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    queue.enqueue({"author": "张三"}, None, blocked_reason="HTTP 401: API Key 无效")

    data = sc.get("/status").get_json()

    assert data["pending"] == 1
    assert data["pending_blocked"] == 1
    assert "401" in data["blocked_reason"]


def test_config_roundtrip(sc):
    resp = sc.post("/config", json={"employee_name": "李四", "jpg_quality": 8})
    assert resp.status_code == 200
    assert load_config().employee_name == "李四"
    assert load_config().jpg_quality == 8


def test_status_survives_corrupt_config(sc, monkeypatch, tmp_path):
    """配置文件被手工改坏（或写一半断电）时，接口不能整体 500。

    旧行为：`{"output_dir": 123}` 一路 AttributeError，/status /config /export
    全部 500，界面只剩"本地服务连接失败"，重启无效、界面上修不回来。
    """
    from client.sidecar import config as cfgmod

    path = tmp_path / "broken" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"output_dir": 123,', encoding="utf-8")  # 半截 JSON
    monkeypatch.setattr(cfgmod, "CONFIG_PATH", path)
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())

    resp = sc.get("/status")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["config"]["output_dir"] == ClientConfig().output_dir
    assert "损坏" in data["config_recovered"]

    # 坏文件还在（留档），并且已经写回一份能用的
    assert list(path.parent.glob("config.broken-*.json"))
    assert json.loads(path.read_text(encoding="utf-8"))["output_dir"]


def test_config_post_repairs_wrong_type_field(sc, monkeypatch, tmp_path):
    """手改出 `{"employee_name": 5}` 之后，设置页保存必须能把配置救回来"""
    from client.sidecar import config as cfgmod

    path = tmp_path / "typed" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"employee_name": 5, "api_key": "k1"}), encoding="utf-8")
    monkeypatch.setattr(cfgmod, "CONFIG_PATH", path)

    resp = sc.post("/config", json={"employee_name": "王五"})
    assert resp.status_code == 200
    saved = load_config()
    assert saved.employee_name == "王五"
    assert saved.api_key == "k1", "改一个字段不能把没坏的字段冲掉"


def test_config_post_refuses_when_file_temporarily_unreadable(sc, monkeypatch, tmp_path):
    """文件被别的程序占着时，宁可让员工点重试，也不能拿默认值回写"""
    from client.sidecar import config as cfgmod

    path = tmp_path / "busy" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"api_key": "k1"}), encoding="utf-8")
    monkeypatch.setattr(cfgmod, "CONFIG_PATH", path)
    monkeypatch.setattr(cfgmod, "_read_text_with_retry", lambda _p: (None, "共享冲突", True))

    resp = sc.post("/config", json={"employee_name": "王五"})
    assert resp.status_code == 503
    assert "稍后重试" in resp.get_json()["error"]
    assert json.loads(path.read_text(encoding="utf-8"))["api_key"] == "k1"


def test_queue_details_only_show_current_employee(sc, configured, monkeypatch):
    from client.sidecar import queue

    monkeypatch.setattr(queue, "dead_letters", lambda: [])
    monkeypatch.setattr(queue, "pending", lambda: list(range(12)))
    monkeypatch.setattr(queue, "load", lambda i: {
        "server_url": configured.server_url,
        "fields": {"employee_name": "其他人" if i == 0 else "张三", "title": f"文章{i}"}
    })
    first = sc.get("/queue/details").get_json()
    assert first["pages"] == 2 and len(first["items"]) == 10
    assert "文章0" not in first["items"][0]["title"]
    assert sc.get("/queue/details?page=2").get_json()["items"][0]["title"] == "文章11"


def test_export_requires_fields(sc, configured):
    assert sc.post("/export", json={"author": "a", "title": "b"}).status_code == 400  # 缺模板
    assert sc.post("/export", json={"template_id": "t", "title": "b"}).status_code == 400  # 缺作者


def test_environment_does_not_generate(sc, configured, monkeypatch):
    from client.sidecar import environment

    monkeypatch.setattr(environment.conn_test, "probe", lambda *_: {
        "server_reachable": True, "key_ok": False, "message": "密钥不正确"})
    monkeypatch.setattr(environment, "check_ps", lambda _: "自动化连接已验证")
    monkeypatch.setattr(Executor, "start", lambda *_: pytest.fail("不能启动生成"))
    rows = sc.post("/environment").json["checks"]
    assert len(rows) == 6 and [r["name"] for r in rows if not r["ok"]] == ["身份验证"]
    assert not sc.post("/config", json={"author_placeholder": "标题"}).json["ok"]
    assert not sc.post("/config", json={"title_placeholder": ""}).json["ok"]
    assert load_config().author_placeholder == configured.author_placeholder
    with environment.probe_lock:
        assert sc.post("/environment").status_code == 409


def test_export_requires_employee_name(sc, tmp_path):
    save_config(ClientConfig(employee_name="", output_dir=str(tmp_path)))
    resp = sc.post("/export", json={"template_id": "t", "author": "a", "title": "b"})
    assert resp.status_code == 400
    assert "姓名" in resp.get_json()["error"]


def test_export_success_uploads(sc, configured, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)

    start = sc.post(
        "/export",
        json={"template_id": "tpl-1.psd", "author": "李四", "title": "深度学习", "partner_name": "甲"},
    ).get_json()
    assert start["ok"] is True and start["state"] == "started"

    data = _poll_final(sc, start["task_id"])
    assert data["ok"] is True
    assert data["uploaded"] is True
    assert data["queued"] is False
    assert data["duration_ms"] == 5200
    assert data["warnings"] == ["图层「标题」字体不可用"]

    opened = []
    monkeypatch.setattr("os.startfile", opened.append, raising=False)
    action = {"task_id": start["task_id"], "action": "open"}
    assert sc.post("/export/image", json=action).get_json()["ok"]
    assert opened == [Path(configured.output_dir) / "fake.jpg"]
    assert not sc.post("/export/image", json={**action, "task_id": "missing"}).get_json()["ok"]
    assert len(opened) == 1

    from types import SimpleNamespace
    from PIL import Image

    Image.new("RGB", (8, 8), "white").save(opened[0])
    clipboard = {}
    monkeypatch.setitem(sys.modules, "win32clipboard", SimpleNamespace(
        OpenClipboard=lambda: None, CloseClipboard=lambda: None, EmptyClipboard=clipboard.clear,
        CF_DIB=8, SetClipboardData=clipboard.__setitem__,
    ))
    assert sc.post("/export/image", json={**action, "action": "copy"}).get_json()["ok"]
    assert int.from_bytes(clipboard[8][:4], "little") == 40
    with Image.open(io.BytesIO(clipboard[8])) as copied:
        assert copied.size == (8, 8)
        assert copied.convert("RGB").getpixel((4, 4)) == (255, 255, 255)

    sent = fake.submitted[0]["fields"]
    assert sent["author"] == "李四"
    assert sent["status"] == "success"
    assert sent["template_name"] == "tpl-1"  # 模板名取文件名（去扩展名）
    assert sent["template_id"] == "tpl-1.psd"

    # 终态幂等：重复轮询拿到同一份 result.json，不会重复上报
    again = sc.get(f"/export/status?task_id={start['task_id']}").get_json()
    assert again == data
    assert len(fake.submitted) == 1


def test_export_local_only_queues_without_server(sc, configured, monkeypatch, tmp_path):
    """未配置服务器：填了姓名就能出图，记录进本机队列，不发网络请求"""
    from client.sidecar import queue

    monkeypatch.setattr(queue, "QUEUE_DIR", tmp_path / "pending")
    monkeypatch.setattr(queue, "DEAD_DIR", tmp_path / "dead")
    cfg = ClientConfig(
        server_url="", api_key="", employee_name="张三",
        output_dir=configured.output_dir, template_dir=configured.template_dir,
    )
    save_config(cfg)
    monkeypatch.setattr(
        sidecar_server, "_client",
        lambda c: pytest.fail("未配置服务器不能创建网络客户端") if c.server_url else FakeClient(),
    )
    _stub_worker(monkeypatch)

    start = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"}).get_json()
    assert start["ok"] is True
    data = _poll_final(sc, start["task_id"])
    assert data["ok"] and data["queued"] and not data["uploaded"]
    assert "未连接服务器" in data["upload_message"]
    assert sc.get("/queue").get_json()["pending"] == 1


def test_status_and_history_report_unconfigured_server(sc, configured, monkeypatch, tmp_path):
    """/status 区分"没配置"与"连不上"；/history 未配置时给本机模式标记而不是报错"""
    from client.sidecar import queue

    monkeypatch.setattr(queue, "QUEUE_DIR", tmp_path / "pending")
    monkeypatch.setattr(queue, "DEAD_DIR", tmp_path / "dead")
    save_config(ClientConfig(server_url="", employee_name="张三",
                             output_dir=configured.output_dir, template_dir=configured.template_dir))
    status = sc.get("/status").get_json()
    assert status["server_configured"] is False and status["server_reachable"] is False

    history = sc.get("/history").get_json()
    assert history["server_unconfigured"] is True and history["items"] == []

    # 配好服务器后 /status 恢复探测语义
    save_config(configured)
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    status = sc.get("/status").get_json()
    assert status["server_configured"] is True and status["server_reachable"] is True


def test_setup_wizard_done_persists_in_config(sc, configured):
    """新手引导完成标记落盘 config.json：重启后不再弹"""
    assert sc.get("/config").get_json()["config"]["setup_wizard_done"] is False
    resp = sc.post("/config", json={"setup_wizard_done": True}).get_json()
    assert resp["ok"] is True
    assert load_config().setup_wizard_done is True
    assert sc.post("/config", json={"setup_wizard_done": "yes"}).status_code == 400


def test_export_local_completion_reuses_settled_result(sc, configured, monkeypatch):
    """local=1 先释放本机成品，后台结算完成后应直接返回缓存结果。"""
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)

    start = sc.post(
        "/export",
        json={"template_id": "tpl-1.psd", "author": "李四", "title": "深度学习"},
    ).get_json()
    task_id = start["task_id"]

    local = _poll_until(sc, f"/export/status?task_id={task_id}&local=1", lambda data: data.get("local_complete"))
    assert local["finished"] is True
    assert local["syncing"] is True
    assert local["image_name"] == "fake.jpg"

    final = _poll_until(sc, f"/export/status?task_id={task_id}&local=1", lambda data: data.get("uploaded"))
    assert final["uploaded"] is True
    assert "local_complete" not in final
    assert len(fake.submitted) == 1


def test_export_ps_failure_is_diagnostic_not_submission(sc, configured, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)
    monkeypatch.setenv("FAKE_WORKER_RESULT", "fail")

    start = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"}).get_json()
    data = _poll_final(sc, start["task_id"])
    assert data["ok"] is False
    assert "Photoshop 未运行" in data["error"]
    assert fake.submitted == []
    assert fake.events[0]["outcome"] == "faulted"
    assert "Photoshop 未运行" in fake.events[0]["message"]


def test_export_offline_goes_to_queue(sc, configured, monkeypatch):
    fake = FakeClient(fail_status=0)  # 0 = 连不上
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)

    start = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"}).get_json()
    data = _poll_final(sc, start["task_id"])
    assert data["ok"] is True
    assert data["queued"] is True
    assert data["uploaded"] is False
    assert sc.get("/queue").get_json()["pending"] == 1


def test_export_rejects_second_click_while_running(sc, configured, monkeypatch):
    """COM 只能单任务：第一个任务没结束，第二次点击必须立刻得到 409 而不是排队"""
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)

    def slow_spawn(self, task_dir):
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    monkeypatch.setattr(Executor, "_spawn_worker", slow_spawn)

    first = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"}).get_json()
    assert first["ok"] is True

    second = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"})
    assert second.status_code == 409
    assert second.get_json()["busy"] is True


def test_export_uncertain_when_worker_crashes(sc, configured, monkeypatch):
    """worker 硬崩（退出无终态）：报"结果未知"，绝不假成功"""
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)
    monkeypatch.setenv("FAKE_WORKER_RESULT", "crash")

    start = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"}).get_json()
    data = _poll_final(sc, start["task_id"])
    assert data["ok"] is False
    assert data["uncertain"] is True
    assert "结果未知" in data["error"]
    # 崩溃的任务不知道成没成，不能上报假记录
    assert fake.submitted == []


def test_preview_endpoint_removed(sc, configured, tmp_path):
    """成品预览灯箱已下线，配套的本地图片读取接口不再暴露（避免任意文件读取面）"""
    inside = tmp_path / "ok.jpg"
    inside.write_bytes(b"ok")
    assert sc.get("/preview", query_string={"path": str(inside)}).status_code in (404, 405)


# ========== 本机模板（员工上传，不经服务器）==========
PSD_HEAD = struct.pack(">4sH6xHIIHH", b"8BPS", 1, 3, 1, 1, 8, 3) + bytes(12 + 2 + 3)


def _upload(sc, name: str, payload: bytes = PSD_HEAD):
    return sc.post(
        "/templates/upload",
        data={"files": [(io.BytesIO(payload), name)]},
        content_type="multipart/form-data",
    ).get_json()


def test_templates_list_from_local_dir(sc, configured):
    data = sc.get("/templates").get_json()

    assert data["ok"] is True
    assert [i["name"] for i in data["items"]] == ["tpl-1"]
    assert data["items"][0]["filename"] == "tpl-1.psd"


def test_templates_warns_when_dir_empty(sc, configured):
    (Path(configured.template_dir) / "tpl-1.psd").unlink()

    data = sc.get("/templates").get_json()

    assert data["items"] == []
    assert "还没有" in data["warning"]


def test_upload_keeps_chinese_name(sc, configured):
    result = _upload(sc, "中国收藏.psd")

    assert result["ok"] is True
    assert result["saved"] == ["中国收藏.psd"]
    # 中文不能被清成 "psd"：模板名就是下拉框里的标签
    assert "中国收藏" in [i["name"] for i in result["items"]]


@pytest.mark.parametrize("broken", [b"8BPS", PSD_HEAD[:26], PSD_HEAD[:26] + b"\xff" * 30,
                                     PSD_HEAD[:4] + b"\0\2" + PSD_HEAD[6:]])
def test_invalid_psd_rejected_on_upload_and_export(sc, configured, broken):
    assert not _upload(sc, "损坏.psd", broken)["ok"]
    (Path(configured.template_dir) / "tpl-1.psd").write_bytes(broken)
    response = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"})
    assert "PSD" in response.get_json()["error"]


def test_task_disk_full_blocks_export(sc, configured, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("client.sidecar.file_ops.shutil.disk_usage", lambda path: SimpleNamespace(
        free=0 if path.name == "executions" else 100 * 1024 * 1024
    ))
    response = sc.post("/export", json={"template_id": "tpl-1.psd", "author": "a", "title": "b"})
    assert "任务" in response.get_json()["error"]


def test_write_probe_hang_returns_error_not_stuck(tmp_path, monkeypatch):
    """目录写探针被内核挂住（安全软件拦截）时必须限时给出可读错误，
    而不是把 /export 请求线程无限期押给一次文件系统调用。"""
    from client.sidecar import file_ops

    def hang(path, result):
        time.sleep(30)

    monkeypatch.setattr(file_ops, "_probe_create_delete", hang)
    started = time.monotonic()
    with pytest.raises(ServerError) as excinfo:
        file_ops.check_writable_dir(tmp_path, "成品保存目录", timeout_s=0.3)
    assert time.monotonic() - started < 5
    assert "信任区" in str(excinfo.value)


def test_write_probe_denied_reports_error_code(tmp_path, monkeypatch):
    """探针建不了文件（拒绝访问）时错误信息带错误码与安全软件指引。"""
    from client.sidecar import file_ops

    def denied(path, result):
        result["error"] = 5

    monkeypatch.setattr(file_ops, "_probe_create_delete", denied)
    with pytest.raises(ServerError) as excinfo:
        file_ops.check_writable_dir(tmp_path, "成品保存目录")
    assert "5" in str(excinfo.value)
    assert "安全软件" in str(excinfo.value)


def test_write_probe_real_dir_passes_and_leaves_no_probe(tmp_path):
    """正常目录探针通过，且不留下探针文件。"""
    from client.sidecar import file_ops

    file_ops.check_writable_dir(tmp_path, "成品保存目录")
    assert list(tmp_path.iterdir()) == []


def test_ps_probe_denied_surfaces_error_code(monkeypatch):
    """PS 探针拒绝访问（退出码 5）时，界面必须能看到错误码与安全软件指引，
    而不是笼统一句"检查安装和授权"——两项检测同时挂时员工该先查信任区。"""
    from types import SimpleNamespace

    from client.sidecar import environment

    monkeypatch.setattr(environment, "_resolve_ps", lambda cfg: SimpleNamespace(
        override_missing=False, version="25.12.4"))
    monkeypatch.setattr(environment.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=5, stderr="Windows 拒绝访问 Photoshop。\n"))
    with pytest.raises(ServerError) as excinfo:
        environment.check_ps(SimpleNamespace(ps_progid=""))
    text = str(excinfo.value)
    assert "错误码 5" in text and "信任区" in text


def test_ps_probe_failure_keeps_human_readable_reason(monkeypatch):
    """非拒绝访问的失败要把探针给出的人话带上屏；探针没留话才用兜底文案。"""
    from types import SimpleNamespace

    from client.sidecar import environment

    monkeypatch.setattr(environment, "_resolve_ps", lambda cfg: SimpleNamespace(
        override_missing=False, version=""))
    monkeypatch.setattr(environment.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stderr="Photoshop 配置错误，自动化组件没有正常启动\n"))
    with pytest.raises(ServerError) as excinfo:
        environment.check_ps(SimpleNamespace(ps_progid=""))
    assert "配置错误" in str(excinfo.value)

    monkeypatch.setattr(environment.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stderr=""))
    with pytest.raises(ServerError) as excinfo:
        environment.check_ps(SimpleNamespace(ps_progid=""))
    assert "手动打开 Photoshop" in str(excinfo.value)


def test_upload_rejects_fake_psd(sc, configured):
    result = _upload(sc, "假装是模板.psd", b"not really a psd")

    assert result["ok"] is False
    assert any("不是 PSD" in e for e in result["errors"])
    assert not (Path(configured.template_dir) / "假装是模板.psd").exists()


def test_upload_rejects_wrong_extension(sc, configured):
    result = _upload(sc, "图片.jpg", PSD_HEAD)

    assert result["ok"] is False
    assert any("只支持" in e for e in result["errors"])


def test_upload_same_name_does_not_overwrite(sc, configured):
    """重复上传不该悄悄顶掉已有模板，自动加序号"""
    first = _upload(sc, "中国收藏.psd")
    second = _upload(sc, "中国收藏.psd")

    assert first["saved"] == ["中国收藏.psd"]
    assert second["saved"] == ["中国收藏(2).psd"]
    names = [i["filename"] for i in second["items"]]
    assert "中国收藏.psd" in names and "中国收藏(2).psd" in names


def test_upload_then_assign_journals_and_visibility(sc, configured):
    result = _upload_multiple(sc, ["中国烹饪.psd", "中国烹饪2026-5-7月.psd"])
    assert result["ok"] is True
    assert len(result["saved"]) == 2
    # 新上传的 PSD 一律登记为「待归属」：期刊留空、默认不展示。
    # 上传接口写进 config 的就是 {"journal": "", "show": False}，响应里的
    # items 必须与磁盘一致。旧实现回的是写盘前的 cfg，于是刚上传的模板
    # 在设置页显示成 journal=文件名、已勾选展示，刷新一次又变回未归属；
    # 而主界面下拉（只取 show 且 journal 非空）其实根本没有它。
    by_name = {i["filename"]: i for i in result["items"]}
    for filename in result["saved"]:
        assert by_name[filename]["journal"] == ""
        assert by_name[filename]["show"] is False
    # 主界面下拉只取「已指定期刊且勾选展示」的模板，新上传的不该出现在里面。
    # fixture 里还有升级前就存在的 PSD，它们保持原行为，所以只断言本次上传的。
    visible = {i["filename"] for i in sc.get("/templates/visible").get_json()["items"]}
    assert not visible & set(result["saved"])
    for filename in result["saved"]:
        saved = sc.post("/templates/settings", json={
            "filename": filename, "journal": "中国烹饪", "show": filename == "中国烹饪.psd",
        }).get_json()
        assert saved["ok"] is True
    by_name = {i["filename"]: i for i in saved["items"]}
    assert by_name["中国烹饪.psd"]["show"] is True
    assert by_name["中国烹饪2026-5-7月.psd"]["show"] is False
    assert by_name["中国烹饪2026-5-7月.psd"]["journal"] == "中国烹饪"


def _upload_multiple(sc, names):
    return sc.post(
        "/templates/upload",
        data={"files": [(io.BytesIO(PSD_HEAD), name) for name in names]},
        content_type="multipart/form-data",
    ).get_json()


def test_journal_presets_are_local_add_rename_remove(sc, configured, monkeypatch):
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    added = sc.post("/templates/journals/preset", json={"action": "add", "name": "中国烹饪"}).get_json()
    assert added["ok"] is True and added["presets"] == ["中国烹饪"]
    renamed = sc.post("/templates/journals/preset", json={
        "action": "rename", "old": "中国烹饪", "name": "中国烹饪（新版）",
    }).get_json()
    assert renamed["presets"] == ["中国烹饪（新版）"]
    removed = sc.post("/templates/journals/preset", json={"action": "remove", "old": "中国烹饪（新版）"}).get_json()
    assert removed["presets"] == []


def test_renaming_preset_syncs_server_and_existing_psd_assignment(sc, configured, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _upload(sc, "中国烹饪.psd")
    sc.post("/templates/journals/preset", json={"action": "add", "name": "中国烹饪"})
    saved = sc.post("/templates/settings", json={
        "filename": "中国烹饪.psd", "journal": "中国烹饪", "show": True,
    }).get_json()
    assert saved["ok"] is True
    renamed = sc.post("/templates/journals/preset", json={
        "action": "rename", "old": "中国烹饪", "name": "中国烹饪2026-5-7月",
    }).get_json()
    assert renamed["presets"] == ["中国烹饪2026-5-7月"]
    assert fake.renamed == ("中国烹饪", "中国烹饪2026-5-7月")
    item = next(item for item in renamed["items"] if item["filename"] == "中国烹饪.psd")
    assert item["journal"] == "中国烹饪2026-5-7月"


def test_delete_template_removes_file(sc, configured):
    _upload(sc, "要删的.psd")

    result = sc.post("/templates/delete", json={"name": "要删的.psd"}).get_json()

    assert result["ok"] is True
    assert "要删的" not in [i["name"] for i in result["items"]]
    assert not (Path(configured.template_dir) / "要删的.psd").exists()
    assert "要删的.psd" not in load_config().template_catalog


def test_delete_blocks_path_traversal(sc, configured):
    resp = sc.post("/templates/delete", json={"name": "../config.json"})

    assert resp.status_code == 400
    assert (Path(configured.template_dir).parent / "config.json").parent.exists()


def test_export_fails_when_template_missing(sc, configured, monkeypatch):
    """模板被删掉后再点执行，要给明确提示而不是进 PS 里报错"""
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())

    resp = sc.post("/export", json={"template_id": "不存在.psd", "author": "a", "title": "b"})

    assert resp.status_code == 200
    assert resp.get_json()["ok"] is False
    assert "模板" in resp.get_json()["error"]


# ========== 合作代理（本机配置）==========
def test_partners_come_from_local_config(sc, configured):
    """名单存在本机，断网也能选——不能再依赖服务器"""
    data = sc.get("/dicts").get_json()

    assert data["grouped"]["partner"] == ["甲", "乙"]


def test_partners_saved_trimmed_and_deduped(sc, configured):
    sc.post("/config", json={"partners": [" 华东出版社 ", "南方文化", "", "华东出版社", "  "]}).get_json()

    partners = sc.get("/dicts").get_json()["grouped"]["partner"]

    assert partners == ["华东出版社", "南方文化"], "空行与重复项要在保存时收口"


def test_normalize_path_collapses_duplicate_separators():
    """设置页粘贴常带双斜杠；折叠时不能动 UNC 路径"""
    from client.sidecar.config import _normalize_path

    assert _normalize_path("C://Program Files//Adobe//PS.exe") == r"C:/Program Files/Adobe/PS.exe"
    assert _normalize_path("E:/psluyong-lite//out") == "E:/psluyong-lite/out"
    assert _normalize_path(r"\\nas\share\\dir") == r"\\nas\share\\dir"  # UNC 原样保留
    assert _normalize_path("") == ""


# ========== 记录日期与历史区间 ==========
def test_export_carries_generation_date(sc, configured, monkeypatch):
    """生成当天的日期随记录上报：离线隔天补传不能算到补传那天"""
    from datetime import date

    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)

    start = sc.post(
        "/export", json={"template_id": "tpl-1.psd", "author": "李四", "title": "深度学习"}
    ).get_json()
    _poll_final(sc, start["task_id"])

    assert fake.submitted[0]["fields"]["work_date"] == date.today().isoformat()


def test_history_uses_server_business_date(sc, configured, monkeypatch):
    """员工机时钟/时区不对时，"今天"必须以服务端业务日期为准"""
    from datetime import date

    fake = FakeClient()
    fake.today = date(2026, 1, 2)
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)

    data = sc.get("/history?range=7").get_json()

    assert data["today"] == "2026-01-02"
    assert data["end"] == "2026-01-02", "区间终点也要按服务端日期算"


def test_history_passes_journal_and_journal_time_filters(sc, configured, monkeypatch):
    """所属期刊与期刊时间是两个独立筛选项，sidecar 必须原样透传。"""
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    data = sc.get(
        "/history?range=all&journal_name=教育研究&journal_time=教育研究2026年第5期&facets=1"
    ).get_json()
    assert data["ok"] is True
    assert fake.filter_calls[-1]["journal_name"] == "教育研究"
    assert fake.filter_calls[-1]["journal_time"] == "教育研究2026年第5期"


def test_history_range_drives_window_and_total(sc, configured, monkeypatch):
    """服务端默认只给近 7 天：客户端必须显式传区间，并把 total 透传上去"""
    from datetime import date, timedelta

    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    today = date.today()

    data = sc.get("/history?range=30").get_json()
    assert data["total"] == 42, "total 要透传，否则界面只能显示本页条数"
    employee, size, start, end, page = fake.list_calls[-1]
    assert employee == "张三"
    assert size == 50, "默认每页 50，翻页交给前端"
    assert page == 1
    assert start == (today - timedelta(days=29)).isoformat()
    assert end == today.isoformat()

    sc.get("/history?range=all&page=3&size=100")
    employee, size, start, end, page = fake.list_calls[-1]
    assert start == "2000-01-01", "全部区间要绕开服务端默认的 7 天窗口"
    assert (page, size) == (3, 100), "分页参数必须透传给服务端"

    sc.get("/history?range=abc")
    assert fake.list_calls[-1][2] == (today - timedelta(days=6)).isoformat(), "非法值回退近 7 天"

    sc.get("/history?range=today")
    assert fake.list_calls[-1][2] == today.isoformat(), "今天 = 起止都是今天"
    assert fake.list_calls[-1][3] == today.isoformat()


def test_history_custom_range_and_echo(sc, configured, monkeypatch):
    """员工手选日期：起止照传，并且要回显"真正生效"的区间。

    回显不是装饰：只填起始日时结束日由服务端补成今天，界面上必须让员工看见
    到底查到哪天，否则"我明明选了 9 月 1 日，为什么出来 60 条"没法解释。
    """
    from datetime import date, timedelta

    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    today = date.today()

    data = sc.get("/history?range=custom&start=2026-09-01&end=2026-09-30").get_json()
    assert fake.list_calls[-1][2] == "2026-09-01"
    assert fake.list_calls[-1][3] == "2026-09-30"
    assert (data["start"], data["end"]) == ("2026-09-01", "2026-09-30")
    assert data["size"] == 50, "默认每页 50；跨度不再决定固定条数"

    # 只填起始日 → 补到今天
    data = sc.get("/history?range=custom&start=2026-09-01").get_json()
    assert (data["start"], data["end"]) == ("2026-09-01", today.isoformat())

    # 只填结束日 → 就只看那一天（员工的直觉是"到 9 月 30 日为止的那批"，
    # 但起止都不给会变成全量查询，所以单边缺省一律收窄）
    data = sc.get("/history?range=custom&end=2026-09-30").get_json()
    assert (data["start"], data["end"]) == ("2026-09-30", "2026-09-30")

    # 起止写反 → 自动纠正，不返回空列表
    data = sc.get("/history?range=custom&start=2026-09-30&end=2026-09-01").get_json()
    assert (data["start"], data["end"]) == ("2026-09-01", "2026-09-30")

    # 两头都不给 / 脏值 → 当没筛，退回近 7 天（不能把列表清空）
    for q in ("?range=custom", "?range=custom&start=xx&end=yy"):
        data = sc.get(f"/history{q}").get_json()
        assert data["range"] == "7"
        assert data["start"] == (today - timedelta(days=6)).isoformat()

    # 长跨度也按页取，默认 50；不再出现"跨度大就固定拉 200 条"的硬截断
    data = sc.get("/history?range=custom&start=2026-01-01&end=2026-09-30").get_json()
    assert data["size"] == 50
    data = sc.get("/history?range=custom&start=2026-01-01&end=2026-09-30&size=200&page=2").get_json()
    assert data["size"] == 200 and data["page"] == 2


# ========== 跨站请求与 Origin 校验 ==========
def test_cross_site_write_rejected(sc, configured):
    """带外站 Origin 的写请求必须 403：CORS 挡不住请求被执行"""
    evil = sc.post("/config", json={"employee_name": "黑客"}, headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403
    assert load_config().employee_name == "张三", "被拒的请求不能改到配置"

    ok = sc.post("/config", json={"employee_name": "李四"}, headers={"Origin": "tauri://localhost"})
    assert ok.status_code == 200
    assert load_config().employee_name == "李四"

    # 本机程序（curl / worker）不带 Origin，要放行
    assert sc.post("/config", json={"employee_name": "王五"}).status_code == 200


def test_cross_site_read_is_not_rejected(sc, configured, monkeypatch):
    """只拦写：GET 不拦（读的是本机自己的数据，且白名单响应头已挡住外站读取）"""
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    assert sc.get("/status", headers={"Origin": "http://evil.example"}).status_code == 200


# ========== 版本与诊断 ==========
def test_status_exposes_version_and_log_dir(sc, configured, monkeypatch):
    """员工报障时靠这两个字段确认装的哪一版、日志在哪"""
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    data = sc.get("/status").get_json()

    assert data["version"] == sidecar_server.__version__
    assert data["log_dir"].endswith("logs")


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="打开日志目录走 os.startfile，POSIX 上没有该函数（客户端只跑 Windows）",
)
def test_open_log_dir_uses_fixed_path(sc, configured, monkeypatch):
    """日志目录由服务端固定，不接受参数——不能变成任意目录打开器"""
    import os

    from client.sidecar.config import app_data_dir

    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(str(p)), raising=False)

    assert sc.post("/logs/open").get_json()["ok"] is True
    assert opened == [str(app_data_dir() / "logs")]


# ========== 成品图命名规则 ==========
def _export_params(sc, configured, monkeypatch) -> dict:
    """跑一次假生成，取 worker 实际读到的 params.json"""
    from client.sidecar.config import app_data_dir

    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _stub_worker(monkeypatch)

    start = sc.post(
        "/export", json={"template_id": "tpl-1.psd", "author": "李四", "title": "深度学习"}
    ).get_json()
    task_dir = app_data_dir() / "executions" / start["task_id"]
    params = json.loads((task_dir / "params.json").read_text(encoding="utf-8"))
    _poll_final(sc, start["task_id"])  # 收尾，别留后台 worker
    return params


def test_export_passes_filename_rule(sc, configured, monkeypatch):
    """设置里选的命名规则要一路传到 worker"""
    sc.post("/config", json={"filename_rule": "author"})

    assert _export_params(sc, configured, monkeypatch)["filename_rule"] == "author"


def test_export_bad_filename_rule_falls_back(sc, configured, monkeypatch):
    """config.json 被手工改坏时，sidecar 收口不让非法值进 worker"""
    cfg = load_config()
    cfg.filename_rule = "../../evil"
    save_config(cfg)  # 绕过 /config 直接落盘，模拟员工手改了配置文件

    assert _export_params(sc, configured, monkeypatch)["filename_rule"] == "author_title"


def test_export_attempt_identity_matches_server_contract(sc, configured, monkeypatch):
    """客户端生成的三个标识必须过服务端 parse_attempt / parse_job_key。

    真实回归：job_key 曾用 uuid5().hex（32 位），服务端要求 sha256（64 位），
    每条成功上报都被 400「作品标识无效」拒绝进死信——而两边各自的单测全绿。
    """
    import re

    params = _export_params(sc, configured, monkeypatch)
    assert re.fullmatch("[0-9a-f]{32}", params["attempt_key"])
    assert re.fullmatch("[0-9a-f]{64}", params["job_key"])
    from datetime import datetime

    assert datetime.fromisoformat(params["attempt_at"]).tzinfo is not None

    # 同一作品重试必须得到同一个 job_key（重试归并依赖它）
    again = _export_params(sc, configured, monkeypatch)
    assert again["job_key"] == params["job_key"]
    assert again["attempt_key"] != params["attempt_key"]


def test_export_passes_pinned_ps_progid(sc, configured, monkeypatch):
    """设置里钉住的版本要一路传到 worker，COM 才连得上员工选的那一版"""
    sc.post("/config", json={"ps_progid": "Photoshop.Application.60"})
    assert _export_params(sc, configured, monkeypatch)["ps_progid"] == "Photoshop.Application.60"


def test_config_ps_progid_validation(sc, configured):
    """脏值整包拒绝；空串合法（= 自动）；读盘时坏值单独纠偏不牵连别的字段"""
    assert sc.post("/config", json={"ps_progid": "../../evil"}).status_code == 400
    assert sc.post("/config", json={"ps_progid": "Photoshop.Application"}).status_code == 400
    assert sc.post("/config", json={"ps_progid": "Photoshop.Application.180"}).status_code == 200
    assert sc.post("/config", json={"ps_progid": ""}).status_code == 200
    assert load_config().ps_progid == ""

    cfg = load_config()
    cfg.ps_progid = "Photoshop.Application.9999999"  # 超长脏值：绕过接口直接落盘
    save_config(cfg)
    assert load_config().ps_progid == "", "读盘纠偏：坏版本标识改回自动，不能带进 COM"


def test_config_rejects_out_of_range_values(sc, configured):
    """设置页滑块有范围，HTTP 接口也必须挡。

    原来 /config 只判 hasattr，直接 POST jpg_quality=999 就能把 PS 导出参数
    搞坏，而且这个值会写进 config.json，下次启动继续生效。
    """
    assert sc.post("/config", json={"filename_rule": "../../evil"}).status_code == 400
    assert sc.post("/config", json={"jpg_quality": 999}).status_code == 400
    assert sc.post("/config", json={"jpg_quality": 0}).status_code == 400
    assert sc.post("/config", json={"theme": "neon"}).status_code == 400
    assert sc.post("/config", json={"auto_clear": "yes"}).status_code == 400
    assert sc.post("/config", json={"partners": "不是数组"}).status_code == 400
    assert sc.post("/config", json={"nonsense": 1}).status_code == 400

    # 整包拒绝：不能出现"一半新值一半旧值"
    cfg = load_config()
    assert cfg.jpg_quality == 10
    assert cfg.theme == "dark"
    assert cfg.filename_rule == "author_title"


def test_config_accepts_numeric_strings_for_coords(sc, configured):
    """窗口坐标允许字符串数字：Rust 侧算出来的值偶尔以字符串传回来"""
    assert sc.post("/config", json={"win_x": "120", "win_y": 340}).status_code == 200
    cfg = load_config()
    assert cfg.win_x == 120
    assert cfg.win_y == 340


HANGING_WORKER = "import time; time.sleep(60)"


def test_cancel_returns_cancelled_and_skips_failure_record(sc, configured, monkeypatch):
    """取消 = 员工不想等了，不是失败：不能上报一条 failed 记录把成功率拉低"""
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)

    def spawn(self, task_dir):
        # 永远不写终态的"卡死的 worker"，模拟 PS 挂在对话框上
        return subprocess.Popen(
            [sys.executable, "-c", HANGING_WORKER],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    monkeypatch.setattr(Executor, "_spawn_worker", spawn)

    start = sc.post(
        "/export", json={"template_id": "tpl-1.psd", "author": "张三", "title": "测试"}
    ).get_json()
    assert start["ok"] is True, start
    task_id = start["task_id"]

    resp = sc.post("/export/cancel", json={"task_id": task_id})
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True, resp.get_json()

    final = sc.get(f"/export/status?task_id={task_id}").get_json()
    assert final["finished"] is True
    assert final["cancelled"] is True
    assert final["ok"] is False
    # 关键断言：失败记录一条都不许有
    assert fake.submitted == []


def test_cancel_without_running_task_is_soft_error(sc, configured):
    """没有任务在跑时取消：返回 ok=false 但仍是 200，别让前端弹红条"""
    resp = sc.post("/export/cancel", json={})
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is False


# ========== 上一次运行遗留的任务（结算/对账）==========
OLD_TASK_ID = "20261024-090000-old00001"


def _old_task_dir(**status_over) -> Path:
    """造一个"上次运行时跑完、但没来得及上报"的任务目录（重启后只存在于磁盘）"""
    from client.sidecar.config import app_data_dir

    task_dir = app_data_dir() / "executions" / OLD_TASK_ID
    task_dir.mkdir(parents=True, exist_ok=True)
    params = {
        "author": "老任务",
        "server_url": "http://192.168.1.10:8080",
        "title": "遗留稿",
        "template_id": "tpl-1.psd",
        "template_name": "中国收藏",
        "partner_name": "甲",
        "employee_name": "张三",
        "work_date": "2026-10-23",
    }
    (task_dir / "params.json").write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    status = {
        "state": "done",
        "success": True,
        "image_path": str(task_dir / "老任务.jpg"),
        "message": "",
        "warnings": [],
        "duration_ms": 4200,
    }
    (task_dir / "老任务.jpg").write_bytes(b"test")
    status.update(status_over)
    (task_dir / "status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    # 用例之间共用同一个数据目录：上一个用例可能已经把它结算过了
    (task_dir / "result.json").unlink(missing_ok=True)
    return task_dir


def test_export_status_settles_task_from_previous_run(sc, configured, monkeypatch):
    """软件被关掉时留下的终态任务：下次打开轮询到它就必须补报

    旧版把上报写在轮询里，但结果缓存和上报是同一步——重启后 result.json 不在，
    这条记录只会在有人碰它时才被处理；而员工根本不会再点这个任务。
    """
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    _old_task_dir()

    data = sc.get(f"/export/status?task_id={OLD_TASK_ID}").get_json()

    assert data["finished"] is True
    assert data["uploaded"] is True
    assert fake.submitted[0]["fields"]["author"] == "老任务"
    assert fake.submitted[0]["fields"]["work_date"] == "2026-10-23", "补报不能改成今天"


def test_status_surfaces_unsynced_tasks(sc, configured, monkeypatch):
    """待补报次数要露在 /status 上：结算一直失败时员工得看得见"""
    import os

    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: FakeClient())
    assert sc.get("/status").get_json()["unsynced"] == 0

    task_dir = _old_task_dir()
    # 刚跑完的不算待补报（正在结算，界面不该闪一下）
    assert sc.get("/status").get_json()["unsynced"] == 0
    stale = time.time() - 3600
    os.utime(task_dir / "status.json", (stale, stale))

    assert sc.get("/status").get_json()["unsynced"] >= 1


# ---------- 测试连接：必须用表单里的值 ----------

def test_config_test_uses_submitted_values_not_saved_config(sc, configured, monkeypatch):
    """磁盘上存的是 http://192.168.1.10:8080 + key=k；表单里填的是另一台。

    以前这个按钮打 /status，测的是磁盘配置，提示却打印表单地址 —— 改完地址
    提示"连接成功"，一保存就连不上。这里钉住"测的就是传进来的这一份"。
    """
    from client.sidecar import conn_test

    seen: list[tuple[str, str]] = []

    def fake_probe(server_url: str, api_key: str):
        seen.append((server_url, api_key))
        return {"level": "ok", "message": "连接成功", "server_reachable": True, "key_ok": True}

    monkeypatch.setattr(conn_test, "probe", fake_probe)

    resp = sc.post(
        "/config/test", json={"server_url": "http://10.1.2.3:9000", "api_key": "new-key"}
    )

    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    assert seen == [("http://10.1.2.3:9000", "new-key")], "必须用表单值，不能读磁盘"


def test_config_test_reports_failure_through_result_not_http_status(sc, configured, monkeypatch):
    """连不上是"结论"不是"请求失败"：HTTP 200 + level=unreachable，
    否则前端会把它当接口异常，提示反而变模糊。"""
    from client.sidecar import conn_test

    monkeypatch.setattr(
        conn_test,
        "probe",
        lambda url, key: {
            "level": "unreachable",
            "message": "连不上",
            "server_reachable": False,
            "key_ok": False,
        },
    )
    data = sc.post("/config/test", json={"server_url": "http://x", "api_key": "k"}).get_json()
    assert data["ok"] is True and data["result"]["level"] == "unreachable"


def test_config_test_tolerates_empty_body(sc, configured):
    """地址没填就点测试：给话说，不许 500"""
    data = sc.post("/config/test", json={}).get_json()
    assert data["ok"] is True
    assert data["result"]["level"] == "invalid"


def test_config_test_rejects_cross_site_origin(sc, configured):
    """写接口的来源校验对它同样生效：恶意网页不能借本机 sidecar 探内网"""
    resp = sc.post(
        "/config/test",
        json={"server_url": "http://169.254.169.254", "api_key": "k"},
        headers={"Origin": "http://evil.example"},
    )
    assert resp.status_code == 403


# ---------- 一键诊断包 ----------

def test_diagnostics_save_writes_bundle_and_does_not_open_explorer(sc, configured, tmp_path, monkeypatch):
    """界面按钮走这条：存到固定目录 + 尝试打开。

    测试里必须把"打开资源管理器"打掉——否则跑一次测试弹一个窗口。
    """
    from client.sidecar import routes_shell

    monkeypatch.setattr(routes_shell, "_diagnostics_dir", lambda: tmp_path)
    monkeypatch.setattr(routes_shell, "_reveal", lambda path: None)
    replace = routes_shell.os.replace

    def same_volume_replace(src, dst):
        if Path(dst).suffix == ".zip":
            assert Path(src).parent.parent == tmp_path
        replace(src, dst)

    monkeypatch.setattr(routes_shell.os, "replace", same_volume_replace)

    resp = sc.post("/diagnostics/save")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    saved = Path(data["path"])
    assert saved.is_file() and saved.suffix == ".zip"
    assert saved.parent == tmp_path
    assert not list(tmp_path.glob(".diag-*"))


def test_diagnostics_save_reports_failure_without_500(sc, configured, tmp_path, monkeypatch):
    from client.sidecar import diagnostics, routes_shell

    monkeypatch.setattr(routes_shell, "_diagnostics_dir", lambda: tmp_path)
    monkeypatch.setattr(routes_shell, "_reveal", lambda path: None)
    monkeypatch.setattr(
        diagnostics, "build_bundle", lambda *a, **kw: (_ for _ in ()).throw(OSError("磁盘满"))
    )

    data = sc.post("/diagnostics/save").get_json()
    assert data["ok"] is False and "磁盘满" in data["error"]


def test_diagnostics_download_is_a_zip(sc, configured, tmp_path, monkeypatch):
    from client.sidecar import diagnostics

    fake = tmp_path / "x.zip"
    fake.write_bytes(b"PK\x03\x04")
    monkeypatch.setattr(diagnostics, "build_bundle", lambda *a, **kw: fake)
    resp = sc.get("/diagnostics")
    assert resp.status_code == 200
    assert resp.data.startswith(b"PK"), "必须是 zip 流，否则员工拿到一堆乱码"


# ========== 打开文件夹：只许白名单内的目录 ==========
# sidecar 绑在 127.0.0.1，能在这台机器上发 POST 的东西（哪怕只是一段网页 fetch）
# 都能借 /open-folder 把任意目录弹到员工屏幕上。危害有限，但一条白名单就堵住了。

def _open_folder(sc, path: str = ""):
    url = "/open-folder" if not path else f"/open-folder?path={path}"
    return sc.post(url)


def test_is_inside_rejects_sibling_with_same_prefix(tmp_path):
    """`C://期刊投稿2` 不是 `C://期刊投稿` 的子目录——单纯的 startswith 会判错。
    员工把输出目录改到相邻目录时，按钮会莫名其妙打不开，还查不出原因。"""
    from client.sidecar.routes_shell import _is_inside

    root = tmp_path / "期刊投稿"
    root.mkdir()
    sibling = tmp_path / "期刊投稿2"
    sibling.mkdir()
    assert _is_inside(sibling, [root]) is False


def test_is_inside_accepts_root_itself_and_subdirs(tmp_path):
    from client.sidecar.routes_shell import _is_inside

    root = tmp_path / "out"
    (root / "2026-10-24").mkdir(parents=True)
    assert _is_inside(root, [root]) is True
    assert _is_inside(root / "2026-10-24", [root]) is True


def test_is_inside_rejects_parent_of_root(tmp_path):
    from client.sidecar.routes_shell import _is_inside

    root = tmp_path / "out" / "deep"
    root.mkdir(parents=True)
    assert _is_inside(tmp_path / "out", [root]) is False


def test_is_inside_rejects_traversal_that_escapes(tmp_path):
    """`out/..\\..\\Windows` 这种串：比较的是规范化后的绝对路径，绕不出去"""
    from client.sidecar.routes_shell import _is_inside

    root = tmp_path / "out"
    root.mkdir()
    escaped = Path(str(root)) / ".." / ".." / "Windows"
    assert _is_inside(escaped, [root]) is False


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="打开目录走 os.startfile，POSIX 上没有该函数（客户端只跑 Windows）",
)
def test_open_folder_allows_output_dir(sc, configured, monkeypatch, tmp_path):
    import os

    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(str(p)), raising=False)

    resp = _open_folder(sc, str(tmp_path))
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    assert len(opened) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="打开目录走 os.startfile")
def test_open_folder_defaults_to_output_dir(sc, configured, monkeypatch, tmp_path):
    """不传 path 时打开输出目录——这是「打开本机输出目录」按钮的调用方式"""
    import os

    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(str(p)), raising=False)

    assert _open_folder(sc).get_json()["ok"] is True
    assert opened


@pytest.mark.skipif(sys.platform != "win32", reason="打开目录走 os.startfile")
def test_open_folder_opens_parent_when_given_a_file(sc, configured, monkeypatch, tmp_path):
    """传进来的是成品图路径时打开它所在目录，不是去"打开"那个 jpg"""
    import os

    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(str(p)), raising=False)
    img = tmp_path / "李四.jpg"
    img.write_bytes(b"x")

    assert _open_folder(sc, str(img)).get_json()["ok"] is True
    assert opened == [str(img.parent)]


def test_open_folder_rejects_outside_path(sc, configured, tmp_path):
    """白名单外的目录必须拒绝——提示要能让人看懂，不能只说"失败"。"""
    outside = tmp_path.parent / "别的地方"
    outside.mkdir(exist_ok=True)
    resp = _open_folder(sc, str(outside))
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["ok"] is False
    assert "只能打开" in body["error"]


def test_open_folder_rejects_system_dir(sc, configured):
    resp = _open_folder(sc, "C:/Windows/System32")
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_open_folder_rejects_traversal_from_output_dir(sc, configured, tmp_path):
    resp = _open_folder(sc, str(tmp_path) + "/../../../Windows")
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="打开目录走 os.startfile")
def test_open_folder_allows_app_data_dir(sc, configured, monkeypatch):
    """日志/诊断包目录本身也在白名单里（设置页要能打开它们）"""
    import os

    from client.sidecar.config import app_data_dir

    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(str(p)), raising=False)

    assert _open_folder(sc, str(app_data_dir())).get_json()["ok"] is True


# ---------- task_id 形态校验（路径穿越入口） ----------
# task_id 来自请求，却直接拼进 <data>/executions/<task_id>。400 而不是静默放行：
# 前端自己生成的 id 一定合法，能带上来的只有手改的串或坏掉的缓存。


def test_status_rejects_illegal_task_id(sc, configured):
    resp = sc.get("/export/status?task_id=../../Windows/win.ini")

    assert resp.status_code == 400
    assert "task_id" in resp.get_json()["error"]


def test_cancel_rejects_illegal_task_id(sc, configured):
    resp = sc.post("/export/cancel", json={"task_id": r"..\..\x"})

    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_legal_but_unknown_task_id_is_not_an_error(sc, configured):
    """对照组：合法的 id 只是"不知道这个任务"，不能也回 400

    没有这一条，把校验写成"只要不是内存里那个 id 就拒"也会绿——那会把
    前端正常的迟到轮询全打成错误。

    id 特意选一个"别的用例不可能创建过"的：整个会话共用一个数据目录，
    用 OLD_TASK_ID 那种值会读到上一个用例留下的 status.json，
    于是这条用例变成"结算了一条真任务"，跟它想测的东西无关。
    """
    resp = sc.get("/export/status?task_id=19990101-000000-deadbeef")

    assert resp.status_code == 200
    assert resp.get_json()["finished"] is True
    assert resp.get_json()["uncertain"] is True


def test_interrupted_task_without_status_is_not_settled(sc, configured, monkeypatch, tmp_path):
    task_id = "19990101-000000-12345678"
    folder = tmp_path / "executions" / task_id
    folder.mkdir(parents=True)
    monkeypatch.setattr("client.sidecar.routes_export.app_data_dir", lambda: tmp_path)
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)
    result = sc.get(f"/export/status?task_id={task_id}").get_json()
    assert result["uncertain"] and result["finished"]
    assert not fake.submitted and not (folder / "result.json").exists()


def test_recovery_follows_heartbeat_without_reporting(sc, configured, monkeypatch, tmp_path):
    import os

    from client.sidecar.worker import write_json_atomic

    task_id = "previous-task"
    folder = tmp_path / "executions" / task_id
    folder.mkdir(parents=True)
    monkeypatch.setattr("client.sidecar.routes_export.app_data_dir", lambda: tmp_path)
    write_json_atomic(folder / "params.json", {
        "employee_name": configured.employee_name, "server_url": configured.server_url,
    })
    heartbeat = folder / "heartbeat"
    heartbeat.touch()
    url = f"/export/status?task_id={task_id}"
    assert sc.get(url).get_json()["state"] == "running"
    os.utime(heartbeat, (1, 1))
    assert sc.get(url).get_json()["uncertain"]
    assert not (folder / "result.json").exists()
    write_json_atomic(folder / "result.json", {"ok": True, "finished": True, "task_id": task_id})
    assert sc.get(url).get_json()["ok"]


def test_unknown_task_id_creates_no_phantom_failure_record(sc, configured, monkeypatch):
    """不存在任务目录的迟到轮询不许提交记录

    踩到的真形状：`executor.status()` 对一个没见过的 id 会编出
    `{"state": "unknown", "finished": True}`，路由把它当成终态交给结算，
    结算就按"失败"提交了一条记录——后台那条失败谁都没做过，成功率还替它扣分。
    """
    fake = FakeClient()
    monkeypatch.setattr(sidecar_server, "_client", lambda cfg: fake)

    resp = sc.get("/export/status?task_id=19990101-000000-deadbeef")

    assert resp.status_code == 200
    assert fake.submitted == [], "不存在的任务不该产生任何上报"
