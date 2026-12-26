"""自动识别本机安装的 Photoshop：任意版本、任意盘符。

为什么不让员工手填路径：COM 连接走的是版本无关的 ProgID
（``Photoshop.Application``），CS6 到 2025 装哪版都能连。路径只在两处用得上——
读 exe 的文件版本写进记录、以及在设置里展示。就为这两件事让员工记住
"Adobe Photoshop 2024" 装到哪个盘，是一道白花的门槛（真实踩坑：
有人装在 D 盘，扫描 C 盘找不到，于是设置里永远空着）。

识别顺序（都找不到才轮到员工手动填）：

1. 设置里手填的路径 —— 员工明确指定时以他为准
2. 注册表 ``App Paths\\Photoshop.exe`` —— Adobe 自己注册的"默认 PS"，
   CS6 / CC / 2020+ 全都有，且不受装在哪个盘影响
3. 卸载信息里的 ``InstallLocation``（DisplayName 含 Adobe Photoshop，
   排除 Elements：那不是我们要自动化的东西）
4. 常见安装目录扫描 —— 兜底，给手工挪过目录、注册表被清理过的机器

多个候选时取**版本最高**的那个：COM 的 ProgID 解析到的通常也是最新版，
两者保持一致，员工看到的才和实际驱动 PS 的是同一个。

非 Windows / 读不到注册表都不抛错，返回 ``found=False``——
识别不出就让设置页显示"未识别"，由员工决定，而不是让生成流程崩在探测上。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Tuple

logger = logging.getLogger(__name__)

# 一个候选来源：无参，返回它找到的 exe 路径列表
Collector = Callable[[], List[str]]

# 常见的 Photoshop 安装根。只放"几乎不会变"的几处，
# 具体版本号交给目录名匹配（见 _INSTALL_DIR_RE）。
_SCAN_ROOTS: Tuple[str, ...] = (
    r"C:\Program Files\Adobe",
    r"C:\Program Files (x86)\Adobe",
    r"D:\Program Files\Adobe",
    r"D:\Program Files (x86)\Adobe",
)

# 目录名里能认出是 Photoshop 的写法：2024 / CC 2015 / CS6 / CC
_INSTALL_DIR_RE = re.compile(
    r"photoshop\s*((?:cc\s*)?(?:\d{4}|cs\s*\d+|cc))\b", re.IGNORECASE
)
# "CS6" → 2012、"CC" → 2013，用于把老版本号排到正确的位置
_CS_YEAR = {"cs1": 2002, "cs2": 2004, "cs3": 2006, "cs4": 2008, "cs5": 2010, "cs6": 2012, "cc": 2013}


@dataclass
class PSInstall:
    """识别结果。found=False 时 path/version 为空串。

    override_missing：员工手填的路径不存在。这时不假装"没装 PS"——
    会自动识别顶上（生成不该被一个失效的手填值卡住），但把真相带回去，
    让设置页能提示一句"你填的路径已失效"。

    progid：该安装对应的版本专属 COM ProgID（如 Photoshop.Application.180）。
    多版本共存机器上版本无关 ProgID 的注册可能指向另一版（真实踩坑：
    CurVer 声明 2024 而 CLSID 仍指向 CS6），连接时用版本专属 ProgID 才稳。
    installs：本机全部已识别安装（含选中的这个），设置页据此提供版本选择。
    """

    path: str = ""
    version: str = ""
    source: str = "none"  # config | app-paths | uninstall | scan | none
    override_missing: bool = False
    progid: str = ""
    installs: List[dict] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return bool(self.path)

    def to_dict(self) -> dict:
        """给 /status 用：source 顺手翻成人话，前端不用再维护一张映射表。"""
        return {
            "path": self.path,
            "version": self.version,
            "source": self.source,
            "source_label": describe_source(self.source),
            "found": self.found,
            "override_missing": self.override_missing,
            "progid": self.progid,
            "installs": list(self.installs),
        }


# ========== 纯函数（可单测，不碰注册表）==========


def _year_from_name(name: str) -> int:
    """从 'Adobe Photoshop 2024' / 'CS6' / 'CC 2015' 里取一个可排序的年份。

    返回 0 表示认不出来。排序用，不需要精确到月份。
    """
    m = re.search(r"(20\d{2})", name)
    if m:
        return int(m.group(1))
    m = re.search(r"\bcs\s*(\d+)\b", name, re.IGNORECASE)
    if m:
        return _CS_YEAR.get(f"cs{m.group(1)}", 0)
    if re.search(r"\bcc\b", name, re.IGNORECASE):
        return _CS_YEAR["cc"]
    return 0


def _file_version(path: str) -> str:
    """读 exe 的文件版本（13.0.0 这种）。读不到就返回空串。"""
    if not path or not os.path.exists(path):
        return ""
    try:
        import win32api  # type: ignore

        info = win32api.GetFileVersionInfo(path, "\\")
        ms, ls = info["FileVersionMS"], info["FileVersionLS"]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}"
    except Exception:  # noqa: BLE001 - 读不到版本不影响识别本身
        return ""


def version_sort_key(path: str) -> Tuple[int, ...]:
    """候选之间的排序键：文件版本优先，退到目录名里的年份。

    为什么需要两套：装在 D 盘的绿色版/精简版可能读不到文件版本信息，
    这时至少还能按 "Adobe Photoshop 2024" 这种目录名排。
    元组长度不齐也能比（Python 逐项比，短的先尽先小），不用补齐。
    """
    file_ver = _file_version(path)
    if file_ver:
        nums = tuple(int(x) for x in file_ver.split(".") if x.isdigit())
        if nums:
            return nums
    return (_year_from_name(os.path.basename(os.path.dirname(path))), 0, 0)


def pick_best(candidates: Iterable[str]) -> str:
    """多个候选里挑版本最高的；全认不出年份时返回第一个存在的。"""
    existing = [c for c in candidates if c and os.path.exists(c)]
    if not existing:
        return ""
    return max(existing, key=version_sort_key)


def is_photoshop_exe(path: str) -> bool:
    return bool(path) and os.path.basename(path).lower() == "photoshop.exe"


# ========== 采集候选（碰系统，Windows 专属）==========


def _from_app_paths() -> List[str]:
    """App Paths\\Photoshop.exe 的默认值：Adobe 注册的"默认 PS"。"""
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows
        return []
    out: List[str] = []
    # 64 位 PS 写在 WOW6432Node 下，32 位写在上层，两处都要看
    keys = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Photoshop.exe",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\Photoshop.exe",
    ]
    for key in keys:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                value = str(winreg.QueryValue(k, None) or "")
        except OSError:
            continue
        if is_photoshop_exe(value):
            out.append(value)
    return out


def _from_uninstall() -> List[str]:
    """卸载信息里的 InstallLocation。DisplayName 必须含 Adobe Photoshop。"""
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows
        return []
    out: List[str] = []
    bases = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ]
    for base in bases:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
                count = winreg.QueryInfoKey(root)[0]
                for i in range(count):
                    sub = winreg.EnumKey(root, i)
                    try:
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{sub}") as k:
                            name = str(winreg.QueryValueEx(k, "DisplayName")[0])
                            if "photoshop" not in name.lower():
                                continue
                            # Elements 是另一款软件，没有 Photoshop.Application COM
                            if "elements" in name.lower():
                                continue
                            install = str(winreg.QueryValueEx(k, "InstallLocation")[0] or "")
                    except OSError:
                        continue
                    if not install:
                        continue
                    candidate = os.path.join(install, "Photoshop.exe")
                    if is_photoshop_exe(candidate):
                        out.append(candidate)
        except OSError:
            continue
    return out


def _from_scan() -> List[str]:
    """扫常见安装根。装在别的盘就只能靠注册表那两条路了。"""
    out: List[str] = []
    for root in _SCAN_ROOTS:
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            if not _INSTALL_DIR_RE.search(name):
                continue
            candidate = os.path.join(root, name, "Photoshop.exe")
            if is_photoshop_exe(candidate):
                out.append(candidate)
    return out


# 默认采集顺序：越靠前越可信（见模块 docstring）
DEFAULT_COLLECTORS: Tuple[Tuple[str, Collector], ...] = (
    ("app-paths", _from_app_paths),
    ("uninstall", _from_uninstall),
    ("scan", _from_scan),
)


def _versioned_progids() -> List[Tuple[str, str]]:
    """注册表里全部版本专属 ProgID -> (progid, exe 路径)。

    不做「版本号 -> 年份」硬编码映射：直接读每个 Photoshop.Application.N 的
    CLSID\\LocalServer32，拿 Adobe 自己登记的 exe 路径。装了几个版本、
    绿色版有没有注册，注册表说了算。
    """
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows
        return []
    out: List[Tuple[str, str]] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "")
    except OSError:
        return []
    with root:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(root, index)
            except OSError:
                break
            index += 1
            if not re.fullmatch(r"Photoshop\.Application\.\d+", name):
                continue
            exe = _local_server_exe(name)
            if exe and is_photoshop_exe(exe):
                out.append((name, exe))
    return out


def _local_server_exe(progid: str) -> str:
    """ProgID -> CLSID -> LocalServer32 的 exe 路径（去掉 /Automation 参数）。"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID") as k:
            clsid = str(winreg.QueryValue(k, None) or "")
        if not clsid:
            return ""
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32"
        ) as k:
            command = str(winreg.QueryValue(k, None) or "")
    except OSError:
        return ""
    command = command.strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else ""
    # 未加引号时按 /Automation 参数切；路径里有空格但没有参数的登记也认
    lowered = command.lower()
    marker = lowered.find(".exe")
    return command[: marker + 4] if marker >= 0 else command


def list_installs(
    collectors: Iterable[Tuple[str, Collector]] = DEFAULT_COLLECTORS,
    progid_map: Iterable[Tuple[str, str]] | None = None,
) -> List[dict]:
    """本机全部 Photoshop 安装：三路候选 + 版本专属 ProgID 登记，合并去重。

    版本从高到低排；每项带 path/version/progid/label。progid 为空表示
    该安装没有版本专属 COM 登记（绿色版），无法被"版本选择"钉住。
    progid_map 可注入（测试不碰真注册表）；None 时读系统注册表。
    """
    pairs = list(_versioned_progids() if progid_map is None else progid_map)
    by_path: dict[str, dict] = {}

    def add(path: str, source: str, progid: str = "") -> None:
        key = os.path.normcase(os.path.normpath(path))
        item = by_path.get(key)
        if item is None:
            by_path[key] = {
                "path": path,
                "version": _file_version(path),
                "progid": progid,
                "label": os.path.basename(os.path.dirname(path)),
                "source": source,
            }
        elif progid and not item["progid"]:
            item["progid"] = progid

    for source, collect in collectors:
        for path in collect():
            if path and os.path.exists(path):
                add(path, source)
    for progid, path in pairs:
        if path and os.path.exists(path):
            add(path, "app-paths", progid)
    return sorted(by_path.values(), key=lambda i: version_sort_key(i["path"]), reverse=True)


def detect_with(
    collectors: Iterable[Tuple[str, Collector]],
    explicit: str = "",
    *,
    installs: List[dict] | None = None,
    preferred_progid: str = "",
) -> PSInstall:
    """detect_photoshop 的可测版本：候选来源由外部注入（不需要真装 PS）。

    installs / preferred_progid 供版本选择用：员工钉住某个版本时，
    在已枚举的安装里按 ProgID 找它；找不到（卸载了/登记没了）回落自动识别，
    并把 installs 原样带回，设置页能提示"你选的版本已不在本机"。
    """
    installs = installs or []
    explicit = (explicit or "").strip().strip('"')

    def attach(result: PSInstall) -> PSInstall:
        result.installs = installs
        if result.path:
            key = os.path.normcase(os.path.normpath(result.path))
            for item in installs:
                if os.path.normcase(os.path.normpath(item["path"])) == key:
                    result.progid = item.get("progid", "")
                    break
        return result

    if explicit:
        if is_photoshop_exe(explicit) and os.path.exists(explicit):
            return attach(PSInstall(explicit, _file_version(explicit), "config"))
        # 手填的路径不存在：不拿它当结果，但也不装作没事——
        # 自动识别照常顶上，override_missing 让设置页能提醒一句
        for source, collect in collectors:
            best = pick_best(collect())
            if best:
                return attach(PSInstall(best, _file_version(best), source, override_missing=True))
        return attach(PSInstall("", "", "none", override_missing=True))

    if preferred_progid:
        for item in installs:
            if item.get("progid") == preferred_progid and os.path.exists(item["path"]):
                return attach(
                    PSInstall(item["path"], item.get("version", ""), item.get("source", "scan"))
                )

    for source, collect in collectors:
        best = pick_best(collect())
        if best:
            return attach(PSInstall(best, _file_version(best), source))
    return attach(PSInstall())


def detect_photoshop(explicit: str = "", preferred_progid: str = "") -> PSInstall:
    """识别本机 Photoshop。explicit 是手填路径（最优先），
    preferred_progid 是设置里钉住的版本；都没有就自动挑最高版本。"""
    return detect_with(
        DEFAULT_COLLECTORS, explicit,
        installs=list_installs(), preferred_progid=preferred_progid,
    )


def describe_source(source: str) -> str:
    """把来源翻成人话，设置页显示"怎么找到的"，员工能自己判断可不可信。"""
    return {
        "config": "手动指定",
        "app-paths": "系统注册表识别",
        "uninstall": "安装信息识别",
        "scan": "安装目录扫描",
        "none": "未识别",
    }.get(source, source)
