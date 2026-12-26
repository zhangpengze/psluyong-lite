"""core/ps_service 测试：服务封装主流程 + COM 错误人话翻译 + 零匹配/假成功治理

全部用假 connector / 假 PS 文档对象驱动，不依赖真 Photoshop：
  - 成功路径：连接、打开、替换、导出真实落盘、关文档
  - 错误路径：HRESULT 精确翻译、关键字规则（含顺序）、文件不存在、
    零匹配、导出假成功、COM 错误带目标路径
断言的是员工能看到的最终文案与返回状态——这些文案直接决定排障方向，
改坏任何一条（翻译表丢行、丢目标路径、零匹配放行）对应用例必须变红。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

# pywin32 只在 Windows 可用（requirements 用 sys_platform 标记安装）；本文件全部用例
# 依赖 com_error 结构与 COM 语义，非 Windows 平台整体跳过，避免 Linux CI 收集期
# ImportError（pytest 退出码 2）。
pywintypes = pytest.importorskip(
    "pywintypes", reason="pywin32 仅 Windows 可用：COM 相关用例在非 Windows 平台跳过"
)

import core.ps_service as ps_service_mod
from core.ps_service import PSService, get_ps_service


# ---------- 帮助对象 ----------

def _com_error(hresult: int, desc: str = "") -> pywintypes.com_error:
    """构造真实 com_error：(hresult, message, excepinfo, argerror)，
    excepinfo[1] 是描述文本，与生产里 PS 抛错的结构一致。"""
    return pywintypes.com_error(hresult, "system message", (None, desc, None, 0, None), None)


class FakeConnector:
    """替身 connector：脚本化 connect/open 的结果，记录调用序列"""

    def __init__(self) -> None:
        self.app = None
        self.connect_error: Exception | None = None
        self.open_error: Exception | None = None
        self.open_result = None
        self.connect_paths: list[str] = []
        self.closed: list = []
        self.dialog_modes: list[int] = []
        self.close_error: Exception | None = None

    def connect(self, ps_path: str, progid: str = "") -> None:
        self.connect_paths.append(ps_path)
        self.connect_progids = getattr(self, "connect_progids", [])
        self.connect_progids.append(progid)
        if self.connect_error is not None:
            raise self.connect_error
        self.app = object()

    def disconnect(self):
        self.app = None
        self.disconnected = True

    def open_document(self, path):
        if self.open_error is not None:
            raise self.open_error
        return self.open_result

    def close_document(self, doc) -> None:
        if self.close_error is not None:
            raise self.close_error
        self.closed.append(doc)

    def set_display_dialogs(self, mode: int) -> None:
        self.dialog_modes.append(mode)


class FakeTextItem:
    def __init__(self, contents: str, font: str = "SourceHanSansSC-Regular", kind: int = 1):
        self.Contents = contents
        self.Font = font
        self.Kind = kind


class FakeLayer:
    def __init__(self, name="图层", kind=2, text: str | None = None, bounds=(0, 0, 100, 100)):
        self.Name = name
        self.Kind = kind
        self.TypeName = "ArtLayer"
        self.Bounds = list(bounds)
        if text is not None:
            self.TextItem = FakeTextItem(text)


class FakeLayerSet:
    def __init__(self, layers, name="组"):
        self.Name = name
        self.TypeName = "LayerSet"
        self.Layers = layers


class FakeDoc:
    """假 PS 文档：SaveAs 行为可脚本化（写盘 / 不写 / 抛错）"""

    def __init__(self, layers=(), width=800, height=600, fonts=("SourceHanSansSC-Regular",), mode=2, bits=8):
        self.Layers = list(layers)
        self.Width = width
        self.Height = height
        # Photoshop COM 对象库中 2 = psRGB，3 = psCMYK
        self.Mode = mode
        self._bits = bits
        self.mode_changes: list[int] = []
        self.change_mode_error: Exception | None = None
        self.bits_error: Exception | None = None
        self.Application = SimpleNamespace(Fonts=[SimpleNamespace(PostScriptName=f) for f in fonts])
        self.save_behavior = "write"  # write / noop / empty / 或异常实例
        self.saved: list[tuple] = []
        self.close_modes: list[int] = []

    def ChangeMode(self, mode: int) -> None:
        if self.change_mode_error is not None:
            raise self.change_mode_error
        self.mode_changes.append(mode)
        self.Mode = mode

    @property
    def BitsPerChannel(self):
        return self._bits

    @BitsPerChannel.setter
    def BitsPerChannel(self, value):
        if self.bits_error is not None:
            raise self.bits_error
        self._bits = value

    def SaveAs(self, path, options, as_copy=True):
        self.saved.append((path, options, as_copy))
        if self.save_behavior == "write":
            Path(path).write_bytes(b"IMG")
        elif self.save_behavior == "noop":
            pass
        elif self.save_behavior == "empty":
            Path(path).write_bytes(b"")
        else:
            raise self.save_behavior

    def Close(self, mode: int) -> None:
        self.close_modes.append(mode)


def new_service():
    svc = PSService()  # 单例（autouse fixture 已重置）
    fake = FakeConnector()
    svc._connector = fake
    svc._current_document = None
    svc.last_replacement_warnings = []
    return svc, fake


@pytest.fixture(autouse=True)
def _reset_singleton():
    ps_service_mod.PSService._instance = None
    ps_service_mod._ps_service = None
    yield
    ps_service_mod.PSService._instance = None
    ps_service_mod._ps_service = None


# ========== 单例 ==========

def test_get_ps_service_is_singleton():
    a = get_ps_service()
    b = get_ps_service()
    assert a is b
    assert PSService() is a


# ========== connect ==========

def test_connect_success():
    svc, fake = new_service()
    assert svc.connect("C:/PS/Photoshop.exe") == (True, "")
    assert fake.connect_paths == ["C:/PS/Photoshop.exe"]
    assert svc.is_connected() is True


def test_connect_file_not_found_message():
    svc, fake = new_service()
    fake.connect_error = FileNotFoundError("C:/no/Photoshop.exe")
    ok, msg = svc.connect("C:/no/Photoshop.exe")
    assert ok is False
    assert msg.startswith("Photoshop 路径不存在:")


def test_connect_com_error_hresult_exact_translation():
    """HRESULT 精确命中：员工看到的必须是表里那句人话，不是原始 COM 代码"""
    svc, fake = new_service()
    fake.connect_error = _com_error(-2147221005)
    ok, msg = svc.connect("")
    assert ok is False
    assert msg == "Photoshop 未运行，请先启动 Photoshop 再点「生成录用」"


def test_connect_com_error_keyword_translation():
    """hresult 不在表里时走关键字规则：excepinfo 描述里的场景词要能命中"""
    svc, fake = new_service()
    fake.connect_error = _com_error(-2147352567, "The scratch disk is full")
    ok, msg = svc.connect("")
    assert ok is False
    assert "暂存盘" in msg


def test_connect_generic_error_wrapped():
    svc, fake = new_service()
    fake.connect_error = RuntimeError("boom")
    ok, msg = svc.connect("")
    assert ok is False
    assert msg == "无法连接到 Photoshop: boom"


# ========== COM 错误翻译规则 ==========

def test_hresult_table_other_entries_translated():
    svc, _ = new_service()
    assert svc._format_com_error(_com_error(-2147467259)) == (
        "Photoshop 操作失败或超时，请重试；若反复出现请重启 Photoshop"
    )
    assert svc._format_com_error(_com_error(-2147024784)) == "磁盘空间已满，请清理磁盘空间后重试"


def test_configuration_error_precedes_generic_access_denied_message():
    """CS6 的自动化实例会以 0x80070005 返回，同时窗口标题/描述是“配置错误”。

    这类失败不是文件权限问题，不能把员工引去关闭占用程序或提权。
    """
    svc, _ = new_service()
    message = svc._format_com_error(_com_error(-2147024891, "配置错误"))
    assert "Photoshop 配置错误" in message
    assert "管理员身份运行" not in message

    ordinary_access_denied = svc._format_com_error(_com_error(-2147024891))
    assert "Windows 拒绝访问 Photoshop" in ordinary_access_denied
    assert "配置错误" in ordinary_access_denied
    assert "占用程序" not in ordinary_access_denied


def test_keyword_rule_具体场景先于通用场景():
    """scratch disk 必须命中暂存盘专项，而不是落到通用磁盘规则；
    license 必须先于 not found / disk 这类通用词。规则顺序错 → 这两条红。"""
    svc, _ = new_service()
    scratch = svc._format_com_error(_com_error(-2147352567, "scratch disk full"))
    assert "暂存盘" in scratch and "磁盘空间不足" not in scratch

    license_msg = svc._format_com_error(
        _com_error(-2147352567, "trial license expired, please activate")
    )
    assert "激活" in license_msg

    font_msg = svc._format_com_error(
        _com_error(-2147352567, "The font 'X' could not be found")
    )
    assert "字体" in font_msg and "文件不存在" not in font_msg


def test_format_com_error_unknown_falls_back_with_code():
    svc, _ = new_service()
    msg = svc._format_com_error(_com_error(-2147352567, "something nobody saw before"))
    assert msg.startswith("COM 错误 (代码: -2147352567)")
    assert "something nobody saw before" in msg


# ========== open / close / disconnect ==========

def test_open_document_success_and_closes_previous():
    svc, fake = new_service()
    prev, new = object(), object()
    svc._current_document = prev
    fake.open_result = new
    ok, msg = svc.open_document(Path("t.psd"))
    assert ok is True and msg == ""
    assert fake.closed == [prev], "打开新文档前必须先关旧的，否则 PS 里叠文档"
    assert svc._current_document is new


def test_open_document_file_not_found():
    svc, fake = new_service()
    fake.open_error = FileNotFoundError("t.psd")
    ok, msg = svc.open_document(Path("t.psd"))
    assert ok is False and msg.startswith("文档不存在:")


def test_open_document_com_error_translated():
    svc, fake = new_service()
    fake.open_error = _com_error(-2147467259)
    ok, msg = svc.open_document(Path("t.psd"))
    assert ok is False
    assert msg == "打开文档失败: Photoshop 操作失败或超时，请重试；若反复出现请重启 Photoshop"


def test_open_document_generic_error_wrapped():
    svc, fake = new_service()
    fake.open_error = RuntimeError("boom")
    ok, msg = svc.open_document(Path("t.psd"))
    assert ok is False and msg == "打开文档失败: boom"


def test_close_document_closes_with_no_save_and_clears():
    svc, _ = new_service()
    doc = FakeDoc()
    svc._current_document = doc
    reason = svc.close_document(save_changes=False)
    assert doc.close_modes == [2], "默认必须用不保存方式关闭（2 = psDoNotSaveChanges）"
    assert svc._current_document is None
    assert reason == "", "关掉了就没什么要报告的"


def test_close_document_swallows_close_error():
    """不抛异常（清理链路必须安全），但必须**说出来** —— 返回值交给 runner 挂警告

    旧版只 logger.debug("（可忽略）")：文档留在 PS 里，一次一张，攒到十几张之后
    员工看到的是"暂存盘不足"，一个跟他做的事毫无关系的报错。
    """
    svc, _fake = new_service()
    svc._current_document = object()  # 没有 Close()，等价于 COM 已经不可用

    reason = svc.close_document()

    assert "关闭 Photoshop 文档失败" in reason, "失败原因必须带出来，否则上层只能瞎猜"
    assert svc._current_document is None, "引用照旧清空：留着会拿失效的 COM 对象再去关一次"


def test_close_document_without_doc_is_noop():
    svc, fake = new_service()
    svc.close_document()
    assert fake.closed == []


def test_disconnect_clears_state_even_if_close_fails():
    svc, fake = new_service()
    svc._current_document = object()
    fake.close_error = RuntimeError("gone")
    fake.app = object()
    svc.disconnect()
    assert fake.disconnected
    assert svc._current_document is None
    assert svc.is_connected() is False


def test_is_connected_reflects_connector_app():
    svc, fake = new_service()
    assert svc.is_connected() is False
    fake.app = object()
    assert svc.is_connected() is True


def test_set_display_dialogs_delegates_to_connector():
    svc, fake = new_service()
    svc.set_display_dialogs(2)
    svc.set_display_dialogs()  # 默认 3 = 不显示任何对话框
    assert fake.dialog_modes == [2, 3]


# ========== 文本替换：成功路径 ==========

def test_apply_replacements_contains_match_success():
    svc, _ = new_service()
    layer = FakeLayer(name="正文", text="作者：{{作者}}")
    doc = FakeDoc([layer])
    svc._current_document = doc

    ok, first, err = svc.apply_text_replacements(
        [{"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"}]
    )
    assert (ok, first, err) == (True, "李四", "")
    assert layer.TextItem.Contents == "作者：李四"
    assert layer.TextItem.Contents != "作者：{{作者}}", "占位符必须被真替换掉"


def test_apply_replacements_exact_mode():
    svc, _ = new_service()
    layer = FakeLayer(name="标题", text="原标题")
    svc._current_document = FakeDoc([layer])

    ok, first, err = svc.apply_text_replacements(
        [{"find": "原标题", "replace": "新标题", "regex": False, "match_mode": "精确"}]
    )
    assert ok is True and first == "新标题"
    assert layer.TextItem.Contents == "新标题"


def test_apply_replacements_exact_mode_requires_full_equality():
    svc, _ = new_service()
    layer = FakeLayer(name="标题", text="包含原标题的长句")
    svc._current_document = FakeDoc([layer])

    ok, _, err = svc.apply_text_replacements(
        [{"find": "原标题", "replace": "新标题", "regex": False, "match_mode": "精确"}]
    )
    assert ok is False, "精确模式部分命中不算成功，否则会导出没改过的图"


def test_apply_replacements_regex_mode():
    svc, _ = new_service()
    layer = FakeLayer(name="编号", text="编号：001")
    svc._current_document = FakeDoc([layer])

    ok, first, _ = svc.apply_text_replacements(
        [{"find": r"编号：\d+", "replace": "编号：888", "regex": True, "match_mode": "包含"}]
    )
    assert ok is True and first == "编号：888"
    assert layer.TextItem.Contents == "编号：888"


def test_apply_replacements_regex_treats_backref_as_literal():
    """替换文本里的 \\1 必须当字面量：模板公司常用 \\1 这种编号写法，
    被 re.sub 当反向引用会改出错图甚至直接报错。"""
    svc, _new = new_service()
    layer = FakeLayer(name="编号", text="稿号 A-1")
    svc._current_document = FakeDoc([layer])

    ok, _, _ = svc.apply_text_replacements(
        [{"find": r"(A)-\d", "replace": r"\1-009", "regex": True, "match_mode": "包含"}]
    )
    assert ok is True
    assert layer.TextItem.Contents == r"稿号 \1-009", "替换文本必须原样落盘，不解析反向引用"


def test_apply_replacements_recurses_into_layer_set():
    svc, _ = new_service()
    inner = FakeLayer(name="嵌套正文", text="题目：{{标题}}")
    group = FakeLayerSet([FakeLayer(name="非文本", kind=1), inner], name="内容组")
    svc._current_document = FakeDoc([group])

    ok, first, _ = svc.apply_text_replacements(
        [{"find": "{{标题}}", "replace": "草莓种植", "regex": False, "match_mode": "包含"}]
    )
    assert ok is True and first == "草莓种植"
    assert inner.TextItem.Contents == "题目：草莓种植"


def test_apply_replacements_no_document():
    svc, _ = new_service()
    svc._current_document = None
    ok, first, err = svc.apply_text_replacements([{"find": "a", "replace": "b"}])
    assert (ok, first) == (False, None)
    assert err == "没有打开的文档"


def test_apply_replacements_keeps_original_cr_linebreaks():
    """真实录用模板是多行整段文字（手动换行 \\r）。替换只准改占位词，
    整段写回时把 \\r 换成 \\n 会让 PS 重排全文分行——排版就变了。"""
    svc, _ = new_service()
    layer = FakeLayer(
        name="正文",
        text="姓名同志：\r您撰写的文章《草莓种植》\r经专家评审，决定录用。",
    )
    svc._current_document = FakeDoc([layer])

    ok, _, err = svc.apply_text_replacements(
        [
            {"find": "姓名", "replace": "李测试", "regex": False, "match_mode": "包含"},
            {"find": "草莓种植", "replace": "大棚温湿度调控技术研究", "regex": False, "match_mode": "包含"},
        ]
    )
    assert ok is True and err == ""
    assert layer.TextItem.Contents == (
        "李测试同志：\r您撰写的文章《大棚温湿度调控技术研究》\r经专家评审，决定录用。"
    )
    assert "\n" not in layer.TextItem.Contents


# ========== 零匹配与警告治理 ==========

def test_zero_match_returns_failure_not_fake_success():
    """一条都没替换成功时绝不能返回成功——否则导出的图和模板一模一样，
    员工以为做完了。"""
    svc, _ = new_service()
    svc._current_document = FakeDoc([FakeLayer(name="正文", text="没有占位符的正文")])

    ok, first, err = svc.apply_text_replacements(
        [{"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"}]
    )
    assert ok is False and first is None
    assert err == "未找到任何可替换的文本，请检查模板占位符与查找规则是否一致"


def test_zero_match_when_document_has_no_text_layers():
    svc, _ = new_service()
    svc._current_document = FakeDoc([FakeLayer(name="纯图层", kind=1)])  # Kind != 2
    ok, _, err = svc.apply_text_replacements([{"find": "a", "replace": "b"}])
    assert ok is False and "未找到任何可替换的文本" in err


def test_empty_find_rule_skipped_without_unmatched_warning():
    """空 find 是脏配置：跳过即可，不能误报「第 1 条未命中」吓员工"""
    svc, _ = new_service()
    svc._current_document = FakeDoc([FakeLayer(name="正文", text="普通正文")])

    ok, _, err = svc.apply_text_replacements([{"find": "", "replace": "X"}])
    assert ok is False and "未找到任何可替换的文本" in err
    assert svc.last_replacement_warnings == [], "空规则不产生未命中警告"


def test_missing_placeholder_fails_the_whole_generation():
    """只缺一个占位符（比如标题被删）以前是 success —— 导出一张没标题的录用图。

    这是本组里最隐蔽的一条：图能生成、记录也上报成功，员工看到"完成"就走了，
    错误要等作者拿到证书才发现。失败一条最多重试一次，代价小得多。
    """
    svc, _ = new_service()
    layer = FakeLayer(name="正文", text="作者：{{作者}}")
    svc._current_document = FakeDoc([layer])

    ok, first, err = svc.apply_text_replacements(
        [
            {"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"},
            {"find": "{{标题}}", "replace": "草莓种植", "regex": False, "match_mode": "包含"},
        ]
    )

    assert ok is False, "缺一个必填占位符必须判失败"
    assert first is None
    assert "{{标题}}" in err, "错误文案要点名是哪个占位符没找到"
    assert "{{作者}}" not in err, "命中的那个不该被列进来"
    assert "逐字核对" in err, "要告诉员工去哪改，不能只说失败"


def test_multiple_missing_placeholders_are_all_listed():
    svc, _ = new_service()
    svc._current_document = FakeDoc([FakeLayer(name="正文", text="作者：{{作者}}")])

    ok, _, err = svc.apply_text_replacements(
        [
            {"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"},
            {"find": "{{标题}}", "replace": "T", "regex": False, "match_mode": "包含"},
            {"find": "{{刊期}}", "replace": "P", "regex": False, "match_mode": "包含"},
        ]
    )
    assert ok is False and "{{标题}}" in err and "{{刊期}}" in err


def test_explicitly_optional_rule_miss_is_only_a_warning():
    """确实有"某些模板不带这一处"的场景：显式 required=False 时降级为告警。"""
    svc, _ = new_service()
    svc._current_document = FakeDoc([FakeLayer(name="正文", text="作者：{{作者}}")])

    ok, first, _ = svc.apply_text_replacements(
        [
            {"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"},
            {
                "find": "{{可选刊期}}",
                "replace": "P",
                "regex": False,
                "match_mode": "包含",
                "required": False,
            },
        ]
    )
    assert ok is True and first == "李四"
    assert any("未命中" in w for w in svc.last_replacement_warnings)


def test_invalid_regex_rule_is_not_reported_as_missing_placeholder():
    """正则写错是规则语法问题，不能说成"模板里找不到这个占位符"——那会把人引到模板上。"""
    svc, _ = new_service()
    svc._current_document = FakeDoc([FakeLayer(name="正文", text="作者：{{作者}}")])

    ok, _, err = svc.apply_text_replacements(
        [
            {"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"},
            {"find": "[unclosed", "replace": "x", "regex": True, "match_mode": "包含"},
        ]
    )
    assert ok is True, "坏正则只跳过该规则，不拖垮整篇"
    assert any("正则规则无效" in w for w in svc.last_replacement_warnings)


def test_invalid_regex_warning_keeps_processing():
    """坏正则只警告该图层，不能让整批生成崩掉，也不能静默吞掉"""
    svc, _ = new_service()
    bad = FakeLayer(name="坏规则图层", text="稿号 12")
    good = FakeLayer(name="正文", text="作者：{{作者}}")
    svc._current_document = FakeDoc([bad, good])

    ok, first, err = svc.apply_text_replacements(
        [
            {"find": "[unclosed", "replace": "x", "regex": True, "match_mode": "包含"},
            {"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"},
        ]
    )
    assert ok is True and first == "李四"
    warn = [w for w in svc.last_replacement_warnings if "正则规则无效" in w]
    assert warn and "坏规则图层" in warn[0]


def test_invalid_regex_on_layer_with_unknown_name():
    """图层名属性本身读不出时警告也不能炸——落到「未知图层」"""
    svc, _ = new_service()

    class NamelessLayer:
        Kind = 2
        TypeName = "ArtLayer"
        Bounds = [0, 0, 100, 100]

        def __init__(self, text: str):
            self.TextItem = FakeTextItem(text)

        @property
        def Name(self):
            raise ValueError("name gone")

    layer = NamelessLayer(text="稿号 12")
    svc._current_document = FakeDoc([layer])
    ok, _, _ = svc.apply_text_replacements(
        [{"find": "[unclosed", "replace": "x", "regex": True, "match_mode": "包含"}]
    )
    assert ok is False  # 零匹配
    assert any("未知图层" in w and "正则规则无效" in w for w in svc.last_replacement_warnings)


# ========== 替换后的告警（字体/画布） ==========

def test_font_list_unavailable_with_paragraph_does_not_warn():
    svc, _ = new_service()

    class NoFontsDoc:
        def __init__(self, layers):
            self.Layers = list(layers)
            self.Width = 800
            self.Height = 600

        @property
        def Application(self):
            raise AttributeError("fonts unavailable")

    layer = FakeLayer(name="正文", text="作者：{{作者}}")
    layer.TextItem.Kind = 2
    doc = NoFontsDoc([layer])
    svc._current_document = doc

    ok, _, _ = svc.apply_text_replacements(
        [{"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"}]
    )
    assert ok is True
    assert svc.last_replacement_warnings == []


def test_font_missing_and_overflow_warnings():
    svc, _ = new_service()
    missing_font = FakeLayer(name="标题", text="作者：{{作者}}")
    missing_font.TextItem.Font = "NotInstalledFont"
    overflow = FakeLayer(name="长文", text="题目：{{题目}}", bounds=(0, 0, 9999, 9999))
    para = FakeLayer(name="段落", text="作者：{{作者}}")
    para.TextItem.Kind = 2  # 段落文本
    svc._current_document = FakeDoc([missing_font, overflow, para])

    ok, _, _ = svc.apply_text_replacements(
        [
            {"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"},
            {"find": "{{题目}}", "replace": "草莓种植", "regex": False, "match_mode": "包含"},
        ]
    )
    assert ok is True
    warns = svc.last_replacement_warnings
    assert any("图层「标题」字体不可用" in w for w in warns)
    assert any("图层「长文」文本超出画布" in w for w in warns)
    assert len(warns) == 2


def test_unreadable_font_and_bounds_do_not_warn_or_block():
    svc, _ = new_service()

    class BadFontItem:
        def __init__(self, contents: str):
            self.Contents = contents
            self.Kind = 1

        @property
        def Font(self):
            raise ValueError("font table gone")

    class BadBoundsLayer:
        Name = "怪图层"
        Kind = 2
        TypeName = "ArtLayer"

        def __init__(self):
            self.TextItem = BadFontItem("作者：{{作者}}")

        @property
        def Bounds(self):
            raise ValueError("bounds gone")

    svc._current_document = FakeDoc([BadBoundsLayer()])

    ok, _, _ = svc.apply_text_replacements(
        [{"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"}]
    )
    assert ok is True
    assert svc.last_replacement_warnings == []


def test_layer_without_text_item_is_skipped_not_crash():
    svc, _ = new_service()
    broken = FakeLayer(name="伪文本", kind=2)  # Kind==2 但没有 TextItem 属性
    good = FakeLayer(name="正文", text="作者：{{作者}}")
    svc._current_document = FakeDoc([broken, good])

    ok, first, _ = svc.apply_text_replacements(
        [{"find": "{{作者}}", "replace": "李四", "regex": False, "match_mode": "包含"}]
    )
    assert ok is True and first == "李四", "坏图层跳过后好图层必须继续处理"


def test_apply_runtime_error_returned_as_failure():
    svc, _ = new_service()

    class BrokenDoc:
        @property
        def Layers(self):
            raise RuntimeError("PS 对象挂了")

    svc._current_document = BrokenDoc()
    ok, first, err = svc.apply_text_replacements([{"find": "a", "replace": "b"}])
    assert (ok, first) == (False, None)
    assert err == "文本替换失败: PS 对象挂了"


def test_apply_com_error_translated_in_failure_message():
    svc, _ = new_service()

    class BrokenDoc:
        @property
        def Layers(self):
            raise _com_error(-2147467259)

    svc._current_document = BrokenDoc()
    ok, _, err = svc.apply_text_replacements([{"find": "a", "replace": "b"}])
    assert ok is False
    assert "文本替换失败: Photoshop 操作失败或超时，请重试；若反复出现请重启 Photoshop" == err


def test_apply_attribute_error_returned_as_failure():
    svc, _ = new_service()

    class BrokenDoc:
        @property
        def Layers(self):
            raise AttributeError("no layers")

    svc._current_document = BrokenDoc()
    ok, _, err = svc.apply_text_replacements([{"find": "a", "replace": "b"}])
    assert ok is False and err == "文本替换失败: no layers"


def test_apply_unknown_exception_returned_as_failure():
    """既不是 COM 错误也不是 AttributeError/RuntimeError 的意外异常：
    必须兜底成失败返回，不能裸抛到 runner 之上"""
    svc, _ = new_service()

    class BrokenDoc:
        @property
        def Layers(self):
            raise ValueError("奇怪的错误")

    svc._current_document = BrokenDoc()
    ok, first, err = svc.apply_text_replacements([{"find": "a", "replace": "b"}])
    assert (ok, first) == (False, None)
    assert err == "文本替换失败: 奇怪的错误"


# ========== 导出：真实落盘校验 ==========

class FakeJsxApp:
    """假 PS Application：DoJavaScript 行为可脚本化（写盘 / 不写 / 抛错）。

    导出走 JSX（Save for Web），不再 Dispatch SaveOptions 辅助 COM 类——
    那些类在安全软件环境会 0x80080005 起不来。这里按脚本里的目标路径写盘。
    """

    def __init__(self, doc=None):
        self.ActiveDocument = doc if doc is not None else FakeDoc()
        self.scripts: list[str] = []
        self.behavior = "write"  # write / noop / empty / 异常实例 / 返回值
        self.result = "psluyong-export-ok"

    def DoJavaScript(self, code: str):
        self.scripts.append(code)
        import re as _re

        match = _re.search(r'new File\("([^"]+)"\)', code)
        target = Path(match.group(1)) if match else None
        if self.behavior == "write" and target is not None:
            target.write_bytes(b"IMG")
        elif self.behavior == "empty" and target is not None:
            target.write_bytes(b"")
        elif isinstance(self.behavior, Exception):
            raise self.behavior
        return self.result


def _svc_with_app(doc=None):
    svc, fake = new_service()
    app = FakeJsxApp(doc)
    fake.app = app
    svc._current_document = doc if doc is not None else FakeDoc()
    return svc, app


def test_export_jpg_success_writes_real_file(tmp_path):
    svc, app = _svc_with_app()
    out = tmp_path / "out.jpg"

    ok, msg = svc.export_document(out, "JPG", quality=8)
    assert (ok, msg) == (True, "")
    assert len(app.scripts) == 1
    assert "SaveDocumentType.JPEG" in app.scripts[0]
    assert "opts.quality = 66;" in app.scripts[0], "8/12 档画质必须换算成 Save for Web 百分比"
    assert str(out).replace("\\", "/") in app.scripts[0]
    assert out.read_bytes() == b"IMG", "导出后文件必须真实落盘"


@pytest.mark.parametrize(
    "fmt, doc_type",
    [
        ("JPEG", "SaveDocumentType.JPEG"),
        ("PNG", "SaveDocumentType.PNG-24"),
        ("GIF", "SaveDocumentType.COMPUSERVEGIF"),
    ],
)
def test_export_format_jsx_mapping(tmp_path, fmt, doc_type):
    svc, app = _svc_with_app()

    ok, msg = svc.export_document(tmp_path / f"o.{fmt.lower()}", fmt)
    assert (ok, msg) == (True, "")
    assert doc_type in app.scripts[0]


def test_export_no_document():
    svc, _ = new_service()
    svc._current_document = None
    ok, msg = svc.export_document(Path("x.jpg"))
    assert ok is False and msg == "没有打开的文档"


def test_export_unsupported_format():
    svc, _app = _svc_with_app()
    ok, msg = svc.export_document(Path("x.psd"), "PSD")
    assert ok is False and msg == "不支持的输出格式: PSD"


def test_export_fake_success_detected_when_file_not_written(tmp_path):
    """假成功防线：JSX 返回成功但文件没落盘 → 必须判失败"""
    svc, app = _svc_with_app()
    app.behavior = "noop"

    out = tmp_path / "ghost.jpg"
    ok, msg = svc.export_document(out, "JPG")
    assert ok is False
    assert "导出文件未生成" in msg and str(out) in msg


def test_export_empty_file_treated_as_failure(tmp_path):
    svc, app = _svc_with_app()
    app.behavior = "empty"

    ok, msg = svc.export_document(tmp_path / "zero.jpg", "JPG")
    assert ok is False and "导出文件未生成" in msg


def test_export_file_not_found_path_message(tmp_path):
    svc, app = _svc_with_app()
    app.behavior = FileNotFoundError("输出目录没了")

    ok, msg = svc.export_document(tmp_path / "o.jpg", "JPG")
    assert ok is False and msg == "输出路径不存在: 输出目录没了"


def test_export_com_error_message_includes_target_path(tmp_path):
    """通用翻译（如「文件不存在」）不说是哪个文件，员工永远想不到是
    输出目录填错了——所以导出失败文案必须带目标路径。"""
    svc, app = _svc_with_app()
    app.behavior = _com_error(-2147024894)

    out = tmp_path / "李四_标题.jpg"
    ok, msg = svc.export_document(out, "JPG")
    assert ok is False
    assert "文件不存在，请检查文件路径是否正确" in msg
    assert f"（目标: {out}）" in msg


def test_export_generic_error_includes_target_path(tmp_path):
    svc, app = _svc_with_app()
    app.behavior = RuntimeError("disk on fire")

    out = tmp_path / "o.jpg"
    ok, msg = svc.export_document(out, "JPG")
    assert ok is False and msg == f"导出失败: disk on fire（目标: {out}）"


# ========== 文本图层体检 ==========

def test_get_all_text_layers_walks_nested_groups():
    svc, _ = new_service()
    inner = FakeLayer(name="内层", text="内容 A")
    empty = FakeLayer(name="空文本", text="")
    broken = FakeLayer(name="坏图层", kind=2)  # 无 TextItem
    group = FakeLayerSet([inner, empty, broken])
    svc._current_document = FakeDoc([FakeLayer(name="顶层", text="内容 B"), group])

    assert svc.get_all_text_layers() == ["内容 B", "内容 A"]


def test_get_all_text_layers_without_document():
    svc, _ = new_service()
    svc._current_document = None
    assert svc.get_all_text_layers() == []


# ========== 导出前体检：尺寸基准 + 色彩模式/位深 ==========

def test_document_info_reads_size_mode_bits():
    svc, _ = new_service()
    svc._current_document = FakeDoc(width=1024, height=768, mode=4, bits=16)

    info = svc.document_info()

    assert info == {"width": 1024, "height": 768, "mode": 4, "bits": 16}


def test_document_info_without_document_is_empty():
    svc, _ = new_service()
    svc._current_document = None

    assert svc.document_info() == {}


def test_document_info_survives_broken_property():
    """某个属性读不到（老版本 PS / 被锁的文档）不能把整个体检打断"""

    class BrokenDoc(FakeDoc):
        @property
        def Mode(self):  # noqa: N802 - 模拟 COM 属性抛错
            raise RuntimeError("COM 抽风")

        @Mode.setter
        def Mode(self, value):  # noqa: N802
            pass

    svc, _ = new_service()
    svc._current_document = BrokenDoc(width=640, height=480)

    info = svc.document_info()

    assert info["width"] == 640 and "mode" not in info


def test_prepare_for_export_without_document_fails():
    svc, _ = new_service()
    svc._current_document = None

    assert svc.prepare_for_export() == (False, [])


def test_prepare_for_export_leaves_rgb8_untouched():
    svc, _ = new_service()
    doc = FakeDoc(mode=2, bits=8)
    svc._current_document = doc

    ok, warnings = svc.prepare_for_export()

    assert (ok, warnings) == (True, [])
    assert doc.mode_changes == [], "已是 RGB 不该动文档"
    assert doc.BitsPerChannel == 8


def test_prepare_for_export_warns_cmyk_without_touching_document():
    """模板不动：CMYK 只提示，不再 ChangeMode——转换会改图层/文本渲染，
    员工看到的就是"打开模板排版变了"。成品由 Save for Web 按显示效果渲染。"""
    svc, _ = new_service()
    doc = FakeDoc(mode=3, bits=8)
    svc._current_document = doc

    ok, warnings = svc.prepare_for_export()

    assert ok is True
    assert doc.mode_changes == [], "绝不能再转换文档色彩模式"
    assert any("RGB" in w and "差异" in w for w in warnings)


def test_prepare_for_export_warns_16bit_without_downsampling():
    svc, _ = new_service()
    doc = FakeDoc(mode=2, bits=16)
    svc._current_document = doc

    ok, warnings = svc.prepare_for_export()

    assert ok is True
    assert doc.BitsPerChannel == 16, "文档位深必须保持原样"
    assert any("16 bit" in w for w in warnings)


def test_prepare_for_export_unreadable_mode_does_not_block():
    """属性读不到就少一条提示，绝不能把整单挡住"""
    svc, _ = new_service()
    doc = FakeDoc(mode=4, bits=16)
    doc.change_mode_error = RuntimeError("文档被锁")
    svc._current_document = doc

    ok, warnings = svc.prepare_for_export()

    assert ok is True
    assert len(warnings) == 2
    assert doc.mode_changes == []
