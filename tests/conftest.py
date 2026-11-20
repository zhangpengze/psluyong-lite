"""测试夹具：所有用例跑在临时目录，不碰真实数据"""

from __future__ import annotations

import os
import shutil
import tempfile
from io import BytesIO
from pathlib import Path

# 必须在导入 server.app.config 之前设置——模块级常量在 import 时就固化了
_TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="psluyong-lite-test-"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")
os.environ.setdefault("API_KEY", "test-api-key-1234567890")
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "admin-pass-123")
os.environ["DATA_DIR"] = str(_TEST_DATA_DIR)
os.environ["ENABLE_SCHEDULER"] = "0"
os.environ["PSLUYONG_DATA_DIR"] = str(_TEST_DATA_DIR / "client")
# 默认不接任何推送通道：谁本机 .env 里配了真通道，也不该让测试往外发消息
os.environ.pop("REPORT_SENDER", None)

import pytest  # noqa: E402

from server.app import create_app  # noqa: E402
from server.app.config import Config  # noqa: E402
from server.app.db import db  # noqa: E402

API_KEY = os.environ["API_KEY"]


@pytest.fixture(scope="session")
def app():
    application = create_app(Config)
    application.config.update(TESTING=True)
    yield application
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


@pytest.fixture()
def client(app):
    return app.test_client()


def post_login(client, username="admin", password="admin-pass-123", environ_base=None):
    """带 CSRF 的 /login POST。

    登录表单挂了 CSRF 校验：先 GET /login 让会话拿到 token，
    再从会话里取出来放进 _csrf 字段提交——与浏览器真实登录路径一致。
    """
    kwargs = {"environ_base": environ_base} if environ_base else {}
    client.get("/login", **kwargs)
    with client.session_transaction() as sess:
        token = sess.get("csrf_token", "")
    data = {"username": username, "password": password, "_csrf": token}
    return client.post("/login", data=data, **kwargs)


@pytest.fixture()
def admin_client(app):
    """已登录的后台会话"""
    c = app.test_client()
    resp = post_login(c)
    assert resp.status_code == 302, "管理员登录失败"
    return c


@pytest.fixture()
def admin_csrf(admin_client):
    """已登录会话 + 从页面 meta 取到的 CSRF 请求头。

    模拟后台真实写操作：先渲染页面拿 token，再带 X-CSRF-Token 调写接口。
    """
    import re

    html = admin_client.get("/dashboard").get_data(as_text=True)
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
    assert match, "后台页面缺少 CSRF meta 标签"
    return {"X-CSRF-Token": match.group(1)}


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """每条用例从空计数开始。

    限流是**跨请求**的状态：整个测试会话共用一个 app（同一来源 127.0.0.1），
    跑完几十条"提交记录"的用例之后，后面全部变成 429——失败信息还完全指错地方
    （看着像业务接口坏了）。生产里这个窗口只有 60 秒，测试里得手动清。
    """
    from server.app import ratelimit

    ratelimit._HITS.clear()
    yield


@pytest.fixture()
def clean_db(app):
    """每个用例前清空业务表，避免用例间互相污染"""
    with app.app_context():
        from server.app.models import Record

        Record.query.delete()
        db.session.commit()
    yield


@pytest.fixture()
def sample_image():
    """生成测试图的工厂。每次调用返回新的 BytesIO——复用同一个会在
    werkzeug 第一次读取后关闭，第二次提交直接 ValueError。"""
    from PIL import Image

    def make(width: int = 800, height: int = 500):
        buf = BytesIO()
        Image.new("RGB", (width, height), (37, 99, 235)).save(buf, "PNG")
        buf.seek(0)
        return buf

    return make


# ---------- 假通知通道 ----------
# 生产不内置任何通道（见 bot/notifier.py）；测试注册一个假通道，
# 既能断言"发出去的文本"，又不需要真的联网。


class FakeNotifier:
    """记录所有出站文本；默认发送成功。`problem` 非空时模拟未配置。"""

    name = "fake"

    def __init__(self):
        self.texts: list[str] = []
        self.calls: list[tuple[str, str | None, str]] = []
        self.ok = True
        self.message = "推送成功"
        self.problem = ""

    def config_problem(self, need_group: bool = True) -> str:
        return self.problem

    def send_text(self, content, group_id=None, description="通知"):
        self.calls.append((content, group_id, description))
        if not self.ok:
            return False, self.message
        self.texts.append(content)
        return True, self.message


@pytest.fixture()
def fake_notifier(monkeypatch):
    """注册一个假通知通道并设为当前通道；用例结束后摘掉。"""
    from bot import notifier

    fake = FakeNotifier()
    notifier.register(fake)
    monkeypatch.setattr(Config, "REPORT_SENDER", "fake")
    yield fake
    notifier._REGISTRY.pop("fake", None)
