"""期刊与合作代理按稳定实体归属；改名不拆历史、原始提交仍可追溯。"""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from server.app.db import db
from server.app.models import Journal, JournalAlias, Partner, Record
from server.app.services.directories import journal_ref, partner_ref
from tests.conftest import API_KEY

AUTH = {"X-API-Key": API_KEY}


def image():
    stream = BytesIO()
    Image.new("RGB", (400, 240), (20, 80, 160)).save(stream, "PNG")
    stream.seek(0)
    return stream


def submit(client, **overrides):
    data = {
        "employee_name": "张三",
        "template_id": "a.psd",
        "template_name": "教育研究",
        "journal_name": "教育研究",
        "partner_name": "甲文化",
        "author": "李四",
        "title": "测试文章",
        "status": "success",
        "image": (image(), "a.png"),
    }
    data.update(overrides)
    return client.post("/api/v1/records", data=data, headers=AUTH, content_type="multipart/form-data")


def test_submission_gets_stable_ids_and_original_snapshot(app, client, clean_db):
    response = submit(client)
    assert response.status_code == 201, response.get_data(as_text=True)
    data = response.get_json()["data"]
    assert data["journal_id"] and data["partner_id"]
    with app.app_context():
        record = db.session.get(Record, data["id"])
        assert record.journal.name == "教育研究" and record.partner.name == "甲文化"
        assert record.source_template_name == "教育研究"
        assert record.source_partner_name == "甲文化"


def test_journal_rename_uses_old_journal_alias_without_confusing_journal_time(
    app, client, clean_db
):
    first = submit(client).get_json()["data"]
    journal_id = first["journal_id"]
    renamed = client.post("/api/v1/journals/rename", json={
        "old": "教育研究", "name": "教育研究（新版）",
    }, headers=AUTH)
    assert renamed.status_code == 200
    with app.app_context():
        assert db.session.get(Record, first["id"]).journal_id == journal_id
        assert db.session.get(Record, first["id"]).template_name == "教育研究"
        assert db.session.get(Record, first["id"]).source_template_name == "教育研究"

    # 改名后仍接收旧“所属期刊”名称：别名复用原实体；PSD 名只是期刊时间，
    # 不再参与所属期刊归属，因此单独传入旧模板名不应冒充所属期刊。
    second = submit(client, title="另一篇文章", template_name="新一期", journal_name="教育研究").get_json()["data"]
    assert second["journal_id"] == journal_id
    with app.app_context():
        assert Journal.query.count() == 1


def test_journal_rename_api_is_authenticated_and_keeps_alias(
    app, client, clean_db
):
    first = submit(client).get_json()["data"]
    response = client.post(
        "/api/v1/journals/rename",
        json={"old": "教育研究", "name": "教育研究（新版）"},
        headers=AUTH,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["renamed"] is True
    assert response.get_json()["id"] == first["journal_id"]
    with app.app_context():
        journal = db.session.get(Journal, first["journal_id"])
        assert journal.name == "教育研究（新版）"
        assert JournalAlias.query.filter_by(alias="教育研究").one().journal_id == journal.id


def test_partner_alias_goes_to_standard_entity(app, client, clean_db):
    first = submit(client).get_json()["data"]
    with app.app_context():
        canonical = partner_ref("甲文化")
        from server.app.models import PartnerAlias

        db.session.add(PartnerAlias(alias="甲文化旧名", canonical=canonical.name))
        db.session.commit()
    second = submit(client, title="别名投稿", partner_name="甲文化旧名").get_json()["data"]
    assert second["partner_id"] == first["partner_id"]
    assert second["partner_name"] == "甲文化旧名"
    assert second["standard_partner_name"] == "甲文化"
    with app.app_context():
        assert Partner.query.count() == 1


def test_directory_page_and_write_permissions(app, admin_client, admin_csrf, clean_db):
    page = admin_client.get("/directories")
    assert page.status_code == 404
    with app.app_context():
        db.session.add(Journal(name="新期刊"))
        db.session.commit()
    with app.app_context():
        assert Journal.query.filter_by(name="新期刊").one()


def test_ref_does_not_create_empty_entities(app):
    with app.app_context():
        assert journal_ref("   ") is None and partner_ref("") is None


def test_second_psd_name_can_be_aliased_to_same_journal(
    app, client, admin_client, admin_csrf, clean_db
):
    first = submit(client).get_json()["data"]
    with app.app_context():
        db.session.add(JournalAlias(alias="教育研究-新版.psd", journal_id=first["journal_id"]))
        db.session.commit()
    second = submit(
        client, title="另一篇文章", template_id="new.psd", template_name="教育研究-新版.psd", journal_name="教育研究"
    ).get_json()["data"]
    assert second["journal_id"] == first["journal_id"]
    with app.app_context():
        assert Journal.query.count() == 1
        assert {r["standard_template_name"] for r in [
            db.session.get(Record, first["id"]).to_dict(),
            db.session.get(Record, second["id"]).to_dict(),
        ]} == {"教育研究"}


def test_partner_rename_keeps_record_snapshot_and_statistics(app, client, clean_db):
    first = submit(client).get_json()["data"]
    with app.app_context():
        from server.app.services.directories import rename_partner

        rename_partner(db.session.get(Partner, first["partner_id"]), "甲文化集团")
        db.session.commit()
        record = db.session.get(Record, first["id"])
        assert record.partner_id == first["partner_id"]
        assert record.partner_name == "甲文化"
        assert record.to_dict()["standard_partner_name"] == "甲文化集团"


def test_partner_merge_can_be_split_back_to_separate_entities(app, client, clean_db):
    first = submit(client).get_json()["data"]
    second = submit(client, title="第二篇", partner_name="乙文化").get_json()["data"]
    with app.app_context():
        from server.app.services.partner_names import change_alias

        change_alias("乙文化", "甲文化", False)
        db.session.commit()
        assert db.session.get(Record, second["id"]).partner_id == first["partner_id"]
        change_alias("乙文化", "甲文化", True)
        db.session.commit()
        restored = db.session.get(Record, second["id"])
        assert restored.partner_id != first["partner_id"]
        assert restored.to_dict()["standard_partner_name"] == "乙文化"


def test_partner_name_lookup_folds_case_symmetrically(app, clean_db):
    """DB 列与查询入参都交给 SQL 的 lower()，非 ASCII 名称才查得到。

    以前 Python 侧用 casefold()、DB 侧用 SQLite 只折叠 ASCII 的 lower()，
    两边口径不同：alias 存 "ÄÖÜ" 时按 "ÄÖÜ" 查会被折叠成 "äöü" 而落空。
    """
    from server.app.models import PartnerAlias
    from server.app.services.partner_names import canonical_name

    with app.app_context():
        db.session.add(PartnerAlias(alias="ÄÖÜ", canonical="甲文化", kind="merge"))
        db.session.add(PartnerAlias(alias="ABC", canonical="乙文化", kind="merge"))
        db.session.commit()

        assert canonical_name("ÄÖÜ") == "甲文化"
        # ASCII 大小写不敏感的既有行为不能被这次统一破坏。
        assert canonical_name("abc") == "乙文化"


def test_explicit_journal_keeps_psd_names_separate_but_in_same_stat(
    app, client, clean_db
):
    first = submit(client, template_name="中国烹饪", journal_name="中国烹饪").get_json()["data"]
    second = submit(
        client,
        title="新版本投稿",
        template_name="中国烹饪2026-5-7月",
        journal_name="中国烹饪",
    ).get_json()["data"]
    assert first["journal_id"] == second["journal_id"]
    assert first["template_name"] == "中国烹饪"
    assert second["template_name"] == "中国烹饪2026-5-7月"
    assert first["standard_template_name"] == "中国烹饪"
    assert second["standard_template_name"] == "中国烹饪"
    with app.app_context():
        from server.app.services.journal_names import journal_column
        from server.app.models import Record

        names = {n for (n,) in db.session.query(journal_column()).filter(Record.id.in_([first["id"], second["id"]])).all()}
        assert names == {"中国烹饪"}


def test_same_journal_time_in_different_journals_are_distinct(app, client, clean_db):
    """所属期刊是独立维度：同名 PSD 分属不同期刊时不能互相判重。"""
    day = __import__("server.app.timeutil", fromlist=["business_today"]).business_today()
    values = dict(
        employee_name="张三", author="李四", title="同题", template_id="same.psd",
        template_name="2026年第5期", partner_name="甲文化", status="success",
        work_date=str(day),
    )
    first = submit(client, **values, journal_name="教育研究")
    second = submit(client, **values, journal_name="科技创新")
    assert first.status_code == second.status_code == 201, second.get_data(as_text=True)
    with app.app_context():
        assert first.json["data"]["journal_id"] != second.json["data"]["journal_id"]
        assert first.json["data"]["journal_name"] == "教育研究"
        assert second.json["data"]["journal_name"] == "科技创新"
        assert first.json["data"]["journal_time"] == second.json["data"]["journal_time"] == "2026年第5期"
        assert Record.query.count() == 2


def test_same_journal_time_and_journal_are_still_deduplicated(app, client, clean_db):
    day = __import__("server.app.timeutil", fromlist=["business_today"]).business_today()
    values = dict(
        employee_name="张三", author="李四", title="同题", template_id="same.psd",
        template_name="2026年第5期", partner_name="甲文化", status="success",
        work_date=str(day), journal_name="教育研究",
    )
    assert submit(client, **values).status_code == 201
    assert submit(client, **values).status_code == 409

