"""服务器连接的"是否已配置"判定（前后端口径一致的唯一出口）。

空地址 = 员工选择仅本机使用：出图照常，记录进离线队列，配置后自动补传。
出厂默认 http://127.0.0.1:8080 是本机调试值，对员工等于没配——
记录若发向它只会打到员工自己的电脑，永远到不了主管后台。
"""

from __future__ import annotations

from urllib.parse import urlparse

LOOPBACK_DEFAULT = "http://127.0.0.1:8080"


def configured(cfg) -> bool:
    raw = (getattr(cfg, "server_url", "") or "").strip().rstrip("/")
    if not raw or raw == LOOPBACK_DEFAULT:
        return False
    try:
        host = (urlparse(raw).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    if host.startswith("127.") or host in ("localhost", "0.0.0.0", "::", "::1"):
        return False
    return True
