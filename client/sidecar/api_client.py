"""与后端通信

所有请求统一走这里，方便集中处理超时、错误翻译和 API Key。
"""

from __future__ import annotations

import logging
import time
from datetime import date
from pathlib import Path
from typing import Any

import requests

from . import net

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 10
UPLOAD_TIMEOUT = 120  # 成品图可能十几 MB，慢网要留够时间
# 服务端 multipart 上限是「整个请求」，留 1MB 给表单字段与边界，避免卡在临界值
UPLOAD_OVERHEAD_BYTES = 1024 * 1024
# 没拿到服务端上限时的保守默认值（对应服务端默认 64MB）
DEFAULT_MAX_UPLOAD_BYTES = 63 * 1024 * 1024
# 同一进程内按 base_url 缓存；/status 每分钟会刷新一次
_MAX_UPLOAD_CACHE: dict[str, int] = {}
# 服务端业务日期（YYYY-MM-DD）：客户端"今天"以它为准，不认本机时钟
_SERVER_TODAY_CACHE: dict[str, tuple[date, float]] = {}


class ServerError(Exception):
    """服务端返回了业务错误（4xx/5xx），message 可直接展示给员工"""

    def __init__(self, message: str, status: int = 0, payload: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.payload = payload or {}


class ApiClient:
    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    @property
    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key}

    def _request(self, method: str, path: str, **kwargs) -> Any:
        url = f"{self.base_url}{path}"
        kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
        try:
            resp = net.request(method, url, headers=self._headers, **kwargs)
        except requests.ConnectionError as e:
            raise ServerError(f"连不上服务器 {self.base_url}，请检查网络或服务是否启动") from e
        except requests.Timeout as e:
            raise ServerError("服务器响应超时，请稍后重试") from e

        try:
            payload = resp.json()
        except ValueError:
            payload = {}

        if not isinstance(payload, dict):
            raise ServerError("服务器响应格式异常")
        if resp.status_code >= 400 or payload.get("ok") is not True:
            message = payload.get("error") or f"服务器返回 {resp.status_code}"
            raise ServerError(message, resp.status_code, payload)

        return payload

    def report_sync(self, payload: dict) -> None:
        self._request("POST", "/api/v1/sync-status", json=payload, timeout=5)

    # ========== 记录提交 ==========
    def submit_record(self, fields: dict, image_path: Path | None) -> dict:
        data = {k: ("" if v is None else str(v)) for k, v in fields.items()}
        files = None
        handle = None
        try:
            if image_path or fields.get("status") == "success":
                try:
                    if not image_path:
                        raise FileNotFoundError
                    handle = open(image_path, "rb")
                    if not handle.read(1):
                        raise OSError
                    handle.seek(0)
                except OSError as exc:
                    raise ServerError("图片缺失或无法读取，请恢复原文件后重新上传", 400, {"preserve": True}) from exc
                files = {"image": (image_path.name, handle, "application/octet-stream")}
                data["require_image"] = "1"
            payload = self._request(
                "POST", "/api/v1/records", data=data, files=files, timeout=UPLOAD_TIMEOUT
            )
            record = payload.get("data")
            if not isinstance(record, dict) or type(record.get("id")) is not int or record["id"] <= 0:
                raise ServerError("服务器未返回有效记录编号，暂未确认上传")
            if fields.get("status") == "success" and record.get("has_image") is not True:
                raise ServerError("记录已提交，但服务器未确认图片，请联系主管核对", 400, {"preserve": True})
            return record
        finally:
            if handle:
                handle.close()

    def report_generation_event(self, event: dict) -> dict:
        """上报一次生成运行事实；与图片/业务投稿完全解耦。"""
        payload = self._request(
            "POST", "/api/v1/generation-events", json=event, timeout=8
        )
        data = payload.get("data")
        if not isinstance(data, dict) or not data.get("event_id"):
            raise ServerError("服务器未确认诊断事件")
        return data

    def has_image(self, record_id: int) -> bool:
        """核对历史记录是否真的保留了成品图；不用原图重复上传。"""
        if type(record_id) is not int or record_id <= 0:
            return False
        try:
            response = self._request(
                "GET", f"/api/v1/records/{record_id}", timeout=DEFAULT_TIMEOUT
            )
        except ServerError as exc:
            if exc.status == 404:
                return False
            raise
        record = response.get("data") or {}
        return record.get("has_image") is True

    def health(self, timeout: float = 3) -> bool:
        # 空地址 / 出厂本机调试值：不发请求。否则每条记录、每次轮询都白等
        # 3 秒超时，甚至把探测打到员工自己电脑的 8080 上。
        from . import server_config

        base = (self.base_url or "").strip().rstrip("/")
        if not base or base == server_config.LOOPBACK_DEFAULT:
            return False
        try:
            sent_at = time.monotonic()
            resp = net.get(f"{self.base_url}/health", timeout=timeout)
            if resp.status_code != 200:
                return False
            payload = resp.json() if resp.content else {}
            if not isinstance(payload, dict) or payload.get("ok", True) is not True:
                return False
            limit_mb = int(payload.get("max_upload_mb") or 0)
            if limit_mb > 0:
                _MAX_UPLOAD_CACHE[self.base_url] = max(
                    1, limit_mb * 1024 * 1024 - UPLOAD_OVERHEAD_BYTES
                )
            today = str(payload.get("today") or "").strip()
            if today:
                ttl = min(60, max(0, int(payload.get("date_ttl", 0))))
                _SERVER_TODAY_CACHE[self.base_url] = (date.fromisoformat(today), sent_at + ttl)
            else:
                _SERVER_TODAY_CACHE.pop(self.base_url, None)
            return True
        except (requests.RequestException, ValueError, TypeError):
            return False

    def business_today(self, *, timeout: float = 3) -> date:
        """服务端的"业务日期"。

        员工机器的时钟被改过、时区设错时，本机 `date.today()` 会和服务端差一天，
        表现是"今天刚录的记录在历史里查不到"。所以日期边界一律以 `/health`
        回传的 `today` 为准，只在拿不到时退回本机日期（离线也要能看历史）。
        """
        cached = _SERVER_TODAY_CACHE.get(self.base_url)
        if cached and time.monotonic() < cached[1]:
            return cached[0]
        if self.health(timeout=timeout):
            refreshed = _SERVER_TODAY_CACHE.get(self.base_url)
            if refreshed:
                return refreshed[0]
        return date.today()

    def upload_limit_bytes(self) -> int:
        """服务端允许的单张成品图上限（字节）。

        优先用 /health 回传的 MAX_UPLOAD_MB；第一次还没探到就同步探一次。
        探测失败按保守默认值走，宁可本地先拦，也不要让 413 进队列。
        """
        cached = _MAX_UPLOAD_CACHE.get(self.base_url)
        if cached:
            return cached
        if self.health():
            cached = _MAX_UPLOAD_CACHE.get(self.base_url)
        return cached or DEFAULT_MAX_UPLOAD_BYTES

    def upload_limit_mb(self) -> float:
        return self.upload_limit_bytes() / 1024 / 1024

    # ========== 历史 ==========
    def list_records(
        self,
        employee: str,
        size: int = 60,
        start: str = "",
        end: str = "",
        page: int = 1,
        keyword: str = "",
        status: str = "",
        journal_name: str = "",
        journal_time: str = "",
        partner: str = "",
        facets: bool = False,
    ) -> dict:
        """返回 {items, total, page, pages, size}。

        服务端列表接口默认只查「今天往前 7 天」，不传 start/end 就永远
        看不到更早的记录——客户端必须显式指定区间，否则界面上的"累计"
        其实是"最近 7 天"（真实误导）。
        """
        params: dict[str, Any] = {"size": size, "page": max(1, int(page))}
        if keyword:
            params["q"] = keyword
        if status:
            params["status"] = status
        if journal_name:
            params["journal_name"] = journal_name
        if journal_time:
            params["journal_time"] = journal_time
        if partner:
            params["partner"] = partner
        if facets:
            params["facets"] = "1"
        if employee:
            params["employee"] = employee
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        payload = self._request("GET", "/api/v1/records", params=params)
        return {
            "items": payload.get("items", []),
            "total": int(payload.get("total") or 0),
            **({"export_limit": payload["export_limit"]} if "export_limit" in payload else {}),
            "page": int(payload.get("page") or 1),
            "pages": int(payload.get("pages") or 1),
            "size": int(payload.get("size") or size),
            **({"facets": payload.get("facets", {})} if facets else {}),
            **{key: payload[key] for key in ("today", "today_count") if key in payload},
        }

    def rename_journal(self, old: str, name: str) -> dict:
        return self._request(
            "POST", "/api/v1/journals/rename", json={"old": old, "name": name}, timeout=8
        )

    def export_records(
        self, employee: str, start: str = "", end: str = "", *, keyword="", status="",
        journal_name="", journal_time="", partner=""
    ) -> tuple[bytes, dict]:
        """按员工导出 CSV，返回 (内容, 响应头)。"""
        filters = dict(q=keyword, status=status, journal_name=journal_name,
                       journal_time=journal_time, partner=partner)
        params: dict[str, Any] = {k: v for k, v in filters.items() if v}
        if employee:
            params["employee"] = employee
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        try:
            resp = net.get(
                f"{self.base_url}/api/v1/records/export",
                headers=self._headers,
                params=params,
                timeout=60,
            )
        except requests.RequestException as e:
            raise ServerError(f"导出失败: {e}") from e
        if resp.status_code >= 400:
            raise ServerError(f"导出失败（HTTP {resp.status_code}）", resp.status_code)
        return resp.content, {k.lower(): v for k, v in resp.headers.items()}

    def fetch_image(self, record_id: int, thumb: bool = True) -> bytes:
        """浏览器里 <img> 带不了 API Key，所以由 sidecar 代取再转出去"""
        url = f"{self.base_url}/api/v1/records/{record_id}/image"
        # 大图走浏览器预览：TIFF 在服务端转 JPEG；JPEG/PNG 不受影响
        params = {"thumb": "1"} if thumb else {"preview": "1"}
        try:
            resp = net.get(url, headers=self._headers, params=params, timeout=DEFAULT_TIMEOUT)
        except requests.RequestException as e:
            raise ServerError(f"取图失败: {e}") from e
        if resp.status_code >= 400:
            raise ServerError("图片不存在", resp.status_code)
        return resp.content
