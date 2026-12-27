"""录用记录表的响应式列位回归。

表格列顺序来自模板；CSS 按列号隐藏/移位，增删业务列最容易让文字和操作
落到错误位置。这里从真实渲染提取列头，并用浏览器验证用户实际看见的字段；
没有浏览器时仍检查模板和样式中的列契约。
"""

from __future__ import annotations

import re

from server.app.db import db
from server.app.models import Record
from server.app.timeutil import business_today


COLUMNS = ["图片", "工作日期", "入库时间", "员工", "所属期刊", "期刊时间", "合作代理", "作者", "标题", "生成耗时", "操作"]


def test_records_responsive_css_tracks_real_column_positions(app, admin_client, clean_db):
    """窄屏、手机和中宽断点不能错用旧列号。"""
    with app.app_context():
        db.session.add(
            Record(
                work_date=business_today(),
                employee_name="响应式员工",
                author="响应式作者",
                title="响应式标题",
                journal_name="响应式期刊",
                template_name="响应式期刊时间",
                partner_name="响应式代理",
                status="success",
            )
        )
        db.session.commit()
    html = admin_client.get("/records").get_data(as_text=True)
    head = re.search(r'<table class="records-table">\s*<caption.*?</caption>\s*<thead>(.*?)</thead>', html, re.S)[1]
    headers = [re.sub(r"<[^>]+>", "", item).strip() for item in re.findall(r"<th\b[^>]*>(.*?)</th>", head, re.S)]
    assert headers == COLUMNS
    assert "响应式标题" in html and "响应式作者" in html
    assert 'id="filter-date-error"' in html
    for value in ("响应式期刊", "响应式代理", "响应式期刊时间"):
        assert value in html
    css = admin_client.get("/static/app.css").get_data(as_text=True)
    assert "td:nth-child(9), .recycle-table td:nth-child(6)" in css
    assert "td:nth-child(11), .recycle-table td:nth-child(7)" in css
    mobile = css.split("@media screen and (max-width: 760px)", 1)[1].split("@media print", 1)[0]
    assert "tr.row-click > td:nth-child(5)," in mobile
    assert "tr.row-click > td:nth-child(7)," in mobile
    assert "tr.row-click > td:nth-child(10)," in mobile
    assert "td:nth-child(9), .recycle-table td:nth-child(6)" in mobile
    assert "td:nth-child(11), .recycle-table td:nth-child(7)" in mobile
    collapsed = css.split("@media screen and (max-width: 1365px)", 1)[1].split("@media screen and (min-width: 1101px)", 1)[0]
    hidden_block = re.search(r"@media screen and \(max-width: 1365px\).*?display: none;", "@media screen and (max-width: 1365px)" + collapsed, re.S)[0]
    for column in (3, 6, 8):
        assert f"th:nth-child({column})" in hidden_block and f"td:nth-child({column})" in hidden_block
    for column in (4, 5, 7, 9, 11):
        assert f"th:nth-child({column})" not in hidden_block and f"td:nth-child({column})" not in hidden_block


def test_records_keep_invalid_date_range_visible(admin_client):
    response = admin_client.get(
        "/records?start=2026-12-24&end=2026-12-01&period=month"
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "开始日期不能晚于结束日期" in html
    assert '<div class="field filter-date-error" id="filter-date-error" role="alert">' in html
    assert 'value="2026-12-24"' in html and 'value="2026-12-01"' in html


def test_records_rejects_unpadded_date_format(admin_client):
    response = admin_client.get("/records?start=2026-1-5&end=2026-01-06")
    assert response.status_code == 200
    assert "日期格式不正确" in response.get_data(as_text=True)
