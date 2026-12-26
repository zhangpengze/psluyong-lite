"""真实回环 HTTP：员工上传、主管查询、报表及导出保持同一口径。"""

import csv
import re
from datetime import date, timedelta
from io import StringIO
from threading import Thread
from urllib.parse import urlencode

import pytest
from werkzeug.serving import make_server

from client.sidecar.api_client import ApiClient, ServerError
from server.app.services.data_health import reconcile
from server.app.timeutil import business_today
from tests.conftest import API_KEY


def test_partner_specific_retry_and_restore(client, admin_client, admin_csrf, clean_db):
    def submit(name, status="success"):
        return client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data=dict(
            employee_name="员工", template_name="通知", journal_name="通知", author="作者", title="同稿", partner_name=name, status=status))

    assert submit("甲", "failed").status_code == 422
    a = submit("甲").json["data"]["id"]
    b = submit("乙").json["data"]["id"]
    assert a != b
    dashboard = admin_client.get("/dashboard?range=today").text
    assert '<div class="ac-value">\n      2<small>个</small>' in dashboard
    assert submit("甲").json["data"]["id"] == a
    assert submit("乙").status_code == 409
    assert admin_client.delete(f"/api/v1/records/{a}", headers=admin_csrf).status_code == 200
    assert admin_client.post(f"/api/v1/records/{a}/restore", headers=admin_csrf).status_code == 200
    assert submit("").status_code == 201
    assert submit("").status_code == 409


@pytest.mark.parametrize("invalid", [{"work_date": "2026-02-30"}, {"status": "failed"}, {"partner_name": "甲" * 101}])
def test_invalid_submission_never_counts_as_success(client, clean_db, invalid):
    fields = dict(employee_name="测试", template_name="通知", journal_name="通知", title="标题", author="作者")
    headers = {"X-API-Key": API_KEY}
    response = client.post("/api/v1/records", headers=headers, data={**fields, **invalid})
    assert response.status_code in (400, 422)
    assert client.get("/api/v1/records", headers=headers).json["total"] == 0


def test_client_http_to_manager(app, admin_client, admin_csrf, clean_db, tmp_path, sample_image):
    image = tmp_path / "测试.png"
    image.write_bytes(sample_image().getvalue())
    yesterday = (business_today() - timedelta(days=1)).isoformat()
    partner = "期刊 & A+B / 研究所"
    fields = dict(work_date=yesterday, employee_name="甲", template_name="通知", journal_name="通知", author="作者",
                  title="中文, 标题", partner_name=partner, status="success", processing_ms=1250)
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api = ApiClient(f"http://127.0.0.1:{server.server_port}", API_KEY)
            assert api.health() and api.business_today() == business_today()
            record = api.submit_record(fields, image)
            assert record["has_image"] and all(record[k] == v for k, v in fields.items())
            with pytest.raises(ServerError) as dup:
                api.submit_record(fields, image)
            assert dup.value.status == 409 and dup.value.payload["duplicate"]
            api.submit_record({**fields, "title": "另一篇", "partner_name": ""}, image)
            selected = dict(journal_name="通知", partner=partner, status="success", keyword="中文")
            result = api.list_records("甲", size=1, start=yesterday, end=yesterday, facets=True, **selected)
            assert result["total"] == 1 and result["facets"] == {
                "journals": ["通知"], "templates": ["通知"], "partners": [partner],
            }
            filtered, _ = api.export_records("甲", yesterday, yesterday, **selected)
            assert len(list(csv.DictReader(StringIO(filtered.decode("utf-8-sig"))))) == 1
            assert not api.list_records("甲", start=yesterday, journal_name="别的期刊")["total"]
            exported, _ = api.export_records("甲", yesterday, yesterday)
            rows = list(csv.DictReader(StringIO(exported.decode("utf-8-sig"))))
            assert len(rows) == 2 and {r["合作代理"] for r in rows} == {partner, ""}
        finally:
            server.shutdown()
            thread.join(timeout=3)

    def check_totals(expected):
        day = date.fromisoformat(yesterday)
        with app.app_context():
            result = reconcile(day, day)
            assert result["total"] == expected and result["missing"] == 1
            assert not result["differences"]
            assert reconcile(day + timedelta(days=1), day + timedelta(days=1))["total"] == 0

    check_totals(2)
    params = dict(range="custom", start=yesterday, end=yesterday)
    home = admin_client.get("/dashboard", query_string=params).text
    # 已结束的自定义单日现在走完整对照（不再因缺生成时间降级），
    # 总量与代理/期刊数在 oi-head，排名仍在 ac-metrics。
    assert "期刊 &amp; A+B / 研究所" in home and "通知" in home
    assert '<strong>2</strong> 个' in home and '较前天' in home
    overview = home.split('<section class="ac-metrics"', 1)[1].split("</section>", 1)[0]
    assert overview.count('data-value="1"') == 2
    profile = admin_client.get("/partners?" + urlencode(dict(name=partner, **params))).text
    assert "历史区间" in profile and "50.0%" in profile and "今日进行中" not in profile
    result = admin_client.get("/api/v1/records", query_string=dict(partner=partner, **params)).json
    assert result["total"] == 1 and result["items"][0]["id"] == record["id"]
    path = f'/api/v1/records/{record["id"]}'
    assert admin_client.delete(path, headers=admin_csrf).status_code == 200
    check_totals(1)
    deleted = admin_client.get("/dashboard", query_string=params).text
    assert "期刊 &amp; A+B / 研究所" not in deleted and "投稿总量 <strong>1</strong>" in deleted
    assert admin_client.post(path + "/restore", headers=admin_csrf).status_code == 200
    check_totals(2)
    restored = admin_client.get("/dashboard", query_string=params).text
    # 整页对比只忽略“已检查”时钟（两次请求可能跨秒），其余必须一致。
    def without_clock(text):
        return re.sub(r'(<span id="ac-checked" data-checked=")[^"]*(">已检查 )[^<]*(</span>)', r"\1\2\3", text)
    assert without_clock(home) == without_clock(restored)


def test_sidecar_export_identity_accepted_by_real_server(
    app, admin_client, clean_db, tmp_path, sample_image, monkeypatch
):
    """跨边界契约：/export 生成的标识字段必须能过真实服务端的校验。

    真实回归（2026-12-26）：job_key 用 uuid5().hex 只有 32 位，服务端
    parse_job_key 要求 sha256 的 64 位——每条成功上报都被 400「作品标识
    无效」拒绝、最终进死信。两边各自的单测全绿，只有把 sidecar 真实产出
    的 params/fields 送进真实服务端才能拦住这类漂移。
    """
    import json
    import subprocess
    import sys
    import time

    from client.sidecar import server as sidecar_server
    from client.sidecar.config import ClientConfig, app_data_dir, save_config
    from client.sidecar.executor import Executor
    from tests.test_sidecar import FAKE_WORKER, PSD_HEAD

    template_dir = tmp_path / "templates"
    template_dir.mkdir(parents=True, exist_ok=True)
    (template_dir / "今日农业.psd").write_bytes(PSD_HEAD)

    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            save_config(ClientConfig(
                server_url=base, api_key=API_KEY, employee_name="契约员工",
                output_dir=str(tmp_path / "out"), template_dir=str(template_dir),
            ))

            def spawn(self, task_dir):
                return subprocess.Popen(
                    [sys.executable, "-c", FAKE_WORKER, str(task_dir)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )

            monkeypatch.setattr(Executor, "_spawn_worker", spawn)
            sidecar = sidecar_server.create_sidecar().test_client()
            start = sidecar.post("/export", json={
                "template_id": "今日农业.psd", "journal_name": "今日农业",
                "author": "李测试", "title": "大棚草莓高产栽培技术要点",
                "partner_name": "契约代理",
            }).get_json()
            assert start.get("ok"), start

            # 等假 worker 落终态（不做结算，结算交给下面用真实图片走）
            task_dir = app_data_dir() / "executions" / start["task_id"]
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if (task_dir / "status.json").exists():
                    break
                time.sleep(0.1)
            params = json.loads((task_dir / "params.json").read_text(encoding="utf-8"))
            status = json.loads((task_dir / "status.json").read_text(encoding="utf-8"))
            assert status["success"] is True

            # 真实上报组装 + 真实 ApiClient + 真实服务端
            from client.sidecar.config import load_config
            from client.sidecar.reporter import record_fields

            cfg = load_config()
            fields = record_fields(cfg, task_dir, status, "")
            image = tmp_path / "成品.png"
            image.write_bytes(sample_image().getvalue())
            api = ApiClient(base, API_KEY)
            record = api.submit_record(fields, image)
            assert record["has_image"] is True
            assert record["author"] == "李测试"
            assert record["journal_name"] == "今日农业"

            # 同一作品重试（同 job_key、新 attempt_key）撞 409 且带回原记录
            retry_fields = {**fields, "attempt_key": params["attempt_key"][:-1] + "0"}
            with pytest.raises(ServerError) as dup:
                api.submit_record(retry_fields, image)
            assert dup.value.status == 409 and dup.value.payload.get("duplicate")
        finally:
            server.shutdown()
            thread.join(timeout=3)
