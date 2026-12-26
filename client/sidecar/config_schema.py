"""客户端配置的"形状"：字段定义、默认值、写入校验

和落盘逻辑（config.py）分开放：这里只描述"配置长什么样、什么值算合法"，
完全不碰磁盘。两块以前挤在一个文件里，一改就担心碰坏另一半。

路径常量也在这里——它们是默认值的来源（比如 template_dir 默认指向
%APPDATA%/psluyong-lite/templates），落盘那边只管怎么安全地写。
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def app_data_dir() -> Path:
    override = os.getenv("PSLUYONG_DATA_DIR")
    if override:
        return Path(override)
    base = os.getenv("APPDATA") or os.path.expanduser("~")
    return Path(base) / "psluyong-lite"


DATA_DIR = app_data_dir()
CONFIG_PATH = DATA_DIR / "config.json"
CACHE_DIR = DATA_DIR / "cache"
TEMPLATE_CACHE = CACHE_DIR / "templates"
QUEUE_DIR = DATA_DIR / "pending"
# 待补传记录的成品图副本：入队时复制一份，员工事后清理输出目录也不丢图
IMAGE_BUFFER_DIR = DATA_DIR / "pending_images"
# 员工把自己的 PSD 模板放这里，客户端扫这个目录出下拉框
DEFAULT_TEMPLATE_DIR = DATA_DIR / "templates"

MAX_PARTNERS = 200
MAX_NAME_LEN = 100


@dataclass
class ClientConfig:
    server_url: str = "http://127.0.0.1:8080"
    api_key: str = ""
    employee_name: str = ""
    ps_path: str = ""
    # 钉住的 Photoshop 版本（版本专属 COM ProgID，如 Photoshop.Application.180）。
    # 空 = 自动：沿用版本无关 ProgID + 最高版本识别，单版本机器无需关心。
    ps_progid: str = ""
    output_dir: str = field(default_factory=lambda: str(Path.home() / "Documents" / "期刊投稿"))
    # 成品自动备份：只在本机额外复制一份，不参与服务器上传
    backup_enabled: bool = False
    backup_dir: str = ""
    jpg_quality: int = 10
    auto_clear: bool = True
    last_template_id: str = ""
    last_partner: str = ""
    # 合作代理名单：员工自己维护，存本机，断网也能选
    partners: list[str] = field(default_factory=list)
    # PSD 模板所在目录（员工把模板文件拷进去即可）
    template_dir: str = field(default_factory=lambda: str(DEFAULT_TEMPLATE_DIR))
    # 每个 PSD 由本机维护的所属期刊与主界面是否展示
    template_catalog: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 员工在本机维护的期刊预设，上传 PSD 后从这里选择所属期刊
    journal_presets: list[str] = field(default_factory=list)
    # 模板里两组待替换的查找文字（全局固定，和原项目一致，在设置页修改）
    author_placeholder: str = "{{作者}}"
    title_placeholder: str = "{{标题}}"
    # 成品图命名：author = 作者.jpg / author_title = 作者_标题.jpg
    # 同名自动加 (2)(3)，不覆盖已有文件
    filename_rule: str = "author_title"
    # 窗口三件套：置顶 / 贴边（left/right/top/空） / 上次窗口位置（-1 表示未记录）
    always_on_top: bool = False
    dock_side: str = ""
    # 拖到屏幕边缘 24px 内松手自动贴边（设置里可关）
    auto_dock: bool = True
    # 关闭主窗 = 隐藏到托盘（防误关）；关掉则关闭即退出
    close_to_tray: bool = True
    win_x: int = -1
    win_y: int = -1
    # 记录窗 / 设置窗各自的位置记忆（-1 表示未记录，打开时居中）
    history_win_x: int = -1
    history_win_y: int = -1
    settings_win_x: int = -1
    settings_win_y: int = -1
    theme: str = "dark"
    notice_enabled: bool = True
    notice_position: str = "center"
    notice_duration_ms: int = 3800
    # 新手引导只在首次启动弹一次；完成或跳过后落盘，换窗口/清缓存都不会再弹
    setup_wizard_done: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def clean_partners(value: object) -> list[str]:
    """兼容旧调用：列表规整，同时把超过上限视为已规范的结果。

    HTTP 写入的严格拒绝在 config_validate.sanitize_config_patch 中完成；
    这里仍用于读取坏配置时逐字段纠正。
    """
    if not isinstance(value, (list, tuple)):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in value:
        name = str(raw).strip()
        if not name or len(name) > MAX_NAME_LEN or name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
        if len(cleaned) >= MAX_PARTNERS:
            break
    return cleaned


def clean_journal_presets(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in value:
        name = str(raw).strip()[:200]
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        cleaned.append(name)
        if len(cleaned) >= 200:
            break
    return cleaned


def template_dir_of(cfg: "ClientConfig") -> Path:
    """配置为空时回落到默认目录，避免空字符串变成当前工作目录"""
    return Path(cfg.template_dir) if cfg.template_dir else DEFAULT_TEMPLATE_DIR


def clean_template_catalog(value: object) -> dict[str, dict[str, Any]]:
    """只保存本机模板名、手工归属期刊名、是否展示；坏项丢弃。"""
    if not isinstance(value, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for raw_name, raw in value.items():
        name = str(raw_name or "").strip()
        if not name or len(name) > 255 or not isinstance(raw, dict):
            continue
        journal = str(raw.get("journal") or "").strip()[:200]
        shown = raw.get("show", True)
        cleaned[name] = {"journal": journal, "show": bool(shown)}
    return cleaned
