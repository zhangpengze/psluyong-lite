"""模板与合作代理字典路由（拆自 server.py）：/templates* /dicts。

模板和合作代理名单都由员工本机维护（存在配置里），断网也能用；
本文件只做编排，文件系统判断在 file_ops.py。
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from flask import Flask, Response, jsonify, request

from .config import load_config, template_dir_of, update_config
from .api_client import ServerError
from .template_preview import embedded_preview
from .file_ops import (
    _ensure_template,
    MAX_TEMPLATE_BYTES,
    validate_psd,
    TEMPLATE_SUFFIX,
    _unique_target,
    list_local_templates,
    sanitize_psd_name,
)

logger = logging.getLogger(__name__)


def register_template_routes(app: Flask, _client=None) -> None:
    # ========== 模板 / 合作代理（都由员工本机维护）==========
    @app.get("/templates")
    def templates():
        cfg = load_config()
        base = template_dir_of(cfg)
        items = list_local_templates(cfg)
        payload: dict = {"ok": True, "items": items, "template_dir": str(base)}
        if not base.is_dir():
            payload["warning"] = "模板目录不存在，请到设置里填写正确的路径"
        elif not items:
            payload["warning"] = f"模板目录里还没有 {TEMPLATE_SUFFIX} 文件"
        return jsonify(payload)

    @app.get("/templates/visible")
    def visible_templates():
        """主界面只拿已指定期刊且勾选展示的模板，设置页仍拿完整目录。"""
        cfg = load_config()
        items = [
            item for item in list_local_templates(cfg)
            if item.get("show") is True and item.get("journal")
        ]
        base = template_dir_of(cfg)
        warning = ""
        if not base.is_dir():
            warning = "模板目录不存在，请到设置里填写正确的路径"
        elif not items:
            warning = "还没有已展示的模板，请到设置中选择所属期刊并勾选展示"
        return jsonify(ok=True, items=items, template_dir=str(base), warning=warning)

    @app.get("/templates/thumbnail")
    def thumbnail():
        try:
            path, _ = _ensure_template(load_config(), request.args.get("id", ""))
            data = embedded_preview(path)
        except (ServerError, OSError):
            data = None
        if not data:
            return Response(status=204)
        return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/templates/upload")
    def upload_templates():
        """员工上传 PSD：一次可选多个，落到本机模板目录"""
        files = request.files.getlist("files")
        if not files:
            return jsonify({"ok": False, "error": "没有收到文件"}), 400

        cfg = load_config()
        base = template_dir_of(cfg)
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return jsonify({"ok": False, "error": f"模板目录不可写：{e}"}), 200

        saved: list[str] = []
        errors: list[str] = []
        catalog = dict(cfg.template_catalog)
        for item in files:
            raw_name = item.filename or ""
            if not raw_name.lower().endswith(TEMPLATE_SUFFIX):
                errors.append(f"{raw_name or '(未命名)'}：只支持 {TEMPLATE_SUFFIX} 文件")
                continue
            item.stream.seek(0, os.SEEK_END)
            size = item.stream.tell()
            item.stream.seek(0)
            if size > MAX_TEMPLATE_BYTES:
                limit = MAX_TEMPLATE_BYTES // (1024 * 1024)
                errors.append(f"{raw_name}：超过单文件上限 {limit} MB")
                continue
            try:
                validate_psd(item.stream)
                target = _unique_target(base, sanitize_psd_name(raw_name))
                item.save(target)
            except ServerError as e:
                errors.append(f"{raw_name}：{e.message}")
                continue
            except OSError as e:
                errors.append(f"{raw_name}：保存失败（{e}）")
                continue
            saved.append(target.name)
            catalog[target.name] = {"journal": "", "show": False}
            logger.info("模板已上传 %s (%d KB)", target.name, target.stat().st_size // 1024)

        if saved:
            # 用写回后的配置回列表：旧 cfg 里没有刚登记的 catalog 条目，
            # list_local_templates 会把新 PSD 当成“升级前已有模板”，
            # journal 回落成文件名、show=True，与磁盘上的待归属状态相反。
            cfg = update_config({"template_catalog": catalog})
        return jsonify(
            {
                "ok": bool(saved),
                "saved": saved,
                "errors": errors,
                "items": list_local_templates(cfg),
            }
        )

    @app.post("/templates/delete")
    def delete_template():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name") or "")
        # 只允许删模板目录里的一级文件，挡住 ../ 之类的路径穿越
        if not name or Path(name).name != name or not name.lower().endswith(TEMPLATE_SUFFIX):
            return jsonify({"ok": False, "error": "模板名不合法"}), 400

        cfg = load_config()
        target = template_dir_of(cfg) / name
        try:
            target.unlink()
        except FileNotFoundError:
            return jsonify({"ok": False, "error": "模板已不存在"}), 200
        except OSError as e:
            return jsonify({"ok": False, "error": f"删除失败：{e}"}), 200

        logger.info("模板已删除 %s", name)
        cfg = load_config()
        if name in cfg.template_catalog:
            catalog = dict(cfg.template_catalog)
            catalog.pop(name, None)
            cfg = update_config({"template_catalog": catalog})
        return jsonify({"ok": True, "items": list_local_templates(cfg)})

    @app.post("/templates/settings")
    def template_settings():
        """上传后的 PSD 可逐个指定所属期刊，并决定是否出现在主界面下拉框。"""
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("filename") or "")
        journal = str(payload.get("journal") or "").strip()[:200]
        show = bool(payload.get("show", True))
        if not name or Path(name).name != name or not name.lower().endswith(TEMPLATE_SUFFIX):
            return jsonify(ok=False, error="模板名不合法"), 400
        if not journal:
            return jsonify(ok=False, error="请先选择所属期刊"), 400
        cfg = load_config()
        target = template_dir_of(cfg) / name
        if not target.is_file():
            return jsonify(ok=False, error="模板文件不存在"), 404
        catalog = dict(cfg.template_catalog)
        catalog[name] = {"journal": journal, "show": show}
        try:
            cfg = update_config({"template_catalog": catalog})
        except Exception:
            logger.exception("保存模板归属失败")
            return jsonify(ok=False, error="保存模板设置失败，请稍后重试"), 503
        return jsonify(ok=True, items=list_local_templates(cfg))

    @app.post("/templates/open-dir")
    def open_template_dir():
        """把模板目录建出来再打开，省得员工自己找路径"""
        cfg = load_config()
        base = template_dir_of(cfg)
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return jsonify({"ok": False, "error": f"无法创建目录：{e}"}), 200
        try:
            if sys.platform == "win32":
                os.startfile(base)  # type: ignore[attr-defined]
            else:
                return jsonify({"ok": False, "error": "仅 Windows 支持"}), 200
        except OSError as e:
            return jsonify({"ok": False, "error": f"打开失败：{e}"}), 200
        return jsonify({"ok": True, "path": str(base)})

    @app.get("/dicts")
    def dicts():
        """合作代理名单存在本机配置里，断网也能选"""
        cfg = load_config()
        return jsonify({"ok": True, "grouped": {"partner": cfg.partners}})

    @app.post("/templates/journals/preset")
    def journal_preset():
        """员工端期刊预设增删改；仅改本机名单，不改历史投稿与 PSD。"""
        payload = request.get_json(silent=True) or {}
        action = str(payload.get("action") or "")
        name = str(payload.get("name") or "").strip()[:200]
        old = str(payload.get("old") or "").strip()[:200]
        if action not in ("add", "rename", "remove") or (not name and action != "remove"):
            return jsonify(ok=False, error="期刊预设操作无效"), 400
        cfg = load_config()
        presets = list(cfg.journal_presets)
        catalog = dict(cfg.template_catalog)
        if action == "add":
            if not name:
                return jsonify(ok=False, error="请填写期刊名称"), 400
            if name not in presets:
                presets.append(name)
        elif action == "rename":
            if old not in presets or not name:
                return jsonify(ok=False, error="请选择要修改的期刊预设"), 400
            if name in presets and name != old:
                return jsonify(ok=False, error="目标期刊名称已存在"), 409
            if _client is not None:
                try:
                    _client(cfg).rename_journal(old, name)
                except Exception as exc:  # noqa: BLE001 - 改名必须先同步标准身份
                    message = getattr(exc, "message", "暂时无法同步期刊，请稍后重试")
                    return jsonify(ok=False, error=str(message)), 503
            presets = [name if item == old else item for item in presets]
            for filename, setting in list(catalog.items()):
                if setting.get("journal") == old:
                    catalog[filename] = {**setting, "journal": name}
        else:
            if old not in presets:
                return jsonify(ok=False, error="期刊预设不存在"), 404
            presets = [item for item in presets if item != old]
            for filename, setting in list(catalog.items()):
                if setting.get("journal") == old:
                    catalog[filename] = {**setting, "journal": "", "show": False}
        try:
            update_config({"journal_presets": presets, "template_catalog": catalog})
        except Exception:  # noqa: BLE001 - 本机配置写失败时尽量回退刚做的服务端改名
            rolled_back = False
            if action == "rename" and _client is not None:
                try:
                    _client(cfg).rename_journal(name, old)
                    rolled_back = True
                except Exception:  # noqa: BLE001 - 回退失败由错误提示明确告知
                    logger.exception("本地保存失败且服务端期刊改名回退失败 old=%s name=%s", old, name)
            logger.exception("保存期刊预设失败")
            message = "保存本机配置失败，期刊改名未保存，请稍后重试"
            if action == "rename" and _client is not None and not rolled_back:
                message = "本机配置保存失败，且服务端期刊改名自动回退失败；请稍后重试并联系主管核对"
            return jsonify(
                ok=False,
                error=message,
            ), 503
        return jsonify(ok=True, presets=presets, items=list_local_templates(load_config()))
