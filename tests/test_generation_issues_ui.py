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
