"""代理趋势图与对比图的逐日读数契约。

两张图都为每天生成了一个透明命中圆（data-readout），读数由 trend-readout.js
消费。这类"服务端产出数据属性 + 前端脚本读取"的契约最容易单边漂移：
改了图不加载脚本，或改了脚本类名而 CSS 没跟上，页面看着正常但交互是死的。
这里从真实渲染核对三方：命中圆存在、脚本被引入、样式选择器对得上。
"""

from datetime import timedelta
from pathlib import Path

from server.app.db import db
from server.app.models import Record
from server.app.timeutil import business_today

STATIC = Path(__file__).resolve().parents[1] / "server" / "app" / "web" / "static"


def seed(app):
    today = business_today()
    with app.app_context():
        for age in range(6):
            for partner in ("甲社", "乙社"):
                db.session.add(Record(
                    work_date=today - timedelta(days=age), employee_name="编辑",
                    template_name="通知", journal_name="甲期刊", partner_name=partner,
                    author="作者", title=f"{partner}-{age}", status="success",
                ))
        db.session.commit()
    return today


def test_partner_trend_exposes_daily_readout_and_loads_script(app, admin_client, clean_db):
    today = seed(app)
    args = {"range": "custom", "start": str(today - timedelta(days=5)), "end": str(today)}
    html = admin_client.get("/partners", query_string={**args, "name": "甲社"}).text
    assert 'class="trend-svg"' in html
    assert html.count("data-readout=") == 6
    assert 'src="/static/trend-readout.js?v=' in html
    # 脚本只认这两个类名，改图时必须同步。
    script = (STATIC / "trend-readout.js").read_text(encoding="utf-8")
    assert "svg.trend-svg, svg.comparison" in script
    assert "data-readout" in script
    css = (STATIC / "partners.css").read_text(encoding="utf-8")
    assert ".trend-readout {" in css and ".trend-readout-host" in css
    assert ".trend-svg [data-readout].is-active" in css


def test_comparison_chart_readout_covers_every_day(app, admin_client, clean_db):
    today = seed(app)
    args = {"range": "custom", "start": str(today - timedelta(days=5)), "end": str(today)}
    html = admin_client.get(
        "/partners", query_string={**args, "compare": ["甲社", "乙社"]}
    ).text
    assert 'class="comparison"' in html
    assert html.count("data-readout=") == 6
    assert 'src="/static/trend-readout.js?v=' in html
    # 每个命中圆都要带上全部对照代理的当日数量，否则读数只报一家。
    for marker in html.split("data-readout=\"")[1:]:
        text = marker.split('"', 1)[0]
        assert "甲社" in text and "乙社" in text


def test_single_day_comparison_has_no_readout_dots(app, admin_client, clean_db):
    """单日走 meter 分支，不画折线也不该留下空的命中圆。"""
    today = seed(app)
    html = admin_client.get("/partners", query_string={
        "range": "custom", "start": str(today), "end": str(today),
        "compare": ["甲社", "乙社"],
    }).text
    assert 'class="comparison"' not in html
    assert "data-readout=" not in html


def test_submission_counts_use_one_unit_across_chart_and_card(app, admin_client, clean_db):
    """成功投稿一律论「个」。

    卡片标题、图内 aria-label、逐日读数说的是同一个数值，单位必须一致：
    以前标题写「峰值 N 个」而读数写「N 条」，同一张图两种口径。
    """
    today = seed(app)
    args = {"range": "custom", "start": str(today - timedelta(days=5)), "end": str(today)}
    profile = admin_client.get("/partners", query_string={**args, "name": "甲社"}).text
    chart = profile.split('class="trend-svg"', 1)[1].split("</svg>", 1)[0]
    assert "个" in chart and "条" not in chart
    assert "峰值 1 个" in profile
    compare = admin_client.get(
        "/partners", query_string={**args, "compare": ["甲社", "乙社"]}
    ).text
    graph = compare.split('class="comparison"', 1)[1].split("</svg>", 1)[0]
    assert "个" in graph and "条" not in graph
    single = admin_client.get("/partners", query_string={
        "range": "custom", "start": str(today), "end": str(today),
        "compare": ["甲社", "乙社"],
    }).text
    assert "<b>1 个</b>" in single
