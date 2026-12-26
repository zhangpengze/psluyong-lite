"""趋势读数的真实浏览器回归。

浮层定位是纯几何计算，模板断言看不出"压住标题""挤成竖条""跑出卡片"这类
问题——它们只在真实排版下出现。这里起一个真实回环服务，用 Chromium 在
桌面与手机两种视口核对指针与键盘读数，并检查折线重叠时两个系列都可见。

CI 只装 requirements.txt（不含 playwright），因此本模块在没有浏览器时整体
跳过，与 pywin32 相关用例同一处理方式；装了浏览器的开发机会真实执行。
"""

from datetime import timedelta
from io import BytesIO
from threading import Thread

import pytest
from werkzeug.serving import make_server

from server.app.db import db
from server.app.models import Record
from server.app.timeutil import business_today

sync_playwright = pytest.importorskip(
    "playwright.sync_api", reason="浏览器回归需要 playwright，CI 环境未安装"
).sync_playwright
# importorskip 传入子模块时返回的是模块本身；PIL.Image 的 open 在模块上。
PILImage = pytest.importorskip("PIL.Image", reason="像素校验需要 Pillow")

DESKTOP = {"width": 1440, "height": 900}
MOBILE = {"width": 390, "height": 844}


def _seed(app):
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


def _login(page, base):
    page.goto(base + "/login")
    page.fill('input[name="username"]', "admin")
    page.fill('input[name="password"]', "admin-pass-123")
    page.click('button[type="submit"]')
    page.wait_for_load_state("networkidle")


def _browser():
    """本机 playwright 版本与已下载的 Chromium 可能不同号，回退到本地已有的。"""
    from pathlib import Path

    manager = sync_playwright().start()
    try:
        return manager, manager.chromium.launch(headless=True)
    except Exception:
        root = Path.home() / "AppData" / "Local" / "ms-playwright"
        found = sorted(root.glob("chromium-*/chrome-win64/chrome.exe")) if root.exists() else []
        if not found:
            manager.stop()
            pytest.skip("本机没有可用的 Chromium")
        return manager, manager.chromium.launch(executable_path=str(found[-1]), headless=True)


# 浮层与卡片标题、卡片边界的几何关系。模板断言拿不到这些数字。
OVERLAP = """(sel) => {
  const svg = document.querySelector(sel);
  const card = svg.parentElement;
  const tip = card.querySelector('output.trend-readout').getBoundingClientRect();
  const head = card.querySelector('h2').getBoundingClientRect();
  const box = card.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  return {
    title: hit(tip, head),
    outside: tip.left < box.left - 1 || tip.right > box.right + 1 ||
             tip.top < box.top - 1 || tip.bottom > box.bottom + 1,
    narrow: tip.width < 120 || tip.height > 120,
  };
}"""

LAYOUT = """(sel) => {
  const svg = document.querySelector(sel);
  const card = svg.parentElement;
  const cs = getComputedStyle(card);
  const inner = card.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  return {width: svg.getBoundingClientRect().width, inner,
          scrollW: document.documentElement.scrollWidth, vw: window.innerWidth};
}"""


def test_trend_readout_pointer_and_keyboard(app, clean_db):
    today = _seed(app)
    args = f"range=custom&start={today - timedelta(days=5)}&end={today}"
    manager, browser = _browser()
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            for viewport in (DESKTOP, MOBILE):
                page = browser.new_page(viewport=viewport)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                _login(page, base)
                for url, sel in (
                    (f"/partners?{args}&name=甲社", "svg.trend-svg"),
                    (f"/partners?{args}&compare=甲社&compare=乙社", "svg.comparison"),
                ):
                    page.goto(base + url)
                    page.wait_for_load_state("networkidle")
                    svg, tip = page.locator(sel), page.locator("output.trend-readout")
                    assert svg.count() == 1 and tip.count() == 1
                    assert not tip.is_visible(), "未交互时不该显示读数"
                    box = svg.bounding_box()
                    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                    page.wait_for_timeout(120)
                    assert tip.is_visible() and "个" in tip.inner_text()
                    assert svg.get_attribute("role") == "slider"
                    geometry = page.evaluate(OVERLAP, sel)
                    assert not geometry["title"], (viewport, sel, "读数压住卡片标题")
                    assert not geometry["outside"], (viewport, sel, "读数跑出卡片")
                    assert not geometry["narrow"], (viewport, sel, "读数被挤成竖条")
                    # 键盘：聚焦即可读，Home/方向键/End 逐日移动，Esc 收起。
                    svg.focus()
                    page.wait_for_timeout(80)
                    assert tip.is_visible()
                    page.keyboard.press("Home")
                    page.wait_for_timeout(60)
                    assert svg.get_attribute("aria-valuenow") == "1"
                    first = tip.inner_text()
                    page.keyboard.press("ArrowRight")
                    page.wait_for_timeout(60)
                    assert svg.get_attribute("aria-valuenow") == "2"
                    assert tip.inner_text() != first
                    page.keyboard.press("End")
                    page.wait_for_timeout(60)
                    assert svg.get_attribute("aria-valuenow") == "6"
                    assert not page.evaluate(OVERLAP, sel)["outside"], "末日读数跑出卡片"
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(60)
                    assert not tip.is_visible()
                    # 脚本只加定位上下文，不能改动图的宽度或造成横向溢出。
                    metrics = page.evaluate(LAYOUT, sel)
                    assert abs(metrics["width"] - metrics["inner"]) < 2, metrics
                    assert metrics["scrollW"] <= metrics["vw"] + 1, metrics
                assert not errors, errors
                page.close()
        finally:
            browser.close()
            manager.stop()
            server.shutdown()
            thread.join(timeout=5)


def test_overlapping_series_stay_distinguishable(app, clean_db):
    """两家每日数量完全相同时，折线重合不能让其中一个系列在图上消失。"""
    today = _seed(app)
    args = f"range=custom&start={today - timedelta(days=5)}&end={today}"
    manager, browser = _browser()
    with make_server("127.0.0.1", 0, app) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            page = browser.new_page(viewport=DESKTOP)
            _login(page, base)
            page.goto(base + f"/partners?{args}&compare=甲社&compare=乙社")
            page.wait_for_load_state("networkidle")
            dashes = page.evaluate(
                "() => [...document.querySelectorAll('svg.comparison polyline')]"
                ".map(p => getComputedStyle(p).strokeDasharray)"
            )
            assert len(dashes) == 2 and len(set(dashes)) == 2, dashes
            shot = page.locator("svg.comparison").screenshot()
            # 直接读原始字节，避开 getdata 的弃用路径（Pillow 14 会移除）。
            raw = PILImage.open(BytesIO(shot)).convert("RGB").tobytes()
            blue = green = 0
            for i in range(0, len(raw), 3):
                r, g, b = raw[i], raw[i + 1], raw[i + 2]
                if b > r + 40 and b > g + 20:
                    blue += 1
                elif g > r + 30 and g > b + 20:
                    green += 1
            assert blue > 100 and green > 100, (blue, green)
            page.close()
        finally:
            browser.close()
            manager.stop()
            server.shutdown()
            thread.join(timeout=5)
