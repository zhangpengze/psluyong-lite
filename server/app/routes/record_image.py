import logging

from flask import jsonify, request, send_file

from .. import storage
from ..services import archive_service, records_read
from ..storage import resolve_image_path

logger = logging.getLogger(__name__)


def get_record_image(record_id: int):
    # 软删除记录的文件刻意保留，回收站要能预览缩略图与原图
    record = records_read.get_record(record_id)
    want_thumb = request.args.get("thumb") == "1"
    stored = ""
    file_path = None
    if record:
        stored = record.thumb_path if want_thumb and record.thumb_path else record.image_path
        if stored:
            # 库里可能存着别的机器上的绝对路径（换机迁移），统一解析到当前 IMAGES_DIR
            file_path = resolve_image_path(stored)
        elif archive_service.find_archived_image(record_id, thumb=want_thumb) is None:
            return jsonify({"ok": False, "error": "该记录没有图片"}), 404
    elif archive_service.find_archived_image(record_id, thumb=want_thumb) is None:
        return jsonify({"ok": False, "error": "记录不存在"}), 404
    if file_path is None or not file_path.exists():
        # 运行目录没有时再看年度归档副本；将来管理员清理运行副本或恢复旧库后，
        # 历史记录仍可从归档目录取图。
        file_path = archive_service.find_archived_image(record_id, thumb=want_thumb)
    if file_path is None or not file_path.exists():
        logger.warning("图片文件缺失: record=%s stored=%s resolved=%s", record_id, stored, file_path)
        return jsonify({"ok": False, "error": "图片文件已丢失"}), 404

    # TIFF 原图浏览器不能解码：?preview=1 返回 JPEG；不带 preview 仍是原始归档文件。
    if request.args.get("preview") == "1" and not storage.is_browser_native_image(file_path):
        from io import BytesIO

        try:
            preview = storage.image_preview_bytes(file_path)
        except Exception as e:  # noqa: BLE001 - 坏图/不支持的编码不能把详情页打成 500
            logger.warning("生成图片预览失败: record=%s path=%s err=%s", record_id, file_path, e)
            return jsonify({"ok": False, "error": "图片预览生成失败，可下载原图查看"}), 422
        resp = send_file(BytesIO(preview), mimetype="image/jpeg", conditional=True)
    else:
        resp = send_file(file_path, conditional=True)
    # 缩略图内容按 record id 永恒不变，让浏览器直接吃缓存：翻页/刷新时
    # 少发 20 个条件请求，列表体感立刻不同。private 是防止中间代理
    # 把内网成品图缓存给没登录的人。
    resp.headers["Cache-Control"] = (
        "private, max-age=604800, immutable" if want_thumb else "private, max-age=60"
    )
    return resp
