"""生成异常页的关键交互布局回归。"""

from server.app.models import GenerationEvent, GenerationIssue
from server.app.db import db


def test_generation_issue_filters_are_mobile_safe(app, admin_client, clean_db):
    with app.app_context():
        db.session.add(
            GenerationEvent(
                event_id="ui-audit-" + "a" * 24,
                outcome="faulted",
                phase="render",
                error_code="PS.TIMEOUT",
                issue_key="PS.TIMEOUT:render",
                employee_name="演示员工",
                machine="UI-AUDIT",
            )
        )
        db.session.commit()

    page = admin_client.get("/generation-issues").get_data(as_text=True)
    assert 'class="generation-events-heading"' in page
    assert 'class="generation-filters"' in page
    assert "<h2>最近生成事件</h2>" in page
    assert "generation-filters { display:inline-flex" in admin_client.get("/static/app.css").get_data(as_text=True)


def test_issue_status_update_keeps_event_filters(app, admin_client, admin_csrf, clean_db):
    """逐条定性时不能被弹回全量列表：结果与错误码筛选必须带回来。"""
    with app.app_context():
        db.session.add(
            GenerationEvent(
                event_id="ui-keep-" + "b" * 24,
                outcome="rejected",
                phase="upload",
                error_code="RECORD.REJECTED",
                issue_key="RECORD.REJECTED:upload",
                employee_name="演示员工",
                machine="UI-KEEP",
            )
        )
        db.session.add(
            GenerationIssue(
                issue_key="RECORD.REJECTED:upload",
                error_code="RECORD.REJECTED",
                phase="upload",
                message="服务端拒绝接收",
                occurrences=1,
            )
        )
        db.session.commit()

    page = admin_client.get("/generation-issues?outcome=rejected&code=RECORD.REJECTED").get_data(as_text=True)
    # rejected 也是异常结局，筛选下拉里必须有它，否则主管筛不出这批。
    assert '<option value="rejected" selected>已拒绝</option>' in page
    assert 'name="outcome" value="rejected"' in page
    assert 'name="code" value="RECORD.REJECTED"' in page

    response = admin_client.post(
        "/generation-issues/RECORD.REJECTED:upload/status",
        data={"status": "triaged", "outcome": "rejected", "code": "RECORD.REJECTED"},
        headers=admin_csrf,
    )
    assert response.status_code == 302
    assert "outcome=rejected" in response.headers["Location"]
    assert "code=RECORD.REJECTED" in response.headers["Location"]

    from server.app.models import AuditLog

    with app.app_context():
        entry = AuditLog.query.filter_by(
            action="generation_issue_status", target="RECORD.REJECTED:upload"
        ).one()
        assert "triaged" in entry.detail


def test_issue_groups_respect_code_filter_and_have_distinct_aria_labels(
    app, admin_client, clean_db
):
    with app.app_context():
        db.session.add_all([
            GenerationIssue(
                issue_key="PS.TIMEOUT:render",
                error_code="PS.TIMEOUT",
                phase="render",
                message="超时",
                occurrences=2,
            ),
            GenerationIssue(
                issue_key="TEMPLATE.MISSING:open",
                error_code="TEMPLATE.MISSING",
                phase="open",
                message="缺模板",
                occurrences=1,
            ),
        ])
        db.session.commit()

    page = admin_client.get("/generation-issues?code=PS.TIMEOUT").get_data(as_text=True)
    assert "PS.TIMEOUT" in page
    assert "TEMPLATE.MISSING" not in page
    assert 'aria-label="PS.TIMEOUT（渲染）问题状态"' in page


def test_page_filters_drive_every_kpi_and_group(app, admin_client, clean_db):
    """筛选在页头，作用于整页：KPI、问题分组、事件表必须是同一口径。

    曾经只有「当前事件」跟着筛选变，问题分组与顶部 KPI 一直显示全量，
    同一页两套范围，主管按错误码筛完看到的数字对不上。
    """
    with app.app_context():
        db.session.add_all([
            GenerationEvent(
                event_id="kpi-fault-" + "a" * 20, job_key="1" * 64,
                outcome="faulted", phase="render", error_code="PS.TIMEOUT",
                issue_key="PS.TIMEOUT:render",
                employee_name="演示员工", machine="UI-KPI",
            ),
            GenerationEvent(
                event_id="kpi-ok-" + "b" * 20, job_key="1" * 64,
                outcome="succeeded", phase="save", error_code="UNKNOWN",
                employee_name="演示员工", machine="UI-KPI",
            ),
            GenerationEvent(
                event_id="kpi-fault2-" + "c" * 16, job_key="2" * 64,
                outcome="faulted", phase="open", error_code="TEMPLATE.MISSING",
                issue_key="TEMPLATE.MISSING:open",
                employee_name="演示员工", machine="UI-KPI",
            ),
            GenerationIssue(
                issue_key="PS.TIMEOUT:render", error_code="PS.TIMEOUT",
                phase="render", message="超时", occurrences=1,
            ),
            GenerationIssue(
                issue_key="TEMPLATE.MISSING:open", error_code="TEMPLATE.MISSING",
                phase="open", message="缺模板", occurrences=1,
            ),
        ])
        db.session.commit()

    everything = admin_client.get("/generation-issues").get_data(as_text=True)
    # 筛选条必须在页头：它管的是整页，放进事件卡片会让人以为只筛事件表。
    assert everything.index('class="generation-filters"') < everything.index('class="kpi-row')
    assert "PS.TIMEOUT" in everything and "TEMPLATE.MISSING" in everything
    assert "共 2 个任务 · 1 个未恢复" in everything

    only_timeout = admin_client.get("/generation-issues?code=PS.TIMEOUT").get_data(as_text=True)
    assert "PS.TIMEOUT" in only_timeout and "TEMPLATE.MISSING" not in only_timeout
    # 成功那次错误码为空，若按事件筛会把已恢复误判成未恢复：按任务口径应仍是 1 恢复。
    assert "共 1 个任务 · 0 个未恢复" in only_timeout

    succeeded = admin_client.get("/generation-issues?outcome=succeeded").get_data(as_text=True)
    # 成功事件没有 issue_key，问题分组与异常次数都应归零，只剩成功那次事件。
    assert "PS.TIMEOUT" not in succeeded and "TEMPLATE.MISSING" not in succeeded
    assert "共 1 个任务 · 0 个未恢复" in succeeded
