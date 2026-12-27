"""本机 Photoshop 定位与版本（拆自 server.py）。

识别结果只用于两件事——给记录写 ps_version、以及在设置页展示；
COM 连接本身用版本无关的 ProgID，识别不到也不拦生成。
"""

from __future__ import annotations

from .ps_detect import PSInstall, detect_photoshop


def _resolve_ps(cfg) -> PSInstall:
    """当前机器上的 Photoshop：手填优先，否则自动识别（任意版本/任意盘符）。

    识别结果只用于两件事——给记录写 ps_version、以及在设置页展示。
    COM 连接本身用版本无关的 ProgID，装哪版都能连，所以识别不到
    也不该拦住生成（员工可以手动指定路径）。
    """
    return detect_photoshop(
        getattr(cfg, "ps_path", "") or "",
        getattr(cfg, "ps_progid", "") or "",
    )
