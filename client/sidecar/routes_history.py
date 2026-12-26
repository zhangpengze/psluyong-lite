"""历史记录路由（拆自 server.py）：/history 区间查询、/history/<id>/image 图片代理。

客户端只看自己的记录；区间语义（today/7/30/all/custom）在这里收口，
_client 由 create_sidecar 晚绑定传入（monkeypatch 兼容见 server.py）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from flask import Flask, jsonify, request

from .api_client import ServerError
from .config import load_config


def register_history_routes(app: Flask, _client) -> None:
    # ========== 历史（客户端只看自己的）==========
    # 服务端列表接口默认区间是「今天往前 7 天」，客户端要自己声明区间，
    # 否则「累计记录」会缩水成「最近 7 天」。
    # today/7/30/all 是快捷档；custom 是员工自己在界面上选的起止日期
    # （"我想看 9 月那批"），起止都由前端给，这里只做合法性与方向校验。
    HISTORY_RANGES = {"today": 1, "7": 7, "30": 30, "all": 0}
    HISTORY_ALL_START = date(2000, 1, 1)

    def _query_date(name):
        """YYYY-MM-DD → date；空或脏值返回 None（脏值不该让整页记录挂掉）"""
        raw = (request.args.get(name) or "").strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None

    def _resolve_range(today):
        """把 range/start/end 收敛成 (raw_range, start_d, end_d)。

        today 由调用方从服务端业务日期传入——客户端本机时钟不可信。
        """
        raw_range = str(request.args.get("range") or "7")

        if raw_range == "custom":
            start_d = _query_date("start")
            end_d = _query_date("end")
            # 只填一头就补另一头：只填起 → 到今天；只填止 → 就只看那一天。
            # 两头都没填等于没筛，退回近 7 天（不能让空区间把列表清空）。
            if start_d and not end_d:
                end_d = today
            elif end_d and not start_d:
                start_d = end_d
            if not start_d or not end_d:
                raw_range = "7"

        if raw_range != "custom":
            if raw_range not in HISTORY_RANGES:
                raw_range = "7"
            days = HISTORY_RANGES[raw_range]
            end_d = today
            start_d = HISTORY_ALL_START if days == 0 else today - timedelta(days=days - 1)

        if start_d > end_d:
            start_d, end_d = end_d, start_d
        return raw_range, start_d, end_d

    def _filters():
        return {key: value for key, name in (("keyword", "q"), ("status", "status"),
                ("journal_name", "journal_name"), ("journal_time", "journal_time"),
                ("partner", "partner"))
                if (value := request.args.get(name, "").strip())}

    @app.get("/history")
    def history():
        cfg = load_config()
        if not cfg.employee_name:
            today = _client(cfg).business_today()
            return jsonify(
                {"ok": True, "items": [], "total": 0, "range": "7", "start": "", "end": "", "today": today.isoformat()}
            )

        client = _client(cfg)
        today = client.business_today()
        raw_range, start_d, end_d = _resolve_range(today)

        # 分页由前端控制：默认每页 50，最多 200（服务端同样上限）。
        # 不再用"区间大就固定拉 200"的硬截断——历史超过 200 条时员工
        # 根本翻不到更早的记录。
        try:
            page = max(1, int(request.args.get("page") or 1))
        except ValueError:
            page = 1
        try:
            size = min(200, max(1, int(request.args.get("size") or 50)))
        except ValueError:
            size = 50

        filters = _filters()
        if page == 1 and request.args.get("facets") == "1":
            filters["facets"] = True
        from . import server_config

        if not server_config.configured(cfg):
            # 仅本机使用：不发网络请求，前端据此展示本地队列而不是红条报错
            return jsonify(
                ok=False, server_unconfigured=True,
                error="未连接服务器", items=[], total=0, page=page, pages=1,
                range=raw_range, start=start_d.isoformat(), end=end_d.isoformat(),
                today=today.isoformat(),
            ), 200
        try:
            data = client.list_records(
                cfg.employee_name,
                size=size,
                page=page,
                start=start_d.isoformat(),
                end=end_d.isoformat(),
                **filters,
            )
            return jsonify(
                {
                    "ok": True,
                    "items": data["items"],
                    "total": data["total"],
                    "export_limit": data.get("export_limit"),
                    "facets": data.get("facets"),
                    "page": data.get("page", page),
                    "pages": data.get("pages", 1),
                    "range": raw_range,
                    # 回显真正生效的区间：前端直接显示它，省得自己再算一遍
                    # （"只填了起始日"到底查到哪天，界面上必须能看见）
                    "start": start_d.isoformat(),
                    "end": end_d.isoformat(),
                    "size": data.get("size", size),
                    # 业务日期以服务端为准，前端用它做"今天"的上限与默认区间
                    "today": data.get("today") or today.isoformat(),
                    "today_count": data.get("today_count"),
                }
            )
        except ServerError as e:
            return jsonify(
                {
                    "ok": False,
                    "error": e.message,
                    "items": [],
                    "total": 0,
                    "page": page,
                    "pages": 1,
                    "range": raw_range,
                    "start": start_d.isoformat(),
                    "end": end_d.isoformat(),
                }
            ), 200

    @app.get("/history/export")
    def history_export():
        """导出员工自己的记录（CSV）。

        服务端导出接口本来就支持 employee 筛选，这里只负责把字节落盘到
        本机 exports 目录；不让 webview 走 <a download>（Windows 上偶发没反应）。
        """
        from .config import app_data_dir  # 延迟导入，避免模块循环

        cfg = load_config()
        if not cfg.employee_name:
            return jsonify({"ok": False, "error": "请先在设置里填写你的姓名"}), 400
        raw_range, start_d, end_d = _resolve_range(_client(cfg).business_today())
        try:
            content, headers = _client(cfg).export_records(
                cfg.employee_name, start=start_d.isoformat(), end=end_d.isoformat(), **_filters()
            )
        except ServerError as e:
            return jsonify({"ok": False, "error": e.message}), 200

        export_dir = app_data_dir() / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        # 「全部」的起点是 2000-01-01 这个哨兵值，写进文件名会被当成 bug；
        # 这种区间用「截至」表达，其余仍用真实起止日期
        span = f"截至{end_d:%Y%m%d}" if start_d == HISTORY_ALL_START else f"{start_d:%Y%m%d}_{end_d:%Y%m%d}"
        filters = _filters()
        label = {"success": "成功", "failed": "失败"}.get(filters.get("status"))
        if filters and (not label or len(filters) > 1):
            label = "已筛选"
        stem = "_".join(part for part in ("我的录用记录", span, label, datetime.now().strftime("%H%M%S")) if part)
        # 独占创建，避免同一秒内或多个窗口的导出相互覆盖。
        try:
            suffix = 0
            while True:
                target = export_dir / (stem + (f"_{suffix}" if suffix else "") + ".csv")
                try:
                    output = target.open("xb")
                except FileExistsError:
                    suffix += 1
                    continue
                try:
                    with output:
                        output.write(content)
                except OSError:
                    target.unlink(missing_ok=True)
                    raise
                break
        except OSError:
            return jsonify(ok=False, error="无法写入 CSV，请关闭已打开的文件并检查磁盘空间")
        return jsonify(
            {
                "ok": True,
                "path": str(target),
                "dir": str(export_dir),
                "range": raw_range,
                "start": start_d.isoformat(),
                "end": end_d.isoformat(),
                "bytes": len(content),
                "truncated": headers.get("x-export-truncated") == "1",
                "total": headers.get("x-export-total") or "",
            }
        )

    @app.get("/history/<int:record_id>/image")
    def history_image(record_id: int):
        from flask import Response

        cfg = load_config()
        try:
            content = _client(cfg).fetch_image(record_id, thumb=request.args.get("full") != "1")
        except ServerError as e:
            return jsonify({"ok": False, "error": e.message}), e.status or 404
        resp = Response(content, mimetype="image/jpeg")
        # 图片是可变资源（同一条记录可能被重新生成/管理员替换），前端带 ?v=created_at
        # 做版本区分；这里只是允许浏览器缓存，避免每次进记录页都重拉几十张缩略图
        resp.headers["Cache-Control"] = "private, max-age=86400"
        return resp
