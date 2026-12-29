#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""单个 HTTP 请求的编辑 + 响应展示页。

每个标签页对应 http_request 表里的一行。编辑区在上、响应区在下，
用 QSplitter 分开，可拖动比例。
"""

import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QFont, QFontDatabase, QTextCharFormat, QSyntaxHighlighter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QSplitter,
    QTabWidget, QTextBrowser, QToolButton, QVBoxLayout, QWidget,
)

from models import repo
from utils.http_client import apply_environment_url, send_request
from utils.icon_util import get_icon
from utils.method_color import apply_method_item_colors, method_color_style
from views.form_table import FormTable
from views.fold_edit import FoldableTextEdit, compute_fold_ranges
from views.key_value_table import KeyValueTable
# FastCombo 定义在 table_style 里，参数表的「类型」列下拉共用同一个
from views.table_style import FastCombo
from views.request_info import CurlView, RequestInfoView
from views.response_body import ResponseBodyView
from views.response_headers import ResponseHeadersView

METHODS = ["GET", "POST", "PUT", "DELETE"]

# 和 utils.http_client.BODY_METHODS 保持一致：这些方法才允许带 Body
BODY_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# Body 子页：顺序就是界面上 tab 的顺序
BODY_TABS = [
    ("none", "none"),
    ("form-data", "form-data"),
    ("urlencode", "x-www-form-urlencoded"),
    ("json", "JSON"),
]

# 标签关闭但请求还在飞时，线程/工人从控件树上摘下来寄放在这里，
# 等它自己结束再回收；直接 deleteLater 会 abort「QThread destroyed while running」
_DETACHED_SENDERS = []

AUTH_TYPES = [("none", "无认证"), ("basic", "Basic"), ("bearer", "Bearer")]


class JsonHighlighter(QSyntaxHighlighter):
    """轻量 JSON 着色，够用即可，不追求完整语法树。"""

    def __init__(self, document):
        super().__init__(document)
        self._rules = [
            (r'"[^"\\]*(\\.[^"\\]*)*"\s*:', QTextCharFormat()),   # key
            (r'"[^"\\]*(\\.[^"\\]*)*"', QTextCharFormat()),       # string
            (r'\b-?\d+(\.\d+)?([eE][-+]?\d+)?\b', QTextCharFormat()),
            (r'\b(true|false|null)\b', QTextCharFormat()),
        ]
        key_fmt = self._rules[0][1]
        key_fmt.setForeground(Qt.darkBlue)
        key_fmt.setFontWeight(QFont.Bold)
        self._rules[0] = (self._rules[0][0], key_fmt)

        str_fmt = self._rules[1][1]
        str_fmt.setForeground(Qt.darkGreen)
        self._rules[1] = (self._rules[1][0], str_fmt)

        num_fmt = self._rules[2][1]
        num_fmt.setForeground(Qt.darkMagenta)
        self._rules[2] = (self._rules[2][0], num_fmt)

        bool_fmt = self._rules[3][1]
        bool_fmt.setForeground(Qt.darkCyan)
        bool_fmt.setFontWeight(QFont.Bold)
        self._rules[3] = (self._rules[3][0], bool_fmt)

    def highlightBlock(self, text):
        import re
        for pattern, fmt in self._rules:
            for m in re.finditer(pattern, text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)


class UrlLineEdit(QLineEdit):
    """地址栏：粘贴带 query 的地址时通知外部把参数合并进 Params 表。

    ⚠️ 关键坑：真实 Ctrl+V / Shift+Insert 走的是 QLineEdit 内部的粘贴
    逻辑，**不会**调用重写的 ``paste()`` 虚方法（诊断实测：QTest.keyClick
    触发 Ctrl+V 时 paste() 一次都没进）。必须在 ``keyPressEvent`` 里拦截
    这两个快捷键；``paste()`` 重写只用于覆盖右键菜单 / 程序化调用。
    两条路径都延迟到下一个事件循环再发信号，让文本先落盘。

    ``setText()``（加载已有请求、历史回填）不触发，老数据不会被改写。
    """

    urlPasted = Signal()

    def keyPressEvent(self, e):
        key = e.key()
        mods = e.modifiers()
        is_paste = (
            (key == Qt.Key.Key_V
             and mods & Qt.KeyboardModifier.ControlModifier)
            or (key == Qt.Key.Key_Insert
                and mods & Qt.KeyboardModifier.ShiftModifier)
        )
        super().keyPressEvent(e)
        if is_paste:
            QTimer.singleShot(0, self._emit_pasted)

    def paste(self):
        # 右键菜单 / 程序化调用 paste() 走这里
        super().paste()
        QTimer.singleShot(0, self._emit_pasted)

    def _emit_pasted(self):
        self.urlPasted.emit()


class SendWorker(QObject):
    """后台发送，避免请求卡死界面。"""

    done = Signal(object)

    def __init__(self, kwargs, cancel_flag):
        super().__init__()
        self.kwargs = kwargs
        self.cancel_flag = cancel_flag

    def run(self):
        try:
            result = send_request(cancel_flag=self.cancel_flag, **self.kwargs)
        except Exception as e:
            from utils.http_client import HTTPResult
            result = HTTPResult()
            result.error = "%s: %s" % (type(e).__name__, e)
        self.done.emit(result)


class RequestTab(QWidget):
    """一个请求标签页。request_id=0 表示未保存的新请求。"""

    status_message = Signal(str)
    request_saved = Signal(int)
    dirty_changed = Signal()
    # 点「保存」按钮：交给主窗口统一处理（和 Ctrl+S 同一条路径，
    # 这样左侧列表的名字才会跟着刷新）。on_save 里已保存完，
    # 主窗口只需负责同步 UI。
    save_clicked = Signal()
    # 点「另存为」：已经用当前内容把请求**另存**到了用户所选的目录
    # （参数是新 id），主窗口负责刷新左侧列表并把新请求打开成一个标签页。
    # ⚠️ 不要复用 request_saved —— 那个信号会让主窗口把**当前**标签页
    # 的登记键迁到新 id 上（等于把原标签页改绑成副本）。
    save_as_clicked = Signal(int)

    def __init__(self, request_id=0, parent=None):
        super().__init__(parent)
        self.request_id = request_id
        self.dirty = False
        # 未保存请求首次落库前，由主窗口注入「问用户存到哪个目录」的
        # 回调：无参，返回目录 id；用户取消返回 None。
        # 为 None 时（例如单独构造本控件的测试）一律存到根目录。
        self.ask_folder = None
        # 「另存为」用的目录选择回调（同样无参、取消返回 None）。
        # 另存为的弹窗文案和首次保存不同，所以单独留一个注入点；
        # 没注入时回落用 ask_folder。
        self.ask_save_as_folder = None
        self._thread = None
        self._worker = None
        self._cancel_flag = {"cancel": False}
        self._loading = False
        # Params -> URL 是同步更新；URL -> Params 只在粘贴/结束编辑时合并，
        # 避免用户每敲一个字符就把半截 URL 重排进表格。
        self._syncing_url = False
        # 本次发送的环境拼接说明，展示在状态栏里，避免「看不出环境是否生效」
        self._env_note = ""
        self._env_error = ""
        # 本次发送拼好后的地址，失败时一并展示，避免「拼接后 DNS 失败」
        # 被误认为「没拼接」
        self._effective_url = ""

        self._build_ui()
        self._connect()
        if request_id:
            self.load_from_db(request_id)
        else:
            self.name_edit.setText("新建请求")

    # ------------------------------------------------------------ UI

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------- 顶部工具条
        top = QWidget()
        top_lay = QHBoxLayout(top)
        top_lay.setContentsMargins(8, 8, 8, 8)
        top_lay.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("请求名称")
        self.name_edit.setMinimumWidth(120)
        top_lay.addWidget(self.name_edit, 2)

        self.save_btn = QPushButton(get_icon("save", 14), "保存")
        self.save_btn.setToolTip("保存到数据库 (Ctrl+S)")
        top_lay.addWidget(self.save_btn)

        # 「另存为」：用当前界面上的数据**新建**一个请求（原请求不动），
        # 名字自动加「(副本)」并去重，落在原请求所在目录
        self.save_as_btn = QPushButton("另存为")
        self.save_as_btn.setToolTip(
            "另存为：选择一个目录，把当前内容存成一条新请求（原请求不变）")
        top_lay.addWidget(self.save_as_btn)

        root.addWidget(top)

        # ---------- URL 行
        url_bar = QWidget()
        url_lay = QHBoxLayout(url_bar)
        url_lay.setContentsMargins(8, 0, 8, 8)
        url_lay.setSpacing(8)

        self.method_combo = FastCombo()
        self.method_combo.addItems(METHODS)
        self.method_combo.setFixedWidth(104)
        # 框体和下拉列表用同一个字体（等宽 + 加粗），字面一致。
        # ⚠️ **字体要留一份变量**：下面 apply_method_item_colors 会拿它
        # 去设列表项，取 combo.font() 会被框体自己的 setStyleSheet 重置掉
        method_font = _mono(11, bold=True)
        self.method_combo.setFont(method_font)
        # 方法名只用字体颜色区分（GET 绿 / POST 橙 / PUT 蓝 / DELETE 红），
        # 不铺垫底色；下拉列表里每一项也是各自的颜色。
        self._apply_method_color()
        apply_method_item_colors(self.method_combo, method_font)
        url_lay.addWidget(self.method_combo)

        # URL 输入框加高 + 字体加大（等宽字体和地址更搭）：这是全界面
        # 输入最多的地方，看得清楚比省空间重要。方法下拉和发送按钮
        # 跟它同高，整行才不会参差不齐。
        URL_ROW_HEIGHT = 34
        self.method_combo.setFixedHeight(URL_ROW_HEIGHT)

        self.url_edit = UrlLineEdit()
        self.url_edit.setPlaceholderText("输入请求地址，如 https://api.example.com/user/1")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.setFont(_mono(11))
        self.url_edit.setMinimumHeight(URL_ROW_HEIGHT)
        url_lay.addWidget(self.url_edit, 1)

        # 发送按钮放在 URL 右边：发送中变成「停止」，点了立刻中断。
        # ⚠️ 蓝底白字是全界面唯一的实底按钮，故意让它最醒目。
        # 颜色避开了 theme._PALETTE 里的键（#1A73E8 不在表里、白字用
        # rgb() 写法躲开 #RRGGBB 正则），切深色主题时不会被替换成
        # 看不清的组合。
        self.send_btn = QPushButton(get_icon("send", 14), "发送")
        self.send_btn.setToolTip("发送请求 (Ctrl+Enter)")
        self.send_btn.setFixedWidth(84)
        self.send_btn.setFixedHeight(URL_ROW_HEIGHT)
        self.send_btn.setStyleSheet(
            "QPushButton{background:#1A73E8;color:rgb(255,255,255);"
            "border:none;border-radius:4px;padding:0 12px;font-weight:600;}"
            "QPushButton:hover{background:#1668D8;}"
            "QPushButton:pressed{background:#135BBE;}")
        self.send_btn.setDefault(True)
        url_lay.addWidget(self.send_btn)

        root.addWidget(url_bar)

        # ---------- 上下分栏
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.setChildrenCollapsible(False)

        self.req_tabs = QTabWidget()
        self.req_tabs.setDocumentMode(True)
        self._build_req_pages()
        self.splitter.addWidget(self.req_tabs)

        self.resp_tabs = QTabWidget()
        self.resp_tabs.setDocumentMode(True)
        self._build_resp_pages()
        self.splitter.addWidget(self.resp_tabs)

        self.splitter.setStretchFactor(0, 5)
        self.splitter.setStretchFactor(1, 4)
        root.addWidget(self.splitter, 1)

    def _build_req_pages(self):
        # Params：带「启用」+「必填 / 说明 / 示例」；不勾选的行不发送
        self.params_table = KeyValueTable(placeholder_key="参数名",
                                          placeholder_value="参数值",
                                          with_meta=True,
                                          with_enable=True,
                                          with_actions=True,
                                          auto_extend=True,
                                          placeholder_desc="参数含义说明",
                                          placeholder_example="示例值")
        self.params_table.set_data([{"key": "", "value": "", "enabled": True}])
        self.req_tabs.addTab(self.params_table, get_icon("params", 13), "Params")

        # Headers：带启用开关（和 Params 一样），不勾选的行不发送；
        # 末尾的「说明」列是给自己看的备注，只存展示、不参与发送。
        # 默认**不预填** Accept / User-Agent —— 新建的请求从空表开始，
        # 需要什么头自己加（urllib 发送时会自动补这些基础头）
        self.headers_table = KeyValueTable(
            placeholder_key="Header", placeholder_value="Value",
            with_enable=True, with_desc=True, with_actions=True,
            auto_extend=True,
            placeholder_desc="这条 Header 是做什么的（备注，不发送）")
        self.headers_table.set_data([{"key": "", "value": "", "enabled": True}])
        self.req_tabs.addTab(self.headers_table, get_icon("headers", 13), "Headers")

        # Cookie：一行一个 cookie，key=value，发送时拼成 Cookie 头；
        # 同样带启用开关和说明列
        self.cookie_table = KeyValueTable(
            placeholder_key="Cookie 名", placeholder_value="Cookie 值",
            with_enable=True, with_desc=True, with_actions=True,
            auto_extend=True,
            placeholder_desc="这条 Cookie 是做什么的（备注，不发送）")
        self.cookie_table.set_data([{"key": "", "value": "", "enabled": True}])
        self.req_tabs.addTab(self.cookie_table, get_icon("cookies", 13), "Cookie")

        # Body：顶部一个 tab 页，里面再按支持的类型分子 tab，
        # 所有支持的请求体类型直接平铺出来，不用先选类型再编辑。
        body_page = QWidget()
        bl = QVBoxLayout(body_page)
        bl.setContentsMargins(6, 6, 6, 6)
        bl.setSpacing(0)

        self.body_tabs = QTabWidget()
        self.body_tabs.setDocumentMode(True)

        # none —— 什么都不发
        none_page = QWidget()
        nl = QVBoxLayout(none_page)
        nl.addStretch(1)
        none_hint = QLabel("不发送请求体")
        none_hint.setAlignment(Qt.AlignCenter)
        none_hint.setStyleSheet("color:#98A2B3;")
        nl.addWidget(none_hint)
        nl.addStretch(1)
        self.body_tabs.addTab(none_page, "none")

        # form-data —— key / value / 类型（含文件）
        self.formdata_table = FormTable(allow_file=True)
        self.formdata_table.set_data([{"key": "", "value": "",
                                       "type": "string", "file": ""}])
        self.body_tabs.addTab(self.formdata_table, "form-data")

        # x-www-form-urlencoded —— key / value / 类型（无文件）
        self.urlencode_table = FormTable(allow_file=False)
        self.urlencode_table.set_data([{"key": "", "value": "",
                                        "type": "string", "file": ""}])
        self.body_tabs.addTab(self.urlencode_table, "x-www-form-urlencoded")

        # JSON —— 行号 + 折叠（和响应 Body 同一套 FoldableTextEdit）+
        # 语法高亮 + 格式错误实时提示（编辑框下面一行红字）
        json_page = QWidget()
        jl = QVBoxLayout(json_page)
        jl.setContentsMargins(0, 0, 0, 0)
        jl.setSpacing(0)
        self.body_edit = FoldableTextEdit()
        self.body_edit.setPlaceholderText('{\n  "key": "value"\n}')
        self.body_edit.setFont(_mono(10))
        self._body_highlighter = JsonHighlighter(self.body_edit.document())
        jl.addWidget(self.body_edit, 1)
        # 错误提示：默认藏起来，写错 JSON 才出现（见 _check_json_syntax）。
        # 颜色用 theme._PALETTE 里的语义键（#D64545/#FBDDDD），深色主题
        # 切换时会自动换成深底亮字那套。
        self.json_error_label = QLabel("")
        self.json_error_label.setWordWrap(True)
        self.json_error_label.setStyleSheet(
            "QLabel{color:#D64545;background:#FBDDDD;"
            "padding:4px 10px;font-size:12px;}")
        self.json_error_label.hide()
        jl.addWidget(self.json_error_label)
        self.body_tabs.addTab(json_page, "JSON")

        bl.addWidget(self.body_tabs, 1)
        self.req_tabs.addTab(body_page, get_icon("body", 13), "Body")
        self._body_tab_index = self.req_tabs.count() - 1

        # Auth
        auth_page = QWidget()
        al = QVBoxLayout(auth_page)
        al.setContentsMargins(10, 10, 10, 10)
        al.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.auth_type_combo = QComboBox()
        for val, text in AUTH_TYPES:
            self.auth_type_combo.addItem(text, val)
        form.addRow("认证方式", self.auth_type_combo)

        self.auth_user = QLineEdit()
        self.auth_user.setPlaceholderText("用户名")
        self.auth_pass = QLineEdit()
        self.auth_pass.setPlaceholderText("密码")
        self.auth_pass.setEchoMode(QLineEdit.Password)
        self.auth_token = QLineEdit()
        self.auth_token.setPlaceholderText("Token")
        form.addRow("用户名", self.auth_user)
        form.addRow("密码", self.auth_pass)
        form.addRow("Token", self.auth_token)
        al.addLayout(form)
        al.addStretch(1)

        auth_page.setEnabled(True)
        self.auth_type_combo.currentIndexChanged.connect(self._sync_auth_fields)
        self.req_tabs.addTab(auth_page, get_icon("auth", 13), "Auth")

        # 设置
        setup_page = QWidget()
        sl = QVBoxLayout(setup_page)
        sl.setContentsMargins(10, 10, 10, 10)
        sl.setSpacing(8)
        sform = QFormLayout()
        sform.setLabelAlignment(Qt.AlignRight)
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(0, 3600)
        self.timeout_spin.setValue(0)
        # 不显示上下箭头，只让用户直接输入秒数（箭头命中区在小控件上
        # 容易误点，而且在 Windows 原生样式下和 QSS 的 padding 打架）
        self.timeout_spin.setButtonSymbols(
            QSpinBox.ButtonSymbols.NoButtons)
        sform.addRow("超时(秒)", self.timeout_spin)

        self.redirect_chk = QCheckBox("自动跟随重定向 (3xx)")
        self.redirect_chk.setChecked(True)
        sform.addRow("重定向", self.redirect_chk)

        self.ssl_chk = QCheckBox("校验 HTTPS 证书")
        sform.addRow("SSL", self.ssl_chk)
        sl.addLayout(sform)
        sl.addStretch(1)
        self.req_tabs.addTab(setup_page, get_icon("settings", 13), "设置")

        # 功能说明：放在最后，纯文本域，可以为空。
        # 落库存 http_request.Remark（这个列一直存在，之前只是没用上）。
        self.doc_edit = QPlainTextEdit()
        self.doc_edit.setPlaceholderText("这个接口的详细使用说明(可以为空),在导出文档的时候会使用功能说明")
        self.doc_edit.setTabChangesFocus(True)   # Tab 键不往里插缩进
        self.req_tabs.addTab(self.doc_edit, get_icon("copy", 13), "功能说明")

        # 初始按默认方法（GET）同步 Body 可用性
        self._sync_body_enabled()

    def _build_resp_pages(self):
        # Body：按内容类型自动切换展示方式（图片渲染 / 语法高亮 / 下载）
        # 状态码、耗时这些元信息已经并进「响应头」页顶栏，不再单独占一页
        self.resp_body_view = ResponseBodyView()
        self.resp_tabs.addTab(self.resp_body_view, get_icon("body", 13), "Body")

        # 响应头：状态 / 耗时 / 大小 + 可过滤的两列表格
        self.resp_headers = ResponseHeadersView()
        self.resp_tabs.addTab(self.resp_headers,
                              get_icon("response_headers", 13), "响应头")

        # 请求信息：这次实际发出的方法 / URL / 参数 / 头 / Cookie / Body，
        # 分段卡片展示，每段可单独复制
        self.resp_request_info = RequestInfoView()
        self.resp_tabs.addTab(self.resp_request_info,
                              get_icon("request", 13), "请求信息")

        # cURL：把这次请求还原成可直接粘贴执行的命令，两个平台各一页
        self.resp_win_curl = CurlView("windows")
        self.resp_tabs.addTab(self.resp_win_curl,
                              get_icon("windows", 13), "Windows CURL")

        self.resp_linux_curl = CurlView("linux")
        self.resp_tabs.addTab(self.resp_linux_curl,
                              get_icon("linux", 13), "Linux CURL")

        # 响应示例：手写的响应内容样例，排在最后。
        # 这是**用户自己维护的**文档（不是本次发送的结果），
        # 所以它跟着请求一起存 http_request.ResponseExample，
        # 跟「响应 Body」页那个一次性的展示是两回事。
        self.example_edit = QPlainTextEdit()
        self.example_edit.setPlaceholderText("响应示例:导出文档会解析JSON格式数据,其他格式不可以导出文档")
        self.example_edit.setTabChangesFocus(True)
        self.resp_tabs.addTab(self.example_edit,
                              get_icon("response_headers", 13), "响应示例")

    def _connect(self):
        self.send_btn.clicked.connect(self.on_send)
        # 保存按钮不直连 on_save：走 save_clicked 让主窗口在保存后
        # 同步左侧列表，和 Ctrl+S 完全一致
        self.save_btn.clicked.connect(self._on_save_button)
        self.save_as_btn.clicked.connect(self._on_save_as_button)
        self.name_edit.textChanged.connect(self._mark_dirty)
        self.url_edit.textChanged.connect(self._mark_dirty)
        # 地址栏与 Params 双向联动：粘贴立即合并，手动编辑在回车/失焦时合并。
        self.url_edit.urlPasted.connect(self._on_url_pasted)
        self.url_edit.editingFinished.connect(self._on_url_edit_finished)
        self.method_combo.currentTextChanged.connect(self._on_method_changed)
        self.params_table.changed.connect(self._on_params_changed)
        self.headers_table.changed.connect(self._mark_dirty)
        self.body_edit.textChanged.connect(self._mark_dirty)
        self.body_edit.textChanged.connect(self._check_json_syntax)
        self.body_edit.textChanged.connect(self._sync_body_folds)
        self.formdata_table.changed.connect(self._mark_dirty)
        self.urlencode_table.changed.connect(self._mark_dirty)
        self.body_tabs.currentChanged.connect(self._on_body_tab_changed)
        self.auth_type_combo.currentIndexChanged.connect(self._mark_dirty)
        # 这些字段也都存进库，改了却不算脏的话关标签会静默丢弃
        self.cookie_table.changed.connect(self._mark_dirty)
        self.auth_user.textChanged.connect(self._mark_dirty)
        self.auth_pass.textChanged.connect(self._mark_dirty)
        self.auth_token.textChanged.connect(self._mark_dirty)
        self.timeout_spin.valueChanged.connect(self._mark_dirty)
        self.redirect_chk.toggled.connect(self._mark_dirty)
        self.ssl_chk.toggled.connect(self._mark_dirty)
        self.doc_edit.textChanged.connect(self._mark_dirty)
        self.example_edit.textChanged.connect(self._mark_dirty)

    def _merge_url_params_into_params(self, raw):
        """把 URL query 合并进现有 Params，返回本次解析到的参数数量。

        同名参数更新已有行而不是重复追加，因此反复粘贴同一个地址不会
        越叠越多；已有行的必填/说明/示例等元信息保留。URL 里明确出现的
        参数视为启用，避免“地址栏有、发送时却没有”。未出现在 URL 里的
        旧参数一律保留。
        """
        try:
            parts = urlsplit((raw or "").strip())
        except ValueError:
            return 0
        pairs = (parse_qsl(parts.query, keep_blank_values=True)
                 if parts.query else [])
        if not pairs:
            return 0

        rows = self.params_table.data()
        used = set()
        changed = False
        for key, value in pairs:
            match = None
            for i, row in enumerate(rows):
                if i not in used and row.get("key", "") == key:
                    match = i
                    break
            if match is None:
                rows.append({"key": key, "value": value, "enabled": True,
                             "required": False, "desc": "", "example": ""})
                used.add(len(rows) - 1)
                changed = True
            else:
                if (rows[match].get("value", "") != value
                        or not rows[match].get("enabled", True)):
                    rows[match]["value"] = value
                    rows[match]["enabled"] = True
                    changed = True
                used.add(match)
        if changed:
            self.params_table.set_data(rows)
        return len(pairs)

    def _sync_url_from_params(self, force=False):
        """按当前启用的 Params 重建地址栏 query，保留 scheme/host/path/fragment。"""
        if (self._loading and not force) or self._syncing_url:
            return
        raw = self.url_edit.text().strip()
        if not raw:
            return
        try:
            parts = urlsplit(raw)
        except ValueError:
            return
        query = urlencode(self.params_table.active_pairs(), doseq=True)
        updated = urlunsplit((parts.scheme, parts.netloc, parts.path,
                              query, parts.fragment))
        if updated != self.url_edit.text():
            self._syncing_url = True
            try:
                self.url_edit.setText(updated)
            finally:
                self._syncing_url = False

    def _on_params_changed(self):
        """Params 增删改、启用状态变化时，立即回写地址栏。"""
        if self._loading:
            return
        self._sync_url_from_params()
        self._mark_dirty()

    def _on_url_pasted(self):
        """粘贴地址：query 合并进现有 Params，地址栏保留完整参数。"""
        raw = self.url_edit.text().strip()
        if not raw:
            return
        count = self._merge_url_params_into_params(raw)
        self._sync_url_from_params()
        if count:
            self.status_message.emit(
                "已从地址解析 %d 个参数到 Params 表（保留现有参数）" % count)
        else:
            self.status_message.emit("地址中没有参数，已保留现有 Params")

    def _on_url_edit_finished(self):
        """手动改完地址（回车/失焦）后，把 query 合并进 Params 并规范化。"""
        if self._loading or self._syncing_url:
            return
        raw = self.url_edit.text().strip()
        if not raw:
            return
        count = self._merge_url_params_into_params(raw)
        self._sync_url_from_params()
        if count:
            self.status_message.emit(
                "已从地址同步 %d 个参数到 Params 表（保留现有参数）" % count)

    def _check_json_syntax(self):
        """Body→JSON 页的实时校验：写错了在编辑框下面给一行红字提示。

        ⚠️ 只提示不拦截：发送时发的还是编辑框里的原文 —— 用户可能
        就想发一段故意不合法的内容看服务端怎么回（调试场景很常见）。
        空内容不提示（还没写不算错）。
        """
        text = self.body_edit.toPlainText()
        if not text.strip():
            self.json_error_label.clear()
            self.json_error_label.hide()
            return
        try:
            json.loads(text)
        except ValueError as exc:
            self.json_error_label.setText("JSON 格式错误：%s" % exc)
            self.json_error_label.show()
        else:
            self.json_error_label.clear()
            self.json_error_label.hide()

    def _sync_body_folds(self):
        """Body→JSON 编辑态的行号/折叠同步：文本每次变化重算折叠区间。

        和响应 Body 不同，这里**不要求 JSON 合法** —— compute_fold_ranges
        只认「行尾 { [ / 行首 } ]」的缩进结构，输入到一半（暂时不合法）
        也能折叠。行数没变时保留已折叠状态（改键名/值不抖开折叠），
        增删了行则全部展开（行号漂移，保留会折错地方）。
        """
        self.body_edit.sync_edit_ranges(
            compute_fold_ranges(self.body_edit.toPlainText()))

    # ------------------------------------------------------------ 数据

    def display_name(self):
        return self.name_edit.text() or "未命名请求"

    def tab_title(self):
        # 方法名不再写进标题：标签左侧已经有一个彩色的方法徽标
        # （GET/POST/PUT/DELETE），标题里再写一遍就是「GET GET 名字」。
        prefix = "*" if self.dirty else ""
        return "%s%s" % (prefix, self.display_name())

    def collect_fields(self):
        # 地址栏展示的是可直接复制的完整 URL；落库/发送仍采用“基础 URL +
        # query_params”的结构，避免 http_client 再次拼接 query 时参数发两遍。
        self._merge_url_params_into_params(self.url_edit.text().strip())
        self._sync_url_from_params()
        raw = self.url_edit.text().strip()
        try:
            parts = urlsplit(raw)
            base_url = urlunsplit((parts.scheme, parts.netloc, parts.path,
                                   "", parts.fragment))
        except ValueError:
            base_url = raw
        # 只写了 query（如 ?a=123）时，剥掉 query 后基础地址是空串。
        # 保留原始相对地址，避免被当成「没填 URL」直接拦下；实际发送
        # 时 query 已并入 Params，基础地址由当前环境提供（见 on_send）。
        if not base_url and raw:
            base_url = raw
        body_type, body_content = self._collect_body()
        return {
            "name": self.display_name(),
            "method": self.method_combo.currentText(),
            "url": base_url,
            "query_params": self.params_table.data(),
            "headers": self.headers_table.data(),
            "cookies": self.cookie_table.data(),
            "body_type": body_type,
            "body_content": body_content,
            "auth_type": self.auth_type_combo.currentData() or "none",
            "auth_config": {
                "username": self.auth_user.text(),
                "password": self.auth_pass.text(),
                "token": self.auth_token.text(),
            },
            "timeout": self.timeout_spin.value(),
            "follow_redirects": self.redirect_chk.isChecked(),
            "verify_ssl": self.ssl_chk.isChecked(),
            "remark": self.doc_edit.toPlainText(),
            "response_example": self.example_edit.toPlainText(),
        }

    # ------------------------------------------------------------ Body

    def _collect_body(self):
        """从 Body 子 tab 收集 (body_type, body_content)。

        - none      -> ("none", "")
        - form-data -> ("form-data", 行列表的 JSON 文本)
        - urlencode -> ("urlencode", 行列表的 JSON 文本)
        - JSON      -> ("json", 编辑框原文)
        """
        idx = self.body_tabs.currentIndex()
        if idx == 1:
            import json as _json
            return "form-data", _json.dumps(
                self.formdata_table.data(), ensure_ascii=False)
        if idx == 2:
            import json as _json
            return "urlencode", _json.dumps(
                self.urlencode_table.data(), ensure_ascii=False)
        if idx == 3:
            return "json", self.body_edit.toPlainText()
        return "none", ""

    def _apply_body(self, body_type, body_content):
        """把库里的 (body_type, body_content) 还原到 Body 子 tab。"""
        import json as _json
        bt = (body_type or "none").lower()
        # 旧版本遗留类型：form 走 urlencode（数据在 query 参数里），
        # xml/raw 的文本原样放进 JSON 编辑框
        if bt == "form":
            bt = "urlencode"
        elif bt in ("xml", "raw"):
            bt = "json"
        if bt not in ("none", "form-data", "urlencode", "json"):
            bt = "none"

        index = {"none": 0, "form-data": 1, "urlencode": 2, "json": 3}[bt]
        self.body_tabs.setCurrentIndex(index)
        if bt == "form-data":
            try:
                rows = _json.loads(body_content or "[]")
            except ValueError:
                rows = []
            if isinstance(rows, dict):
                rows = rows.get("rows", [])
            self.formdata_table.set_data(rows if isinstance(rows, list) else [])
        elif bt == "urlencode":
            try:
                rows = _json.loads(body_content or "[]")
            except ValueError:
                rows = []
            if isinstance(rows, dict):
                rows = rows.get("rows", [])
            self.urlencode_table.set_data(rows if isinstance(rows, list) else [])
        elif bt == "json":
            self.body_edit.setPlainText(body_content or "")

    def _on_body_tab_changed(self, *_):
        self._mark_dirty()

    def load_from_db(self, pk):
        row = repo.get_request(pk)
        if not row:
            return
        self._apply_fields(repo.row_to_fields(row))
        self.dirty = False
        self._refresh_title()
        self._sync_auth_fields()
        self._sync_body_enabled()
        # 载入的方法不一定是 GET，颜色跟着换（_loading 只挡脏标记，
        # 不挡配色）
        self._apply_method_color()

    def apply_fields(self, fields, mark_dirty=True):
        """把一份字段字典填进界面（历史请求回填用）。

        和 load_from_db 的区别：数据来源不是库里的行，而是调用方给的
        字典（键名与 collect_fields / row_to_fields 一致）。默认把
        tab 置为**未保存**（dirty），用户不保存就消失。
        """
        self._apply_fields(fields or {})
        self._sync_auth_fields()
        self._sync_body_enabled()
        self._apply_method_color()
        if mark_dirty:
            self.dirty = True
            self._refresh_title()

    def _apply_fields(self, f):
        """字段字典 -> 各控件（_loading 挡住脏标记）。"""
        self._loading = True
        self.name_edit.setText(f.get("name") or "新建请求")
        self.method_combo.setCurrentText(f.get("method") or "GET")
        self.url_edit.setText(f.get("url") or "")
        self.params_table.set_data(f.get("query_params") or [])
        self.headers_table.set_data(f.get("headers") or [])
        self.cookie_table.set_data(f.get("cookies") or
                                   [{"key": "", "value": "", "enabled": True}])
        self._apply_body(f.get("body_type") or "none", f.get("body_content") or "")
        auth_type = f.get("auth_type") or "none"
        self.auth_type_combo.setCurrentIndex(
            max(0, self.auth_type_combo.findData(auth_type)))
        cfg = f.get("auth_config") or {}
        self.auth_user.setText(cfg.get("username", ""))
        self.auth_pass.setText(cfg.get("password", ""))
        self.auth_token.setText(cfg.get("token", ""))
        self.timeout_spin.setValue(max(0, int(f.get("timeout") or 0)))
        self.redirect_chk.setChecked(bool(f.get("follow_redirects")))
        self.ssl_chk.setChecked(bool(f.get("verify_ssl")))
        self.doc_edit.setPlainText(f.get("remark") or "")
        self.example_edit.setPlainText(f.get("response_example") or "")
        # 老数据可能把 query 只存在 URL 里，也可能只存在 Params 里；加载时
        # 先合并再重建地址栏，保证两种旧格式都能继续编辑和复制。
        self._merge_url_params_into_params(self.url_edit.text().strip())
        self._sync_url_from_params(force=True)
        self._loading = False

    def _sync_body_enabled(self, *_):
        """GET 这类不支持 Body 的方法：Body tab 整个禁用，点不了。

        如果当前正停在 Body 页，自动跳回 Params，避免停在禁用页上发呆。
        """
        method = self.method_combo.currentText().upper()
        allowed = method in BODY_METHODS
        self.req_tabs.setTabEnabled(self._body_tab_index, allowed)
        if not allowed and self.req_tabs.currentIndex() == self._body_tab_index:
            self.req_tabs.setCurrentIndex(0)

    def on_save(self):
        """保存到数据库。未保存的新请求要先问「存到哪个目录」。

        返回 request_id；用户在选择目录时取消则返回 None（不算保存，
        dirty 保持不变，界面上的内容也不会丢）。
        """
        fields = self.collect_fields()
        if not fields["url"]:
            self.status_message.emit("URL 为空，请先填写请求地址")
            return None
        if self.request_id:
            repo.update_request(self.request_id, fields)
        else:
            folder_id = repo.ROOT
            if callable(self.ask_folder):
                picked = self.ask_folder()
                if picked is None:
                    # 取消 = 这次不保存；留在标签页里继续编辑
                    self.status_message.emit("已取消保存")
                    return None
                folder_id = picked
            self.request_id = repo.add_request(
                folder_id, fields["name"], fields["method"], fields["url"])
            repo.update_request(self.request_id, fields)
            self.request_saved.emit(self.request_id)
        self.dirty = False
        self._refresh_title()
        self.status_message.emit("已保存：%s" % fields["name"])
        return self.request_id

    def _on_save_button(self):
        """界面上点「保存」：保存成功后通知主窗口同步左侧列表。"""
        if self.on_save():
            self.save_clicked.emit()

    def on_save_as(self):
        """另存为：用当前界面上的内容**新建**一个请求，原请求保持不动。

        - 目录：**总是弹目录选择，由用户当场指定去处**（2026-11-17 用户
          定 —— 以前已保存的请求直接落回原目录，看起来就像"创建副本"，
          这是个 bug）。取消选择则什么都不做；
        - 名字：保持原名；目标目录里撞了名自动补序号；
        - 当前标签页的 request_id / dirty **不变** —— 另存出去的是另一条
          记录，主窗口会把它单独开成一个标签页。

        返回新请求的 id；用户取消或 URL 为空时返回 None。
        """
        fields = self.collect_fields()
        if not fields["url"]:
            self.status_message.emit("URL 为空，请先填写请求地址")
            return None

        ask = self.ask_save_as_folder or self.ask_folder
        if not callable(ask):
            self.status_message.emit("没有可用的目录选择入口，无法另存为")
            return None
        folder_id = ask()
        if folder_id is None:
            self.status_message.emit("已取消另存为")
            return None

        # 名字保持原名；目标目录里已有同名时补序号（"xxx"、"xxx 2"…）
        name = repo.unique_copy_name(fields["name"] or "新建请求", folder_id, "")
        fields["name"] = name
        new_id = repo.add_request(folder_id, name,
                                  fields["method"], fields["url"])
        repo.update_request(new_id, fields)
        self.status_message.emit("已另存为：%s" % name)
        self.save_as_clicked.emit(new_id)
        return new_id

    def _on_save_as_button(self):
        self.on_save_as()

    # ------------------------------------------------------------ 必填校验

    def _validate_required(self, body_type=""):
        """校验勾了「必填」但没填内容的参数。全部通过才返回 True。

        只校验**当前会发出去**的部分：GET 这类不带 Body 的方法跳过
        Body 校验（Body 页签被禁用时 body_tabs 的 currentIndex 还留在
        旧页上，collect_fields 会报出过期的 body_type，不能拿它拦 GET）；
        urlencode 没被选中时也不校验它。Params 永远要校验（GET 也发送）。
        """
        if not self._check_table_required(self.params_table,
                                          "Params", tab_index=0):
            return False
        if self.method_combo.currentText().upper() not in BODY_METHODS:
            return True                    # GET 等方法根本不发 Body
        if body_type == "form-data":
            if not self._check_table_required(self.formdata_table,
                                              "form-data",
                                              tab_index=self._body_tab_index,
                                              body_index=1):
                return False
        elif body_type == "urlencode":
            if not self._check_table_required(self.urlencode_table,
                                              "x-www-form-urlencoded",
                                              tab_index=self._body_tab_index,
                                              body_index=2):
                return False
        return True

    def _check_table_required(self, table, label, tab_index, body_index=None):
        missing = table.missing_required()
        if not missing:
            return True
        names = "、".join(missing[:5])
        if len(missing) > 5:
            names += " 等 %d 项" % len(missing)
        msg = "必填参数未填写：%s（%s）" % (names, label)
        self.status_message.emit(msg)
        self.resp_headers.show_error(msg)
        self.resp_body_view.show_error(msg)
        # 跳到出问题的页签并定位到第一行，省得用户自己找
        self.req_tabs.setCurrentIndex(tab_index)
        if body_index is not None:
            self.body_tabs.setCurrentIndex(body_index)
        table.focus_first_missing(missing)
        return False

    # ------------------------------------------------------------ 发送

    @staticmethod
    def _global_config():
        """取全局 Header / Cookie 的键值对（开关关着就返回空）。

        ⚠️ **每次发送都现取**，不缓存：用户在另一个窗口改了全局配置
        或切换了开关，下一次发送就该生效。
        """
        from utils.config_util import AppConfig
        gh, gc = [], []
        try:
            if AppConfig.get("global_header_enabled"):
                gh = repo.global_items_as_pairs(repo.GLOBAL_HEADER)
            if AppConfig.get("global_cookie_enabled"):
                gc = repo.global_items_as_pairs(repo.GLOBAL_COOKIE)
        except Exception:
            # 全局配置读不出来不能挡住发送 —— 少带点东西比发不出去强
            gh, gc = [], []
        return gh, gc

    def _active_environment(self):
        """取当前选中环境的默认地址和 Header，没选则返回 None。

        每次发送现取：用户在环境管理窗口改了地址或 Header，下一次发送
        就按新值走，不缓存。读取失败会把原因记到 ``self._env_error``，
        由发送时明确提示，而不是静默当成「没选环境」。
        """
        from utils.config_util import AppConfig
        self._env_error = ""
        try:
            pk = AppConfig.get("active_environment_id") or 0
            if not pk:
                return None
            env = repo.get_environment(pk)
            if not env:
                return None
            return {
                "name": env["name"],
                "base_url": env["base_url"],
                "headers": repo.environment_headers_as_pairs(pk),
            }
        except Exception as exc:
            self._env_error = "%s: %s" % (type(exc).__name__, exc)
            return None

    def _describe_env_apply(self, env, raw_url, effective_url):
        """给状态栏一句明确说明：环境地址到底拼没拼、为什么。"""
        if self._env_error:
            return "读取当前环境失败（未拼接）：%s" % self._env_error
        if not env:
            return ""
        name = env.get("name") or "当前环境"
        base = (env.get("base_url") or "").strip()
        if not base:
            return "环境「%s」未配置默认请求地址，未拼接" % name
        if effective_url != (raw_url or "").strip():
            return "已按环境「%s」拼接地址：%s" % (name, effective_url)
        return ("完整 http(s) 地址，未拼接环境「%s」地址（已融合环境 Header）"
                % name)

    def on_send(self):
        if self._thread is not None:
            self.on_cancel()
            return

        self._env_note = ""
        self._effective_url = ""
        fields = self.collect_fields()
        # 请求在后台飞行时用户还能继续编辑；历史必须记「发出去的那份」，
        # 不能在回调里再次 collect_fields()
        self._sent_fields = fields
        # 全局 Header / Cookie：开关关着就不带（数据本身保留在库里，
        # 用户只是暂时不想用）。优先级由发送层统一处理：
        # 请求 Header > 请求 Cookie > 全局 Header > 全局 Cookie
        gh, gc = self._global_config()
        env = self._active_environment()
        env_base_url = env["base_url"] if env else ""
        env_headers = env["headers"] if env else []

        # 只写了 query（如 ?a=123）时基础地址为空：query 已在 Params 里，
        # 发送时传空基础地址，由环境默认地址充当基础地址，避免 query 拼两遍
        query_only = fields["url"].startswith("?")
        send_url = "" if query_only else fields["url"]
        if not fields["url"] or (query_only and not env_base_url.strip()):
            if fields["url"]:
                msg = "只写了查询参数，请填写请求地址或选择带默认地址的环境。"
            else:
                msg = "URL 为空，请先填写请求地址再发送。"
            self.status_message.emit(msg.rstrip("。"))
            self.resp_headers.show_error(msg)
            self.resp_body_view.show_error(msg)
            self._clear_sent_details()
            return

        # 没勾「启用」的行只是暂时不发送，数据还留在表格和库里
        # （Params / Headers / Cookie 三张表都带启用开关）
        params = [p for p in fields["query_params"]
                  if p.get("enabled", True)]
        headers = [h for h in fields["headers"]
                   if h.get("enabled", True)]
        body_text = fields["body_content"]
        body_type = fields["body_type"]

        # 勾了「必填」但没填内容的参数，发送前拦住
        if not self._validate_required(body_type):
            return

        # 表单类 Body：行数据交给发送层拼请求体，query 参数照常拼 URL
        form_rows = None
        if body_type == "form-data":
            form_rows = self.formdata_table.rows_for_send()
        elif body_type == "urlencode":
            form_rows = self.urlencode_table.rows_for_send()

        effective_url = apply_environment_url(fields["url"], env_base_url)
        self._effective_url = effective_url
        self._env_note = self._describe_env_apply(
            env, fields["url"], effective_url)
        if self._env_note:
            self.status_message.emit(self._env_note)

        kwargs = {
            "method": fields["method"],
            "url": send_url,
            "params": params,
            "headers": headers,
            "body_type": body_type,
            "body_text": body_text,
            "form_pairs": form_rows,
            "cookies": [c for c in (fields.get("cookies") or [])
                        if c.get("enabled", True)],
            "auth_type": fields["auth_type"],
            "auth_cfg": fields["auth_config"],
            "timeout": fields["timeout"],
            "follow_redirects": fields["follow_redirects"],
            "verify_ssl": fields["verify_ssl"],
            "global_headers": gh,
            "global_cookies": gc,
            "env_base_url": env_base_url,
            "env_headers": env_headers,
        }

        self._cancel_flag = {"cancel": False}
        self.send_btn.setText("停止")
        self.send_btn.setIcon(get_icon("stop", 14))
        self.resp_headers.show_pending(fields["method"], effective_url)
        # 发送过程不切页签：用户停在哪一页就一直待在哪一页，
        # 「请求中…」的反馈由各页自己给（Body 页显示占位文字）。
        self.resp_body_view.show_pending(fields["method"], effective_url)

        self._thread = QThread(self)
        self._worker = SendWorker(kwargs, self._cancel_flag)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.done.connect(self._on_response)
        self._thread.start()

    def on_cancel(self):
        """点「停止」：立刻中断请求，不等网络自己超时。

        置取消标记只是第一步——真正让阻塞中的 urlopen/read 退出
        靠的是发送层里对 socket 的 shutdown。这里顺手把按钮和状态
        复位，用户点完马上看到「已停止」，不会有滞后感。
        """
        if self._thread is None:
            return
        self._cancel_flag["cancel"] = True
        # 唤醒阻塞中的 socket 读取：只置标记的话 timeout=0 的响应体
        # 会一直读不完，线程永远退不掉
        abort = self._cancel_flag.get("abort")
        if callable(abort):
            try:
                abort()
            except Exception:
                pass
        self._env_note = ""
        self.status_message.emit("已停止请求")
        # 按钮立刻复位，不必等工作线程回传 done（关闭连接可能要一点时间）
        self.send_btn.setText("发送")
        self.send_btn.setIcon(get_icon("send", 14))
        self.resp_headers.show_cancelled()
        self.resp_body_view.show_cancelled()
        self._teardown_thread(graceful=False)

    def _finish_sending(self):
        """请求结束（成功/失败/取消）后把发送按钮还原。"""
        self.send_btn.setText("发送")
        self.send_btn.setIcon(get_icon("send", 14))
        self.send_btn.setToolTip("发送请求 (Ctrl+Enter)")

    def _clear_sent_details(self):
        """失败时空掉「请求信息 / CURL」页，别显示上一次成功的旧报文。"""
        self.resp_request_info.clear()
        self.resp_win_curl.clear()
        self.resp_linux_curl.clear()

    def _on_response(self, result):
        self._teardown_thread()
        self._finish_sending()

        if result.cancelled:
            # 已停止：界面在 on_cancel 里就摆好了，这里只兜住事后的回调
            return

        if result.error:
            # 连接失败/取消不记历史：那次请求没收到回音。
            # 把实际请求地址一并显示出来：环境地址与请求地址直连后可能
            # 拼成非法主机名（如 https://host + a=123 -> https://hosta=123），
            # 只报 DNS 错误的话看不出环境到底拼没拼。
            actual_url = (getattr(result, "request_url", "")
                          or self._effective_url)
            err_text = result.error
            if actual_url:
                err_text = "%s\n实际请求地址：%s" % (err_text, actual_url)
            self.resp_body_view.show_error(err_text)
            # 状态 / 耗时 / 响应头全部收进「响应头」页，一起清干净
            self.resp_headers.show_error(err_text)
            self._clear_sent_details()
            self.status_message.emit(result.error + (
                "（%s）" % self._env_note if self._env_note else ""))
            return

        # 拿到响应（无论状态码）才算发送过一次；
        # 用 on_send 时的快照，不用此刻可能被用户改过的界面内容。
        repo.add_history(getattr(self, "_sent_fields", None)
                         or self.collect_fields())

        # 图片直接渲染、HTML/JSON/XML 高亮、二进制给下载
        self.resp_body_view.show_result(result)

        # 状态码 / 耗时 / 大小 / Content-Type / 最终地址都在这一页的顶栏
        self.resp_headers.show_result(result)
        self.resp_request_info.show_result(result)
        self.resp_win_curl.show_result(result)
        self.resp_linux_curl.show_result(result)
        # 完成后同样不切页签，避免「发送 → 跳到响应头 → 又跳回 Body」的闪烁

        if self.request_id:
            repo.record_run_result(self.request_id, result.status, result.elapsed)
        self.status_message.emit(
            "%s %s -> %d (%d ms)%s" % (
                result.status, result.reason or "", result.status,
                result.elapsed,
                (" · " + self._env_note) if self._env_note else ""))

    def _teardown_thread(self, graceful=True):
        """收掉发送线程。

        graceful=False 用于「停止」：用户已经点了停止，不能再
        quit()+wait(2000) 干等两秒——那正是点了没反应的元凶。
        这里只断开信号、置空引用，工作线程靠取消标记和 socket
        shutdown 自行退出（daemon 线程，不会拖住程序）。
        """
        if self._thread is None:
            return
        th, wk = self._thread, self._worker
        self._thread = None
        self._worker = None
        if wk is not None:
            try:
                wk.done.disconnect()
            except (RuntimeError, TypeError):
                pass
        if graceful:
            th.quit()
            th.wait(2000)
        else:
            # 不等待；等工作线程真正结束后再让它自己回收
            th.finished.connect(th.deleteLater)
            th.quit()

    # ------------------------------------------------------------ 杂项

    def _mark_dirty(self, *_):
        if self._loading:
            return
        was = self.dirty
        self.dirty = True
        self._refresh_title()
        if not was:
            self.dirty_changed.emit()

    def _refresh_title(self):
        self.dirty_changed.emit()

    def _on_method_changed(self, *_):
        self._apply_method_color()
        self._sync_body_enabled()
        self._mark_dirty()

    def _apply_method_color(self):
        """按当前方法刷新下拉框字色（只改颜色，不加背景）。"""
        # ⚠️ 先让主题系统忘掉旧方法的 QSS 原文：我们即将 setStyleSheet
        # 换成新方法的颜色，但主题缓存里还是旧方法那份。不清的话，
        # 下次切标签页触发显示钩子（或切主题）就会把旧颜色刷回来，
        # 表现为「POST 显示成 GET 的绿色」。
        from utils import theme
        theme.forget_original(self.method_combo)
        self.method_combo.setStyleSheet(
            method_color_style(self.method_combo.currentText()))

    def _sync_auth_fields(self, *_):
        at = self.auth_type_combo.currentData()
        self.auth_user.setEnabled(at == "basic")
        self.auth_pass.setEnabled(at == "basic")
        self.auth_token.setEnabled(at == "bearer")

    def prepare_for_removal(self):
        """标签被关闭/删除前调用：停请求，且别让运行中的线程随标签析构。"""
        if self._thread is None:
            return
        th, wk = self._thread, self._worker
        self.on_cancel()                      # 置取消标记 + 停止按钮复位
        th.setParent(None)                    # 从 RequestTab 的控件树上摘下来
        holder = (th, wk)
        _DETACHED_SENDERS.append(holder)

        def _release():
            if holder in _DETACHED_SENDERS:
                _DETACHED_SENDERS.remove(holder)

        th.finished.connect(_release)

    def closeEvent(self, event):
        self._teardown_thread()
        super().closeEvent(event)


def _mono(size=10, bold=False):
    fams = QFontDatabase.families()
    for name in ("Consolas", "JetBrains Mono", "Menlo", "Courier New"):
        if name in fams:
            f = QFont(name, size)
            f.setBold(bold)
            return f
    f = QFont()
    f.setPointSize(size)
    f.setBold(bold)
    f.setStyleHint(QFont.Monospace)
    return f
