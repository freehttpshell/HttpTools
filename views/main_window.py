#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""主窗口：左侧导航树 + 右侧 QTabWidget 请求页。"""

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMainWindow,
    QMenu, QMessageBox, QSplitter, QSizePolicy, QStatusBar,
    QSystemTrayIcon, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)
from PySide6.QtWidgets import QProxyStyle, QStyle

from models import repo
from models.repo import NODE_FOLDER, NODE_REQUEST
from utils import icon_util, theme
from utils import data_transfer as dt
from utils.config_util import AppConfig
from utils.icon_util import (
    get_icon, get_logo_icon, get_method_label_icon, method_label_size,
)
from utils.window_util import restore_geometry, save_geometry
from utils.constant_util import APP_VERSION
from views.request_tab import RequestTab
from views.settings_dialog import CLOSE_TRAY, SettingsDialog
from views.sidebar import MENU_QSS, Sidebar
from views.tab_bar import (
    ACT_COPY_TAB, RequestTabBar, availability, build_menu, targets_for,
)


class TightToolButtonStyle(QProxyStyle):
    """把工具栏按钮里「图标到文字」的空隙压小。

    ⚠️ **QSS 改不了这个间距**：Qt 在绘制
    `ToolButtonTextBesideIcon` 时按 `pixelMetric(PM_ToolBarItemSpacing)`
    （默认 6px）加上自己的留白，实测每个按钮中间空了约 7px，
    十来个按钮排下来显得很松。只有走 `pixelMetric` 才能改。

    ⚠️ **枚举名是 `PM_ToolBarItemSpacing`** —— 查文档时容易写成
    `PM_ToolBarIconSpacing`，PySide6 里根本没这个名字，
    会在运行时报 AttributeError。

    ⚠️ **挂在 `QApplication` 上，不是挂到窗口**：`widget.setStyle()`
    要求传入的 style 对象归你所有（会取走所有权），而
    `QWidget.style()` 返回的可能是 Qt 内部的临时包装对象 ——
    那样构造窗口时就会段错误（实测）。

    只改这一个 metric，其它度量一律沿用原 style —— 免得影响
    菜单、滚动条、表格这些地方的本来的观感。
    """

    ICON_SPACING = 2

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QStyle.PixelMetric.PM_ToolBarItemSpacing:
            return self.ICON_SPACING
        return super().pixelMetric(metric, option, widget)


def apply_tight_toolbar_style(app=None):
    """把紧凑 style 装到整个应用上，返回装的 style（存着防回收）。

    全应用只装一次 —— 重复 `setStyle()` 会让之前那些控件的样式链失效。
    """
    app = app or QApplication.instance()
    if app is None:
        return None
    if isinstance(app.style(), TightToolButtonStyle):
        return app.style()
    style = TightToolButtonStyle(app.style())
    # parent=app：让 QApplication 持有它，避免被 Python GC 回收后
    # C++ 侧还在用 —— 那会段错误
    style.setParent(app)
    app.setStyle(style)
    return style


class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("HttpTools %s" % APP_VERSION)
        # 最小宽度见 _sync_min_width()：按工具栏实际宽度现算，1180 是
        # 保底值（11 个「图标+文字」按钮紧凑化后约 1016px，留了余量；
        # 1366 宽的笔记本也能完整显示）
        self.setMinimumSize(1180, 640)
        self.resize(1360, 800)
        # 程序 logo：任务栏、标题栏、托盘统一用 resources/theme1/logo.png
        self.setWindowIcon(get_logo_icon())

        self._tabs = {}
        # 未保存的新请求（request_id=0）在 _tabs 里用**负数临时键**登记，
        # 这样一个窗口能同时开多个未保存请求（都拿 0 当键会互相顶掉）。
        self._temp_seq = 0
        self._tray = None
        self._tray_hinted = False
        self._force_quit = False
        # 工具窗口：kind -> 窗口对象。放在这里（而不是局部变量）是为了
        # 让 Python 别把它回收掉 —— 局部变量一返回窗口就没了
        self._tool_windows = {}
        self._history_dialog = None
        # 全局配置窗口：同样只开一个，重复点只是叫到前面
        self._global_windows = {}
        self._env_window = None
        self._build_ui()
        self._connect()
        self._setup_actions()
        self._apply_style()
        self._update_count()
        self._update_actions()          # 初始没选中任何节点，导出按钮为灰
        self.apply_theme_at_startup()   # 按上次的主题设置上色
        self._sync_min_width()          # 工具栏加按钮后要抬最小宽度
        QTimer.singleShot(0, self._restore_window)

    def _sync_min_width(self):
        """主窗口最小宽度要容得下**整条工具栏**。

        QToolBar 装不下时会把最右边的按钮收进「>>」溢出菜单 —— 用户看
        就是「关于按钮不见了」。工具栏宽度随字体和主题变，所以按
        sizeHint 现算、取下限 1180：真机字体窄算出来仍是 1180（1366
        笔记本不受影响）；离屏测试字体宽会自动抬高，任何环境都不溢出。
        """
        need = self.toolbar.sizeHint().width() + 8
        self.setMinimumWidth(max(1180, need))

    # ------------------------------------------------------------ UI

    def _add_group_separator(self):
        """加一条分组竖线。

        ⚠️ **给分隔线起名字（`toolbarSeparator`）**：PySide6 没有导出
        `QToolBarSeparator`，测试没法按类型找；而不分名字的话，
        弹性空白（也是个无名 QWidget）会混进来，数出来的数不对。
        起个名字就能用 objectName 精确点到。
        """
        act = self.toolbar.addSeparator()
        w = self.toolbar.widgetForAction(act)
        if w is not None:
            w.setObjectName("toolbarSeparator")
        return act

    def _build_ui(self):
        self.toolbar = QToolBar("主工具栏")
        self.toolbar.setIconSize(QSize(16, 16))
        self.toolbar.setMovable(False)
        # 主工具栏常驻：不许右键关掉、不许浮动成独立窗口。
        # 保存/发送已挪到请求页（发送在 URL 右边），工具栏不再重复。
        self.toolbar.setFloatable(False)
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.toolbar.setAllowedAreas(Qt.ToolBarArea.TopToolBarArea)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)
        self.toolbar.setVisible(True)

        # 新建请求/新建目录按钮
        self.toolbar.addAction(get_icon("link_add", 16), "新建请求",self.on_new_request)
        self.toolbar.addAction(get_icon("folder_add", 16), "新建目录",self.on_new_folder)
        self._add_group_separator()

        # 全部展开/折叠按钮
        self.toolbar.addAction(get_icon("expand", 16), "全部展开",lambda: self._set_all_expanded(True))
        self.toolbar.addAction(get_icon("collapse", 16), "全部折叠",lambda: self._set_all_expanded(False))
        self._add_group_separator()

        # 导出/导入按钮
        self._add_export_button()
        self._add_import_button()
        self._add_group_separator()

        # 全局 Header / 全局 Cookie 单独一组（前面有分隔线）：
        # 这两个是「偶尔改一次」的配置入口，跟左边「每次发请求都要点」的
        # 那些操作分开，视觉上更清爽。
        self.toolbar.addAction(get_icon("header", 16), "全局Header", lambda: self.open_global_config("header"))
        self.toolbar.addAction(get_icon("cookie", 16), "全局Cookie", lambda: self.open_global_config("cookie"))
        self._add_group_separator()
        # 工具按钮和刷新按钮
        self._add_tools_button()
        # 设置 / 历史请求 / 帮助按钮（「关于」收进「帮助」下拉里）
        self.toolbar.addAction(get_icon("settings", 16), "设置", self.on_settings)
        self._add_group_separator()

        # 历史请求：紧跟「设置」后面（发送历史里能翻最近 500 次请求）
        self.toolbar.addAction(get_icon("history", 16), "历史请求", self.on_history)
        self._add_help_button()

        self._add_group_separator()

        self.toolbar.addAction(get_icon("refresh", 16), "刷新", self.on_refresh)

        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        # 弹性空白：把计数文字推到右侧，别紧贴「工具」按钮
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)
        # 环境下拉框：紧贴右侧「N 个请求 · N 个目录」的左边。
        # 默认「选择环境」，底部「管理环境...」是操作项、不可被选中。
        self.env_combo = QComboBox(self.toolbar)
        self.env_combo.setObjectName("envCombo")
        self.env_combo.setMinimumWidth(152)
        self.env_combo.setToolTip("选择环境")
        self.env_combo.activated.connect(self._on_env_activated)
        # 操作项去掉 ItemIsSelectable 后不会改变 currentIndex，也不会发
        # activated；但 QListView.clicked 仍会发出，用它触发打开管理窗口。
        self.env_combo.view().clicked.connect(self._on_env_popup_clicked)
        self.toolbar.addWidget(self.env_combo)
        self._refresh_env_combo()
        self.count_label = QLabel("")
        self.toolbar.addWidget(self.count_label)

        central = QWidget()
        self.setCentralWidget(central)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(4)

        self.sidebar = Sidebar()
        self.splitter.addWidget(self.sidebar)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)

        self.tabs = QTabWidget()
        # 不用 Qt 原生关闭按钮（setTabsClosable(True) 是常显的 ✕，
        # 标题旁边一直挂着很乱）；改由 RequestTabBar 挂自绘按钮，
        # 鼠标停在某个标签上才显示。见 views/tab_bar.py
        self.tabs.setTabsClosable(False)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        # 自己画标签栏：QTabWidget 默认那个拿不到「右键命中第几个标签」，
        # 加不了批量关闭的菜单
        self.tab_bar = RequestTabBar()
        self.tabs.setTabBar(self.tab_bar)
        # 标签条上的「+」（新建请求）由 RequestTabBar 造好，挂到
        # QTabWidget 上（⚠️ 不能挂在标签栏自己身上：QTabBar 宽度只到
        # 标签内容为止，「+」摆到标签右边就出界被裁掉，画不出来）
        self.tab_bar.mount_new_button(self.tabs)
        # 标签左侧原本是 http_get.png 那类 16px 小图标，缩到 14px 后
        # 绿/蓝几乎分不清；改成「方法名彩色文字」徽标（和左侧树一致）。
        # ⚠️ 必须在 setTabBar **之后**设：setIconSize 是转发给当前标签栏的，
        # 先设再换栏，新栏会回到默认的 16×16，40px 宽的徽标被按比例
        # 缩成一条小短横（实测）。
        # ⚠️ 用 mode="tab" 那套**更紧凑**的尺寸（字号 8px、留白 2px），
        # 否则徽标太宽会把标签标题挤到很右边。
        self.tabs.setIconSize(method_label_size("tab"))
        self.tab_bar.context_requested.connect(self.on_tab_context)
        # 关闭走标签栏自己的按钮信号（原生 tabCloseRequested 只在
        # tabsClosable=True 时才会发，我们关掉了）
        self.tab_bar.close_requested.connect(self.on_tab_close)
        # 标签条最右端的「+」：新建请求，和工具栏按钮同一个入口
        self.tab_bar.new_requested.connect(self.on_new_request)
        self.tabs.currentChanged.connect(lambda _: self._update_actions())
        self.splitter.addWidget(self.tabs)

        from PySide6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.splitter)

        # 空状态提示：整块居中，但每行文字**左对齐** —— 各条说明长短差
        # 很多，逐行居中会显得参差不齐。做法是「占位页（容器）+ 弹簧」把
        # 标签推到正中间，标签自己的对齐方式用 AlignLeft。
        self.empty_label = QLabel(
            "轻量级HTTP接口调试与开发效率工具箱\n"
            "从左侧「新建请求」开始\n"
            "支持 GET POST PUT DELETE 请求方法\n"
            "支持 图片下载,文件下载请求\n"
            "支持 一键生成 CURL 命令\n"
            "支持 全局配置Header和Cookie\n"
            "支持 导出接口文档,数据导入导出,导入Swagger2文档\n"
            "支持 快捷键操作，具体请参考关于里面的说明\n"
            "支持 查看最近300次历史请求,可重复发送\n"
            "JSON格式化 URL编码解码 随机密码 等 14个效率工具\n"
        )
        self.empty_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.empty_label.setStyleSheet("color:#98A2B3;font-size:15px;")

        self.empty_page = QWidget()
        ep = QVBoxLayout(self.empty_page)
        ep.setContentsMargins(24, 24, 24, 24)
        ep.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.empty_label)
        row.addStretch(1)
        ep.addLayout(row)
        ep.addStretch(1)
        self.tabs.addTab(self.empty_page, "")

        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("就绪")

        self.splitter.setSizes([320, 1040])
        self._update_empty()

    # ------------------------------------------------------------ 工具箱

    def _make_tools_button(self):
        """造一个「工具」下拉按钮（不往工具栏里放）。

        拆出来是为了菜单和按钮能分开建（菜单样式要按当前主题刷）。
        """
        btn = QToolButton()
        btn.setText("工具箱")
        btn.setIcon(get_icon("tools", 16))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # ⚠️ **别在按钮上单独 setStyleSheet**：一设就脱离主窗口那份全局
        # QSS，按钮会比同行其他按钮高一截（实测），整条工具栏参差不齐。
        # 下拉小箭头的隐藏也一起挪到全局 QSS 里做（见 _build_qss）。
        btn.setObjectName("toolsButton")

        menu = QMenu(btn)
        menu.addAction("JSON格式化",
                       lambda: self.open_tool("json_format"))
        menu.addAction("XML格式化",
                       lambda: self.open_tool("xml_format"))
        menu.addAction("HTML格式化",
                       lambda: self.open_tool("html_format"))
        menu.addAction( "URL编码解码",
                       lambda: self.open_tool("url_format"))
        menu.addAction( "Base64编码解码",
                       lambda: self.open_tool("base64"))
        menu.addAction( "Base64图片互转",
                       lambda: self.open_tool("base64_image"))
        menu.addAction("Unicode中文互转",
                       lambda: self.open_tool("unicode"))
        menu.addAction("图片压缩",
                       lambda: self.open_tool("image_compress"))
        menu.addAction("文件对比",
                       lambda: self.open_tool("codereview"))
        menu.addAction("图片转ICO",
                       lambda: self.open_tool("image_to_ico"))
        menu.addAction("乱码转中文",
                       lambda: self.open_tool("utf8_to_cn"))
        menu.addAction("生成二维码",
                       lambda: self.open_tool("generate_qrcode"))
        menu.addAction("字符串加密",
                       lambda: self.open_tool("string_encrypt"))
        menu.addAction("日期时间转换",
                       lambda: self.open_tool("datetime_convert"))
        menu.addAction("生成随机密码",
                       lambda: self.open_tool("generate_password"))
        menu.addAction("文件信息检测",
                       lambda: self.open_tool("file_format_detect"))
        menu.addAction("一列数据排序",
                       lambda: self.open_tool("one_column_sort"))
        menu.addAction("二列数据对比",
                       lambda: self.open_tool("two_column_compare"))
        menu.addAction("JWT生成和解析",
                       lambda: self.open_tool("jwt"))
        # 局域网互传放在最后（2026-11 加，test_lan_share 钉死了这个顺序）
        menu.addAction("局域网文件互传",
                       lambda: self.open_tool("lan_share"))
        # ⚠️ 菜单建的时候就把样式按当前主题刷好：QMenu 是临时创建的顶层
        # 窗口，切主题那一次 apply 扫不到它
        menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
        btn.setMenu(menu)
        return btn, menu

    def _add_tools_button(self):
        """工具栏上的「工具」下拉，位置在「导入」右边。

        之前摆过两个位置让用户挑（紧挨导出 / 最右），最后选了紧挨导出 ——
        跟「设置」「导出」这组排在一起，不用眼睛扫到工具栏另一头。
        """
        self.tools_btn, self.tools_menu = self._make_tools_button()
        self.toolbar.addWidget(self.tools_btn)

    def _make_help_button(self):
        """造「帮助」下拉按钮（「关于」收在里面当子菜单项）。

        和「工具」同一套做法：QToolButton + InstantPopup。⚠️ 别在按钮
        上单独 setStyleSheet（会脱离全局 QSS，比同行按钮高一截）；下拉
        小箭头的隐藏由全局 QSS 的 menu-indicator 规则统一管。
        """
        btn = QToolButton()
        btn.setText("帮助")
        btn.setIcon(get_icon("help", 16))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setObjectName("helpButton")

        menu = QMenu(btn)
        menu.addAction("关于", self.on_about)
        menu.addSeparator()
        # 速查资料：都是只读表格 + Ctrl+F 过滤（见 views/reference_window.py）
        menu.addAction("HTTP状态码",
                       lambda: self.open_tool("ref_status_codes"))
        menu.addAction("HTTP请求头",
                       lambda: self.open_tool("ref_request_headers"))
        menu.addAction("HTTP响应头",
                       lambda: self.open_tool("ref_response_headers"))
        menu.addAction("ASCII对照表",
                       lambda: self.open_tool("ref_ascii"))
        menu.addAction("HTML和XML特殊字符",
                       lambda: self.open_tool("ref_html_xml_escape"))
        # ⚠️ 菜单建的时候就把样式按当前主题刷好：QMenu 是临时创建的
        # 顶层窗口，切主题那一次 apply 扫不到它（同「工具」菜单）
        menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
        btn.setMenu(menu)
        return btn, menu

    def _add_help_button(self):
        """工具栏上的「帮助」下拉，位置在「设置」右边。"""
        self.help_btn, self.help_menu = self._make_help_button()
        self.toolbar.addWidget(self.help_btn)

    # ------------------------------------------------------------ 导出

    def _make_export_button(self):
        """造「导出」下拉按钮（不往工具栏里放）。

        和「导入」同一套做法：QToolButton + InstantPopup。下拉项以后可以
        继续加（导出 Postman / 导出 curl …），不用再动工具栏布局。
        ⚠️ 别在按钮上单独 setStyleSheet：会脱离全局 QSS，比同行按钮高一截。
        """
        btn = QToolButton()
        btn.setText("导出")
        btn.setIcon(get_icon("export", 16))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setObjectName("exportButton")

        menu = QMenu(btn)
        self.export_md_action = menu.addAction("导出MD文档", self.on_export)
        menu.addAction("导出数据", self.on_export_data)
        # QMenu 是临时顶层窗口，切主题那次扫不到它，建的时候刷好
        menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
        btn.setMenu(menu)
        return btn, menu

    def _add_export_button(self):
        self.export_btn, self.export_menu = self._make_export_button()
        self.toolbar.addWidget(self.export_btn)

    def _set_export_tooltip(self, text):
        """「导出」的提示文案：按钮和菜单项都设，悬停哪里都能看见。"""
        self.export_btn.setToolTip(text)
        self.export_md_action.setToolTip(text)

    # ------------------------------------------------------------ 导入

    def _make_import_button(self):
        """造「导入」下拉按钮（不往工具栏里放）。

        和「工具」同一套做法：QToolButton + InstantPopup，菜单项以后可以
        继续加（Swagger2 / Postman / curl …），不用再动工具栏布局。
        ⚠️ 别在按钮上单独 setStyleSheet：会脱离全局 QSS，比同行按钮高一截。
        """
        btn = QToolButton()
        btn.setText("导入")
        btn.setIcon(get_icon("import", 16))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setObjectName("importButton")

        menu = QMenu(btn)
        menu.addAction("Swagger2", self.on_import_swagger2)
        menu.addAction("Postman", self.on_import_postman)
        menu.addAction("导入数据", self.on_import_data)
        # QMenu 是临时顶层窗口，切主题那次扫不到它，建的时候刷好
        menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
        btn.setMenu(menu)
        return btn, menu

    def _add_import_button(self):
        self.import_btn, self.import_menu = self._make_import_button()
        self.toolbar.addWidget(self.import_btn)

    def on_import_swagger2(self):
        """「导入 → Swagger2」：选文件 -> 校验 -> 新建 swagger2 目录并导入。

        ⚠️ 文件框**不预设 JSON 过滤**（用户要求）：任何文本文件都能选，
        只要读出来是合法 JSON 就行。
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 Swagger2 文件（swagger.json）", "",
            "所有文件 (*)")
        if not path:
            return
        self.import_swagger2_file(path)

    @staticmethod
    def _read_json_text_file(path):
        """读文本文件：utf-8 优先，读不动再试 GBK。

        中文 Windows 下记事本/老工具导出的文件常是 GBK，只认 utf-8 会
        直接 UnicodeDecodeError（它不是 OSError，外层接不住会崩）。
        两个编码都读不动才算打不开。
        """
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                return fh.read()
        except UnicodeDecodeError:
            with open(path, "r", encoding="gbk") as fh:
                return fh.read()

    def import_swagger2_file(self, path):
        """从指定路径导入（不弹选文件框，方便测试和自动化）。"""
        from utils import swagger_import as sw
        from utils.confirm import notify

        try:
            text = self._read_json_text_file(path)
            doc = sw.load_swagger2(text)          # 校验：格式不对抛异常
            fields_list = sw.build_requests(doc)
        except sw.SwaggerFormatError as exc:
            notify(self, "文件格式不正确",
                   "%s\n\n文件：%s" % (exc, path),
                   icon=QMessageBox.Icon.Warning)
            return None
        except (OSError, UnicodeDecodeError) as exc:
            notify(self, "文件打不开",
                   "读取文件失败：%s\n\n文件：%s" % (exc, path),
                   icon=QMessageBox.Icon.Warning)
            return None

        folder_id = self._apply_swagger_import(fields_list)
        self.statusBar().showMessage(
            "已导入 %d 个接口到目录「%s」" % (
                len(fields_list), repo.get_folder(folder_id)["FolderName"]))
        return folder_id

    def _apply_swagger_import(self, fields_list):
        """建一个新目录（每次导入都新建），把请求逐条写进去。"""
        # 每次都新建：重名就加序号（swagger2 / swagger2 2 …），不覆盖旧目录
        name = repo.unique_folder_name("swagger2", repo.ROOT)
        folder_id = repo.add_folder(name, repo.ROOT)
        for fields in fields_list:
            pk = repo.add_request(folder_id, fields["name"], fields["method"],
                                  fields["url"])
            repo.update_request(pk, fields)
        self._reveal_imported_folder(folder_id)
        return folder_id

    def _reveal_imported_folder(self, folder_id):
        """导入完成后：刷新侧栏，展开并选中新目录。"""
        self.sidebar.refresh()
        item = self.sidebar._find(folder_id, NODE_FOLDER)
        if item is not None:
            item.setExpanded(True)
        self.sidebar._select(folder_id, NODE_FOLDER)
        self._update_actions()

    # ------------------------------------------------ Postman 导入

    def on_import_postman(self):
        """「导入 → Postman」：选文件 -> 校验 -> 新建 Postman导入 目录。

        ⚠️ 文件框不预设过滤（与 Swagger2 一致）：任何文本文件都能选，
        只要读出来是合法 JSON 就行。
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 Postman 集合文件（*.postman_collection.json）", "",
            "所有文件 (*)")
        if not path:
            return
        self.import_postman_file(path)

    def import_postman_file(self, path):
        """从指定路径导入 Postman 集合（不弹选文件框，方便测试和自动化）。"""
        from utils import postman_import as pm
        from utils.confirm import notify

        try:
            text = self._read_json_text_file(path)
            doc = pm.load_postman(text)           # 校验：格式不对抛异常
            tree = pm.build_tree(doc)
        except pm.PostmanFormatError as exc:
            notify(self, "文件格式不正确",
                   "%s\n\n文件：%s" % (exc, path),
                   icon=QMessageBox.Icon.Warning)
            return None
        except (OSError, UnicodeDecodeError) as exc:
            notify(self, "文件打不开",
                   "读取文件失败：%s\n\n文件：%s" % (exc, path),
                   icon=QMessageBox.Icon.Warning)
            return None

        folder_id = self._apply_postman_import(tree)
        self.statusBar().showMessage(
            "已导入 %d 个请求到目录「%s」" % (
                pm.count_requests(tree), repo.get_folder(folder_id)["FolderName"]))
        return folder_id

    def _apply_postman_import(self, tree):
        """建「Postman导入」根目录（每次都新建），按集合层级写进去。"""
        name = repo.unique_folder_name("Postman导入", repo.ROOT)
        folder_id = repo.add_folder(name, repo.ROOT)
        self._create_postman_nodes(folder_id, tree)
        self._reveal_imported_folder(folder_id)
        return folder_id

    def _create_postman_nodes(self, parent_id, nodes):
        """节点树 -> 目录/请求（folder 递归，层级和集合里保持一致）。"""
        for node in nodes:
            if node["kind"] == "folder":
                child_id = repo.add_folder(node["name"], parent_id)
                self._create_postman_nodes(child_id, node["children"])
                continue
            fields = node["fields"]
            pk = repo.add_request(parent_id, fields["name"], fields["method"],
                                  fields["url"])
            repo.update_request(pk, fields)

    # ------------------------------------------------ 导出/导入数据
    #
    # 「导出数据 / 导入数据」是给用户之间传接口用的：A 导出成 JSON
    # 文件发给 B，B 直接导回来（目录层级、请求字段原样保留）。
    # 格式和校验都在 utils/data_transfer.py（纯函数，可单测）。

    def _collect_export_items(self, node):
        """把左侧选中的范围转成导出条目（目录递归）。

        选中请求 -> [请求条目]；选中目录 -> [目录条目（含全部子孙）]。
        没选中返回 []。
        """
        if not node:
            return []
        if node.get("type") == NODE_REQUEST:
            row = repo.get_request(node.get("id"))
            if not row:
                return []
            return [dt.make_request_item(repo.row_to_fields(row))]
        if node.get("type") == NODE_FOLDER:
            folder = next((f for f in repo.list_all_folders()
                           if f["PkId"] == node.get("id")), None)
            if not folder:
                return []
            return [dt.make_folder_item(
                folder["FolderName"], self._collect_folder_children(folder["PkId"]))]
        return []

    def _collect_folder_children(self, folder_id):
        """目录 -> 子条目列表（子目录递归，请求按 row_to_fields 直出）。"""
        items = []
        folders, reqs = repo.folder_children(folder_id)
        for frow in folders:
            items.append(dt.make_folder_item(
                frow["FolderName"],
                self._collect_folder_children(frow["PkId"])))
        for rrow in reqs:
            items.append(dt.make_request_item(repo.row_to_fields(rrow)))
        return items

    def on_export_data(self):
        """「导出 → 导出数据」：把选中范围存成一个 .json 数据文件。"""
        node = self.sidebar.current_node()
        if node is None:
            self._warn_no_selection("请先在左侧选中一个请求或目录")
            return
        items = self._collect_export_items(node)
        if not items:
            self._warn_no_selection("选中的范围内没有可导出的请求")
            return

        if node.get("type") == NODE_FOLDER:
            folder = next((f for f in repo.list_all_folders()
                           if f["PkId"] == node.get("id")), None)
            from utils.markdown_export import safe_filename
            default_name = safe_filename(
                folder["FolderName"] if folder else "数据")
        else:
            from utils.markdown_export import safe_filename
            default_name = safe_filename(items[0]["fields"]["name"])

        import datetime
        path, _ = QFileDialog.getSaveFileName(
            self, "导出数据（HttpTools 数据文件）", default_name + ".json",
            "HttpTools 数据文件 (*.json);;所有文件 (*)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"

        text = dt.serialize(items, exported_at=datetime.datetime.now()
                            .strftime("%Y-%m-%d %H:%M:%S"))
        try:
            # utf-8-sig：Windows 记事本不认无 BOM 的 UTF-8
            with open(path, "w", encoding="utf-8-sig", newline="\n") as fh:
                fh.write(text)
        except OSError as exc:
            self.statusBar().showMessage("导出失败：%s" % exc)
            return
        self.statusBar().showMessage(
            "已导出 %d 个请求到 %s" % (dt.count_requests(items), path))

    def on_import_data(self):
        """「导入 → 导入数据」：选数据文件 -> 校验 -> 新建目录并导入。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 HttpTools 数据文件", "",
            "HttpTools 数据文件 (*.json);;所有文件 (*)")
        if not path:
            return
        self.import_data_file(path)

    def import_data_file(self, path):
        """从指定路径导入数据文件（不弹选文件框，方便测试和自动化）。

        校验失败弹「文件格式不正确」；成功则新建一个「导入数据」目录
        （重名加序号），整个目录树原样放进去，返回新目录 id。
        """
        from utils.confirm import notify
        try:
            text = self._read_json_text_file(path)
            items = dt.parse(text)                # 校验：格式不对抛异常
        except dt.DataFormatError as exc:
            notify(self, "文件格式不正确",
                   "%s\n\n文件：%s" % (exc, path),
                   icon=QMessageBox.Icon.Warning)
            return None
        except (OSError, UnicodeDecodeError) as exc:
            notify(self, "文件打不开",
                   "读取文件失败：%s\n\n文件：%s" % (exc, path),
                   icon=QMessageBox.Icon.Warning)
            return None

        folder_id = self._apply_data_import(items)
        self.statusBar().showMessage(
            "已导入 %d 个请求到目录「%s」" % (
                dt.count_requests(items),
                repo.get_folder(folder_id)["FolderName"]))
        return folder_id

    def _apply_data_import(self, items):
        """新建「导入数据」目录，把条目树原样写进去（子目录递归）。"""
        # 每次都新建：重名加序号（导入数据 / 导入数据 2 …），不覆盖旧目录
        name = repo.unique_folder_name("导入数据", repo.ROOT)
        folder_id = repo.add_folder(name, repo.ROOT)
        self._write_items(folder_id, items)

        # 刷新后展开并选中新目录，让用户直接看到导进来的东西
        self.sidebar.refresh()
        item = self.sidebar._find(folder_id, NODE_FOLDER)
        if item is not None:
            item.setExpanded(True)
        self.sidebar._select(folder_id, NODE_FOLDER)
        self._update_actions()
        return folder_id

    def _write_items(self, parent_id, items):
        """把导出条目写进 parent 目录下（folder 条目递归建子目录）。"""
        for entry in items:
            if entry.get("type") == "folder":
                child_id = repo.add_folder(entry["name"], parent_id)
                self._write_items(child_id, entry.get("children", []))
                continue
            fields = dt.sanitize_fields(entry.get("fields", {}))
            pk = repo.add_request(parent_id, fields.get("name", "新建请求"),
                                  fields.get("method", "GET"),
                                  fields.get("url", ""))
            repo.update_request(pk, fields)

    def on_about(self):
        """打开「关于」页。

        模态对话框：关于页是给用户看的说明，不该同时去操作主窗口。
        """
        from views.about_dialog import AboutDialog
        dlg = AboutDialog(self)
        dlg.exec()

    def open_global_config(self, kind):
        """打开全局 Header / 全局 Cookie 维护窗口。

        ⚠️ **非模态**：这两个窗口是「边用边调」的 —— 用户可能开着窗口
        去发一个请求试试效果，所以不能挡住主界面。

        同一个功能只开一个：重复点只是把它叫到前面。
        """
        from views.global_config_window import GlobalConfigWindow
        win = self._global_windows.get(kind)
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                    return
                win.show()
                return
            except RuntimeError:
                self._global_windows.pop(kind, None)
        win = GlobalConfigWindow(kind, self)
        self._global_windows[kind] = win
        win.show()

    # ------------------------------------------------------------ 环境管理

    _ENV_MANAGE = "__manage__"

    def _refresh_env_combo(self):
        """重建环境下拉框，保留当前选中的环境。"""
        from utils.config_util import AppConfig
        envs = repo.list_environments()
        active = AppConfig.get("active_environment_id") or 0
        if active and not any(e["pk"] == active for e in envs):
            active = 0
            AppConfig.set("active_environment_id", 0)
        combo = self.env_combo
        env_icon = get_icon("folder", 14)
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(env_icon, "选择环境", 0)
            combo.insertSeparator(combo.count())
            for env in envs:
                idx = combo.count()
                combo.addItem(env_icon, env["name"], env["pk"])
                combo.setItemData(
                    idx,
                    "%s（%s）" % (env["name"], env["base_url"] or "未配置默认地址"),
                    Qt.ItemDataRole.ToolTipRole)
            combo.insertSeparator(combo.count())
            combo.addItem(get_icon("settings", 14), "管理环境...",
                          self._ENV_MANAGE)
            # 「管理环境...」只是命令入口：去掉可选中标志，点击后
            # currentIndex / 显示文字都不会变，也不会被当成激活的环境。
            manage_idx = combo.count() - 1
            item = combo.model().item(manage_idx)
            if item is not None:
                item.setFlags(item.flags()
                              & ~Qt.ItemFlag.ItemIsSelectable)
            idx = combo.findData(active, Qt.ItemDataRole.UserRole)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            combo.blockSignals(False)

    def _on_env_popup_clicked(self, index):
        """下拉列表点击：操作项只执行命令，不改变 combo 选中值。"""
        row = index.row() if hasattr(index, "row") else index
        data = self.env_combo.itemData(row, Qt.ItemDataRole.UserRole)
        if data == self._ENV_MANAGE:
            self.env_combo.hidePopup()
            self.open_environment_manager()

    def _on_env_activated(self, index):
        data = self.env_combo.itemData(index, Qt.ItemDataRole.UserRole)
        if data == self._ENV_MANAGE:
            # 兜底：万一经由键盘等途径触发，也只打开窗口、恢复显示
            self.open_environment_manager()
            self._refresh_env_combo()
            return
        if data is None:
            return
        from utils.config_util import AppConfig
        env_id = int(data or 0)
        AppConfig.set("active_environment_id", env_id)
        self._refresh_env_combo()
        env = repo.get_environment(env_id)
        if env:
            hint = "已切换环境：%s（默认地址：%s）" % (
                env["name"], env["base_url"] or "未配置")
        else:
            hint = "不使用环境"
        self.statusBar().showMessage(hint)

    def open_environment_manager(self, select_id=None):
        """打开环境管理窗口（非模态，重复点击只叫到前面）。"""
        from views.environment_manager_window import EnvironmentManagerWindow
        win = self._env_window
        if win is not None:
            try:
                if select_id is not None:
                    win._load_list(select_id=select_id)
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                else:
                    win.show()
                return
            except RuntimeError:
                self._env_window = None
        win = EnvironmentManagerWindow(self)
        self._env_window = win
        win.environments_changed.connect(self._refresh_env_combo)
        if select_id is not None:
            win._load_list(select_id=select_id)
        win.show()

    def open_tool(self, kind):
        """打开工具窗口。同一个工具只开一个，重复点只是把它叫到前面。

        不用局部变量存住窗口对象 —— 那样会被 Python 立刻回收掉，
        窗口一闪就没。存在 `self._tool_windows` 里，既保活又方便
        判断是不是已经开过。
        """
        # import 放函数里：这两个窗口只在用户真点了菜单时才需要，
        # 主界面启动时不必付这个导入代价
        if kind == "json_format":
            from views.tool_json_window import ToolJsonWindow
            cls, title = ToolJsonWindow, "JSON格式化"
        elif kind == "xml_format":
            from views.tool_xml_window import ToolXmlWindow
            cls, title = ToolXmlWindow, "XML格式化"
        elif kind == "html_format":
            from views.tool_html_window import ToolHtmlWindow
            cls, title = ToolHtmlWindow, "HTML格式化"
        elif kind == "url_format":
            from views.tool_uri_window import ToolUriWindow
            cls, title = ToolUriWindow, "URL编码解码"
        elif kind == "base64":
            from views.tool_base64_window import ToolBase64Window
            cls, title = ToolBase64Window, "Base64编码解码"
        elif kind == "base64_image":
            from views.tool_base64_image_window import ToolBase64ImageWindow
            cls, title = ToolBase64ImageWindow, "Base64图片互转"
        elif kind == "unicode":
            from views.tool_unicode_window import ToolUnicodeWindow
            cls, title = ToolUnicodeWindow, "Unicode中文互转"
        elif kind == "utf8_to_cn":
            from views.tool_utf8_to_cn_window import ToolUtf8ToCnWindow
            cls, title = ToolUtf8ToCnWindow, "乱码转中文"
        elif kind == "image_compress":
            from views.tool_imagecompress_window import ToolImageCompressWindow
            cls, title = ToolImageCompressWindow, "图片压缩"
        elif kind == "image_to_ico":
            from views.tool_pngtoico_window import ToolPngToIcoWindow
            cls, title = ToolPngToIcoWindow, "图片转ICO"
        elif kind == "generate_qrcode":
            from views.tool_qrcode_window import ToolQrcodeWindow
            cls, title = ToolQrcodeWindow, "生成二维码"
        elif kind == "string_encrypt":
            from views.tool_text_encrypt_window import ToolTextEncryptWindow
            cls, title = ToolTextEncryptWindow, "字符串加密"
        elif kind == "datetime_convert":
            from views.tool_datetime_window import ToolDatetimeWindow
            cls, title = ToolDatetimeWindow, "日期时间转换"
        elif kind == "generate_password":
            from views.tool_password_window import ToolPasswordWindow
            cls, title = ToolPasswordWindow, "生成随机密码"
        elif kind == "file_format_detect":
            from views.tool_filetype_window import ToolFileTypeWindow
            cls, title = ToolFileTypeWindow, "文件信息检测"
        elif kind == "one_column_sort":
            from views.tool_text_sort_window import ToolTextSortWindow
            cls, title = ToolTextSortWindow, "一列数据排序"
        elif kind == "two_column_compare":
            from views.tool_text_compare_window import ToolTextCompareWindow
            cls, title = ToolTextCompareWindow, "二列数据对比"
        elif kind == "lan_share":
            from views.tool_lan_share_window import LanShareWindow
            cls, title = LanShareWindow, "局域网文件互传"
        elif kind == "jwt":
            from views.tool_jwt_window import ToolJwtWindow
            cls, title = ToolJwtWindow, "JWT生成和解析"
        elif kind == "codereview":
            from views.tool_codereview_window import ToolCodeReviewWindow
            cls, title = ToolCodeReviewWindow, "CodeReview"
        elif kind == "ref_status_codes":
            from views.reference_window import StatusCodeWindow
            cls, title = StatusCodeWindow, "HTTP状态码"
        elif kind == "ref_request_headers":
            from views.reference_window import RequestHeaderWindow
            cls, title = RequestHeaderWindow, "HTTP请求头"
        elif kind == "ref_response_headers":
            from views.reference_window import ResponseHeaderWindow
            cls, title = ResponseHeaderWindow, "HTTP响应头"
        elif kind == "ref_ascii":
            from views.reference_window import AsciiTableWindow
            cls, title = AsciiTableWindow, "ASCII对照表"
        elif kind == "ref_html_xml_escape":
            from views.reference_window import HtmlXmlEscapeWindow
            cls, title = HtmlXmlEscapeWindow, "HTML和XML特殊字符"
        else:
            return
        win = self._tool_windows.get(kind)
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                    return
                win.show()       # 之前被用户关掉了，直接再拉起来
                self.statusBar().showMessage("已打开「%s」" % title)
                return
            except RuntimeError:
                # C++ 对象已经被销毁了（Python 这边的包装还在），
                # 丢开重建
                self._tool_windows.pop(kind, None)
        win = cls()
        self._tool_windows[kind] = win
        win.show()
        self.statusBar().showMessage("已打开「%s」" % title)

    def _forget_tool(self, kind):
        """把某个工具窗口从缓存里摘掉。"""
        self._tool_windows.pop(kind, None)

    def _close_all_tools(self):
        """退出主程序前把工具窗口都关掉。

        QMainWindow 关掉时 QApplication 还会继续跑（工具窗口是独立的
        顶层窗口），不主动关就是「主窗口没了，进程还在」。

        先把缓存摘掉再关：否则 `close()` 触发的 `destroyed` 会回头去改
        正在遍历的字典。
        """
        for kind, win in list(self._tool_windows.items()):
            self._forget_tool(kind)
            try:
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass          # C++ 对象已被销毁
        # 全局配置窗口同理：也是独立的顶层窗口
        for kind, win in list(self._global_windows.items()):
            self._global_windows.pop(kind, None)
            try:
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass
        # 环境管理窗口同样是独立顶层窗口
        env_win, self._env_window = self._env_window, None
        if env_win is not None:
            try:
                env_win.close()
                env_win.deleteLater()
            except RuntimeError:
                pass

    def _connect(self):
        self.sidebar.open_request.connect(self.open_request)
        self.sidebar.status_message.connect(self.statusBar().showMessage)
        self.sidebar.tree_changed.connect(self._update_count)
        self.sidebar.selection_changed.connect(self._update_actions)
        # 请求被删（含删目录的级联）时关掉对应标签页
        self.sidebar.requests_deleted.connect(self.close_tabs_for)

    def close_tabs_for(self, request_ids):
        """关闭指定请求的标签页。

        直接移除而不走 on_tab_close：那里的「未保存修改」确认框在这里
        没有意义 —— 请求都已经从库里删了，改动无处可存。
        """
        if not request_ids:
            return
        ids = set(request_ids)
        for pk in list(ids):
            tab = self._tabs.pop(pk, None)
            if tab is None:
                continue
            idx = self.tabs.indexOf(tab)
            if idx >= 0:
                self.tabs.removeTab(idx)
            tab.prepare_for_removal()
            tab.deleteLater()
        self._update_empty()

    def _apply_style(self):
        """挂全局样式表。

        勾选框选中态要显示一张对勾图，而 QSS 的 `image:` 段不支持
        表达式，只能把真实路径拼进字符串 —— 所以整段样式是
        「模板 + 替换」而不是纯常量。

        ⚠️ **紧凑的图标文字间距靠 QProxyStyle，不靠 QSS** ——
        Qt 在画「图标 + 文字」按钮时按 `PM_ToolBarItemSpacing`
        排版，QSS 改不了它，只能换 style 的 pixelMetric。
        """
        apply_tight_toolbar_style(QApplication.instance())
        self.setStyleSheet(self._build_qss())

    @staticmethod
    def _build_qss():
        # 拿不到可写目录时 tick 是空串，此时整段 `image:url(...)`
        # 规则都去掉 —— 留个空 url() Qt 会告警，勾框退化成纯色块
        tick = icon_util.tick_path(16)
        checked_img = ("image:url(%s);" % tick) if tick else ""
        qss = """
            QMainWindow, QWidget { background:#FFFFFF; color:#1F2430; }
            QToolBar { background:#F5F7FA; border:none;
                       border-bottom:1px solid #E3E8EF; padding:4px 5px; spacing:1px; }
            /* 工具栏紧凑化：11 个「图标+文字」按钮排在一起，
               内边距收到 3px（原来 6px）+ 元素间距 1px（原来 2px）。
               图标到文字那 7px 空隙由 TightToolButtonStyle 处理
               （QSS 改不了，见那个类）。
               实测总宽 1393 → 1311px，看着明显紧凑了。 */
            QToolBar QToolButton { padding:4px 3px; border-radius:4px; }
            QToolBar QToolButton:hover { background:#E8EDF5; }
            QToolBar QToolButton:pressed { background:#D8E1EE; }
            /* 禁用态最后覆盖，否则 hover 规则会把禁用按钮点亮 */
            QToolBar QToolButton:disabled { background:transparent; color:#B4BCC8; }
            /* 分组之间的竖线。
               ⚠️ **QToolBar 的 separator 不写样式就是一条几乎看不见的缝** ——
               addSeparator() 加的默认样式太淡，分组感完全没出来。
               高度只到按钮那么高（margin 上下 4px），不撑满工具栏，
               免得像一条从顶通到底的栅栏。 */
            QToolBar::separator {
                background:#D3DAE5; width:1px; margin:4px 4px;
            }
            QToolBar::separator:hover { background:#5B8DEF; }
            /* 右侧环境下拉框：颜色全部取自 theme._PALETTE，切主题时自动换色 */
            QToolBar QComboBox#envCombo {
                background:#FFFFFF; color:#1F2430;
                border:1px solid #D8DEE7; border-radius:6px;
                padding:4px 8px; min-width:152px;
            }
            QToolBar QComboBox#envCombo:hover {
                background:#F5F7FA; border-color:#C3CEDD;
            }
            QToolBar QComboBox#envCombo:focus { border-color:#5B8DEF; }
            QToolBar QComboBox#envCombo::drop-down {
                border:none; width:24px;
            }
            QToolBar QComboBox#envCombo::down-arrow {
                image:none; width:0px; height:0px;
                border-left:5px solid transparent;
                border-right:5px solid transparent;
                border-top:6px solid #5A6478;
                margin-right:8px;
            }
            QToolBar QComboBox#envCombo QAbstractItemView {
                background:#FFFFFF; color:#1F2430;
                border:1px solid #D8DEE7; border-radius:6px;
                padding:5px 4px; outline:0;
                selection-background-color:#D6E4FF; selection-color:#1F2430;
            }
            QToolBar QComboBox#envCombo QAbstractItemView::item {
                min-height:28px; padding:4px 8px;
                margin:1px 4px; border-radius:4px;
            }
            QToolBar QComboBox#envCombo QAbstractItemView::item:hover {
                background:#EDF1F8;
            }
            QToolBar QComboBox#envCombo QAbstractItemView::item:selected {
                background:#D6E4FF; color:#1F2430;
            }
            /* 「工具」下拉的小箭头是 Qt 自动画的，没有开关能关，只能用
               样式表抹掉。留着的话按钮右边多一个三角，跟旁边纯图标的
               按钮一比宽度就显出不对齐。 */
            QToolBar QToolButton::menu-indicator { image:none; width:0px; }
            QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {
                border:1px solid #D8DEE7; border-radius:4px; padding:4px 6px;
                background:#FFFFFF; selection-background-color:#5B8DEF;
                selection-color:#FFFFFF;
            }
            QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
                border-color:#5B8DEF;
            }
            QTabWidget::pane { border:1px solid #E3E8EF; background:#FFFFFF; }
            QTabBar::tab { background:#EEF1F6; color:#5A6478;
                           /* 左右 14 -> 9：方法徽标变小后，标签里外都收紧一点，
                              同样的宽度能多显示两个字的名字 */
                           padding:7px 9px; border:1px solid #E3E8EF;
                           border-bottom:none;
                           border-top-left-radius:4px; border-top-right-radius:4px;
                           margin-right:2px; }
            /* 与树同理：hover 只在未选中时生效，选中项悬停保持选中色。
               同样不能加 :inactive（会让整条 QTabBar 全被染色）。 */
            QTabBar::tab:hover:!selected { background:#E4EAF3; }
            QTabBar::tab:selected,
            QTabBar::tab:selected:hover,
            QTabBar::tab:selected:active {
                background:#FFFFFF; color:#1F2430; font-weight:bold;
            }
            QTabBar::close-button { subcontrol-position:right; }
            QTreeWidget { border:none; background:#FBFCFE;
                          alternate-background-color:#F5F7FA;
                          /* 去掉 Windows 原生样式在选中项文字外画的焦点框，
                             选中态本身有蓝底高亮，焦点框纯属多余 */
                          outline:0; }
            QTreeWidget::item { padding:4px 2px; border-radius:3px; }
            /* 关键：hover 用 :!selected 限定只在「未选中」时生效。
               原来写成 QTreeWidget::item:hover，Qt 样式表里同优先级伪状态
               后写者胜，于是选中项一被悬停就叠上层浅色底，蓝底被盖成
               浅底白字，看不清选中的是哪一项。 */
            QTreeWidget::item:hover:!selected { background:#EDF1F8; }
            /* selected 显式列出 hover/active 组合，保证选中项在鼠标悬停、
               按下时都不变色。
               注意：这里绝不能加 :inactive —— Qt 6 的 QSS 一旦在
               :selected 组合里出现 :inactive，解析会降级成全匹配，
               结果是整棵树所有项都被画成选中蓝（实测确认）。
               窗口失焦时的淡化交给 QPalette 的 Highlight 色控制。 */
            QTreeWidget::item:selected,
            QTreeWidget::item:selected:hover,
            QTreeWidget::item:selected:active,
            QTreeWidget::item:selected:!hover {
                /* 选中底 #D6E4FF：与「保存/移动」目录选择弹窗的
                   选中色保持一致（2026-12 用户定），浅蓝底配深色字。
                   深色主题的替换色在 theme._PALETTE 里有登记；
                   自绘的请求名颜色同步在 theme.item_text_selected。 */
                background:#D6E4FF; color:#1F2430;
            }
            QHeaderView::section { background:#F5F7FA; color:#5A6478;
                                   padding:5px; border:none;
                                   border-bottom:1px solid #E3E8EF; }
            QStatusBar { background:#F5F7FA; color:#5A6478;
                         border-top:1px solid #E3E8EF; }
            QSplitter::handle { background:#E3E8EF; }
            QSplitter::handle:hover { background:#5B8DEF; }
            /* 勾选框/单选框不写就是 Qt 原生外观，深色底上会变成
               「黑框白心」，像一块脏斑。指针样式化。
               #E7EBF1 是浅色底的指示器边框，hover 用主色。 */
            QCheckBox, QRadioButton {{ spacing:6px; }}
            QCheckBox::indicator, QRadioButton::indicator {
                width:14px; height:14px;
                border:1px solid #C9D2E0; background:#FFFFFF;
            }
            QCheckBox::indicator { border-radius:3px; }
            QRadioButton::indicator { border-radius:8px; }
            QCheckBox::indicator:hover, QRadioButton::indicator:hover {
                border-color:#5B8DEF; }
            QCheckBox::indicator:checked { background:#5B8DEF;
                                          border-color:#5B8DEF;
                                          /* 纯色块看不出勾没勾，得有对勾图 */
                                          %s }
            QRadioButton::indicator:checked {
                background:#FFFFFF; border:5px solid #5B8DEF; }
            /* 滚动条：默认那套在深色底上几乎看不见 */
            QScrollBar:vertical { background:transparent; width:10px;
                                  margin:0; }
            QScrollBar::handle:vertical { background:#C3CEDD;
                                          min-height:28px; border-radius:5px; }
            QScrollBar::handle:vertical:hover { background:#9FB6D9; }
            QScrollBar:horizontal { background:transparent; height:10px;
                                    margin:0; }
            QScrollBar::handle:horizontal { background:#C3CEDD;
                                            min-width:28px; border-radius:5px; }
            QScrollBar::handle:horizontal:hover { background:#9FB6D9; }
            QScrollBar::add-line, QScrollBar::sub-line {
                height:0; width:0; background:none; border:none; }
            QScrollBar::add-page, QScrollBar::sub-page { background:none; }
        """
        return qss % checked_img

    # ------------------------------------------------------------ 标签页

    def open_request(self, pk):
        if pk in self._tabs:
            idx = self.tabs.indexOf(self._tabs[pk])
            self.tabs.setCurrentIndex(idx)
            return
        row = repo.get_request(pk)
        if not row:
            self.statusBar().showMessage("请求不存在（可能已被删除）")
            return
        tab = RequestTab(pk)
        self._register_tab(tab)
        self.sidebar._select(pk, NODE_REQUEST)

    def _register_tab(self, tab):
        """把一个 RequestTab 接上信号、放进标签区并置为当前页。

        open_request（打开库里已有的请求）和历史请求双击回填
        （开一个未保存的新请求）共用这套接线。
        """
        tab.status_message.connect(self.statusBar().showMessage)
        tab.dirty_changed.connect(lambda t=tab: self._on_tab_dirty(t))
        tab.request_saved.connect(lambda new_id, t=tab: self._on_new_saved(t, new_id))
        # 请求页内的「保存」按钮：和工具栏/Ctrl+S 走同一个同步逻辑
        tab.save_clicked.connect(lambda t=tab: self._on_tab_save_clicked(t))
        # 「另存为」已经把请求另存到用户所选的目录：刷新列表并单独开一个标签页
        tab.save_as_clicked.connect(
            lambda new_id, t=tab: self._on_tab_save_as(new_id))
        # 未保存请求首次落库前要问「存到哪个目录」（默认根目录）；
        # 「另存为」也要问（去处由用户当场指定）。都 ⚠️ 用 lambda 包一层
        # 而不是直接绑定方法：保存时再取，测试/别处替换它们才能即时生效
        tab.ask_folder = lambda: self._ask_save_folder()
        tab.ask_save_as_folder = lambda: self._ask_save_as_folder()
        idx = self.tabs.addTab(tab, get_method_label_icon(tab.method_combo.currentText(), "tab"),
                               tab.tab_title())
        # 方法变了标签图标要跟着换（GET 的图标不该挂在 POST 的标签上）
        tab.method_combo.currentTextChanged.connect(
            lambda _m, t=tab: self._refresh_tab_icon(t))
        self._sync_tab_key(tab)
        if self.tabs.widget(0) is self.empty_page:
            self.tabs.removeTab(0)
        self.tabs.setCurrentIndex(idx)
        self._update_empty()
        return idx

    # ------------------------------------------------- 未保存标签页的登记键
    #
    # _tabs 的键：已保存请求 = request_id；未保存的新请求 = 负数临时键。
    # 之所以不统一用 request_id，是因为未保存的 request_id 恒为 0，
    # 同时开两个未保存请求会互相覆盖（关掉一个另一个就找不到了）。

    def _tab_key(self, tab):
        return getattr(tab, "_registry_key", tab.request_id)

    def _sync_tab_key(self, tab):
        """把 tab 的登记键对齐成当前 request_id（未保存时保留临时键）。

        保存成功后 request_id 从 0 变成真实 id，这里把旧键摘掉、登记新键，
        并顺手清理可能存在的悬空映射（同一个 tab 只允许有一个键）。
        """
        key = tab.request_id
        if not key:
            key = self._tab_key(tab)
            if not key:
                self._temp_seq += 1
                key = -self._temp_seq
        for k, t in list(self._tabs.items()):
            if t is tab and k != key:
                self._tabs.pop(k, None)
        self._tabs[key] = tab
        tab._registry_key = key
        return key

    def _on_new_saved(self, tab, new_id):
        """新建请求首次保存后，把登记键从临时键迁到真实 id。"""
        self._sync_tab_key(tab)
        self._refresh_tab_title(new_id)

    def _on_tab_dirty(self, tab):
        """标签标题跟着 tab 自己的 request_id 走（可能是刚认领的新 id）。"""
        self._refresh_tab_title(self._tab_key(tab))

    def _on_tab_save_clicked(self, tab):
        """请求页「保存」按钮按下后：和 Ctrl+S 走同一套 UI 同步。

        tab.on_save 已执行完（按钮那边先调 on_save 再发信号），
        这里只需把映射关系和左侧列表对齐。

        新建的 tab 原来挂在临时键下，保存后 request_id 变成真实 id，
        这里把旧键摘掉、登记新键（`_sync_tab_key` 是幂等的：`request_saved`
        信号里的 `_on_new_saved` 已经迁过一次也不会有二号映射）。
        """
        self._sync_tab_key(tab)
        # 名字/图标/左侧树/计数都在 save_tab 里统一同步
        self.save_tab(tab, already_saved=True)

    def _on_tab_save_as(self, new_id):
        """「另存为」建好新请求后：刷新左侧列表并把它开成新标签页。

        原标签页保持原样（内容和 request_id 都不变），副本是另一条记录。
        """
        self.sidebar.refresh(clear_selection=False, collapse_all=False)
        self._update_count()
        self.open_request(new_id)

    def on_tab_close(self, index, ask_dirty=True):
        """关闭第 index 个标签。

        `ask_dirty=False` 供批量关闭用 —— 那边已经统一问过一次了，
        再逐个弹框会把用户烦死（关 10 个弹 10 次）。
        """
        tab = self.tabs.widget(index)
        if tab is self.empty_page:
            return
        if tab is None or not isinstance(tab, RequestTab):
            return
        if ask_dirty and tab.dirty:
            from utils.confirm import ask
            ok, _ = ask(
                self, "未保存的修改",
                "「%s」有未保存的修改，关闭会丢失。仍然关闭吗？" % tab.display_name(),
                ok_text="仍然关闭", cancel_text="取消")
            if not ok:
                return
        tab.prepare_for_removal()
        self._tabs.pop(self._tab_key(tab), None)
        self.tabs.removeTab(index)
        tab.deleteLater()
        self._update_empty()

    def current_tab(self):
        w = self.tabs.currentWidget()
        return w if isinstance(w, RequestTab) else None

    # ---------------------------------------------------- 标签页批量关闭

    def on_tab_context(self, index, pos):
        """在标签栏上右键：弹「复制请求 + 关闭类操作」菜单。

        菜单项能不能点由 `availability()` 决定 —— 比如当前标签在最左
        就没有「关闭左边」，只剩一个标签时「关闭其它/全部」也没意义。
        """
        indexes = self._real_tab_indexes()
        if index not in indexes:
            return
        pos_in_list = indexes.index(index)      # index 是含空状态页的下标
        menu = self._build_tab_menu(index, pos_in_list)
        menu.exec(self.tab_bar.mapToGlobal(pos))

    def _build_tab_menu(self, index, pos_in_list):
        """构造标签右键菜单：「复制请求」在最上面，下面一组关闭操作。

        抽出来是为了测试能不 exec() 直接检查菜单结构。
        """
        tab = self.tabs.widget(index)
        total = len(self._real_tab_indexes())
        menu = build_menu(availability(pos_in_list, total),
                          lambda action: self.close_tabs(action, pos_in_list))
        act_copy = QAction(get_icon("link_copy", 14), ACT_COPY_TAB, menu)
        # 未保存的标签页也能复制：内容直接取自界面，不必先落库
        act_copy.setToolTip("复制为新请求（保存时选择目录）")
        act_copy.triggered.connect(
            lambda _checked=False, t=tab: self.duplicate_tab_request(t))
        # ⚠️ insertSeparator(before) / insertAction(before) 都是插在
        # **参数动作之前**：先把 act_copy 插到最前，再把分隔线插到
        # 「原第一个动作」之前 —— 顺序才是 [复制请求, 分隔线, 关闭组]。
        first_close = menu.actions()[0]
        menu.insertAction(first_close, act_copy)
        menu.insertSeparator(first_close)
        return menu

    def duplicate_tab_request(self, source):
        """标签页右键「复制请求」：开一个**未保存**的副本标签页。

        和左栏右键「创建副本」不同 —— 那个入口能确定目录，直接落库；
        标签页上没有目录上下文，所以只把内容复制进一个新的未保存
        标签页，用户保存时再选目录（默认根目录）。

        `source` 可以是 RequestTab（界面上的当前内容，未保存的也能复制），
        也可以是已保存请求的 id（老调用点）。
        """
        fields = self._fields_for_copy(source)
        if fields is None:
            self.statusBar().showMessage("请求不存在（可能已被删除）")
            return
        tab = RequestTab(0)
        tab.apply_fields(fields)
        # 内容已经在界面上了但还没落库，关掉前该提醒一句
        tab.dirty = True
        self._register_tab(tab)
        self.statusBar().showMessage("已复制为新请求（保存时选择目录，默认根目录）")

    @staticmethod
    def _fields_for_copy(source):
        """取出可用于副本的字段字典；源不存在时返回 None。"""
        if isinstance(source, RequestTab):
            fields = source.collect_fields()
            base = fields.get("name") or "新建请求"
            folder_id = repo.ROOT
        else:
            row = repo.get_request(source)
            if not row:
                return None
            fields = repo.row_to_fields(row)
            base = row.get("Name") or "新建请求"
            folder_id = row.get("FolderId") or repo.ROOT
        # 名字照旧加「(复制)」；目标目录还没定，先按源目录判重名
        fields["name"] = repo.unique_copy_name(base, folder_id, "(复制)")
        return fields

    def _real_tab_indexes(self):
        """真正装着请求的标签下标（跳过第 0 个空状态页）。

        空状态页只在没有任何请求时占着第 0 位；一旦开过请求它就被替换
        掉了，但 `_update_empty` 里是按需增删的，所以这里每次现算。
        """
        out = []
        for i in range(self.tabs.count()):
            if isinstance(self.tabs.widget(i), RequestTab):
                out.append(i)
        return out

    def close_tabs(self, action, pos):
        """按菜单项批量关闭标签。

        ⚠️ **必须从后往前关**：removeTab 会让后面的下标全部前移，
        正序关闭会漏关/关错。所以先把要关的下标一次性算好存下来，
        再倒着遍历。
        """
        indexes = self._real_tab_indexes()
        positions = targets_for(action, pos, len(indexes))
        if not positions:
            return
        tabs = [self.tabs.widget(indexes[p]) for p in positions]
        dirty = [t.display_name() for t in tabs if t.dirty]
        if dirty and not self._confirm_close_many(dirty):
            return
        for i in sorted(positions, reverse=True):
            # ask_dirty=False：上面已经统一问过了
            self.on_tab_close(indexes[i], ask_dirty=False)

    def _confirm_close_many(self, names):
        """批量关闭时的统一确认框（dirty 为空时不弹）。"""
        from utils.confirm import ask
        if len(names) == 1:
            text = "「%s」有未保存的修改，关闭会丢失。仍然关闭吗？" % names[0]
            ok_text = "仍然关闭"
        else:
            text = ("下面 %d 个请求有未保存的修改，关闭会丢失：\n%s\n\n"
                    "仍然全部关闭吗？"
                    % (len(names), "\n".join("· " + n for n in names[:8])
                       + ("\n……等 %d 个" % len(names) if len(names) > 8
                          else "")))
            ok_text = "全部关闭"
        ok, _ = ask(self, "未保存的修改", text, ok_text=ok_text,
                    cancel_text="取消")
        return ok

    def _update_actions(self, _node=None):
        """按左侧选中情况调整工具栏「导出」的提示文案。

        ⚠️ **按钮永远保持可点**（图标一直是正常颜色），不给什么就导不出
        什么的原因，点下去弹个提示说清楚 —— 早先的做法是直接置灰：
        按钮一灰用户不知道它是干什么的，工具提示还得刻意去悬停才看得到，
        而「图标变灰」在用户眼里更像是「这个功能坏了」。

        具体能不能导由 `on_export` 判断并弹提示。
        """
        node = self.sidebar.current_node()
        if node is None:
            self._set_export_tooltip(
                "把请求导出为 Markdown 接口文档\n"
                "请先在左侧选中一个请求或目录")
            return
        if node.get("type") == NODE_REQUEST:
            self._set_export_tooltip(
                "把当前请求导出为 Markdown 接口文档")
            return
        if node.get("type") == NODE_FOLDER:
            ids = self.sidebar.requests_under_node(node)
            if ids:
                self._set_export_tooltip(
                    "把该目录下 %d 个请求导出为 Markdown 接口文档" % len(ids))
            else:
                self._set_export_tooltip(
                    "把该目录导出为 Markdown 接口文档\n"
                    "该目录下目前没有请求")
            return
        self._set_export_tooltip(
            "把请求导出为 Markdown 接口文档\n请先在左侧选中一个请求或目录")

    # ------------------------------------------------------------ 导出

    def _warn_no_selection(self, text):
        """导出前发现没有可导内容时的提示。

        ⚠️ **弹窗而不是状态栏**：状态栏那行字几秒就被下一个消息顶掉了，
        用户不一定看见，下次还会以为按钮坏了。导出是个主动动作，
        反馈就该明确到必须被看见。
        """
        from utils.confirm import notify
        notify(self, "无法导出", text, ok_text="知道了")
        self.statusBar().showMessage(text)

    def on_export(self):
        """把选中范围导成一个 Markdown 接口文档。

        选中请求 -> 导它自己；选中目录 -> 导该目录（含子目录）下所有请求。
        多个请求拼成一篇，章节序号连续。
        """
        from PySide6.QtWidgets import QFileDialog
        from utils import markdown_export as md

        node = self.sidebar.current_node()
        if node is None:
            self._warn_no_selection("请先在左侧选中一个请求或目录")
            return
        ids = self.sidebar.requests_under_node(node)
        if not ids:
            if node.get("type") == NODE_FOLDER:
                self._warn_no_selection("选中的目录下没有请求，没有可导出的内容")
            else:
                self._warn_no_selection("请先在左侧选中一个请求或目录")
            return

        rows = [repo.get_request(pk) for pk in ids]
        rows = [r for r in rows if r]
        if not rows:
            self._warn_no_selection("选中的范围内没有可导出的请求")
            return
        fields_list = []
        dirty_count = 0
        for row in rows:
            pk = row["PkId"]
            tab = self._tabs.get(pk)
            if tab is not None and tab.dirty:
                # 已打开且有未保存修改的标签页：导界面上看到的这份内容，
                # 否则导出的文档和眼前的界面对不上，很费解。
                fields_list.append(tab.collect_fields())
                dirty_count += 1
            else:
                fields_list.append(repo.row_to_fields(row))

        if node.get("type") == NODE_REQUEST:
            default_name = md.safe_filename(fields_list[0].get("name"))
        else:
            folder = next((f for f in repo.list_all_folders()
                           if f["PkId"] == node.get("id")), None)
            default_name = md.safe_filename(
                folder["FolderName"] if folder else "接口文档")

        path, _ = QFileDialog.getSaveFileName(
            self, "导出 Markdown 接口文档", default_name + ".md",
            "Markdown 文件 (*.md);;所有文件 (*)")
        if not path:
            return
        if not path.lower().endswith(".md"):
            path += ".md"

        content = md.render_document(fields_list)
        try:
            # utf-8-sig：Windows 上记事本不认无 BOM 的 UTF-8，中文会变乱码
            with open(path, "w", encoding="utf-8-sig", newline="\n") as fh:
                fh.write(content)
        except OSError as exc:
            self.statusBar().showMessage("导出失败：%s" % exc)
            return
        msg = "已导出 %d 个请求到 %s" % (len(fields_list), path)
        if dirty_count:
            # 用了界面上的未保存内容，得说清楚，否则用户以为已经存库了
            msg += "（含 %d 个未保存修改的界面内容）" % dirty_count
        self.statusBar().showMessage(msg)

    def _refresh_tab_title(self, pk):
        tab = self._tabs.get(pk)
        if tab is None:
            return
        idx = self.tabs.indexOf(tab)
        if idx >= 0:
            self.tabs.setTabText(idx, tab.tab_title())
            self._refresh_tab_icon(tab)

    def _refresh_tab_icon(self, tab):
        """标签图标跟着请求的 HTTP 方法走（彩色方法名文字，不是图片）。"""
        if tab is None:
            return
        idx = self.tabs.indexOf(tab)
        if idx >= 0:
            self.tabs.setTabIcon(
                idx, get_method_label_icon(tab.method_combo.currentText(), "tab"))

    def _update_empty(self):
        has_real = any(isinstance(self.tabs.widget(i), RequestTab)
                       for i in range(self.tabs.count()))
        if has_real:
            if self.tabs.widget(0) is self.empty_page:
                self.tabs.removeTab(0)
        else:
            if self.tabs.count() == 0 or self.tabs.widget(0) is not self.empty_page:
                self.tabs.addTab(self.empty_page, "")
        # 标签条**永远显示**：右端的「+」（新建请求）不能跟着标签一起消失。
        # 只剩占位页时把空标题的占位 tab 从标签条里藏起来（setTabVisible
        # 只藏条上这一格，占位页本身照常显示）—— 标签条上就只剩一个 +。
        bar = self.tabs.tabBar()
        bar.setVisible(True)
        if not has_real and self.tabs.widget(0) is self.empty_page:
            bar.setTabVisible(0, False)

    # ------------------------------------------------------------ 动作

    def on_new_request(self):
        """工具栏「新建请求」/ 标签条「+」/ Ctrl+N：只开一个**未保存**标签页。

        这些入口没有目录上下文（左边恰好选着某个目录，并不代表这次
        就想建在那儿），所以不落库；用户点保存时才弹窗选目录，
        默认根目录。

        能确定目录的入口在左栏右键菜单里（「新建请求」「新建请求到同
        目录」「创建副本」、空白处新建），那几个仍然直接建到对应目录。
        """
        tab = RequestTab(0)
        self._register_tab(tab)
        self.statusBar().showMessage("已新建请求（保存时选择目录，默认根目录）")

    def _ask_save_folder(self, title="选择保存目录", hint=""):
        """未保存请求首次保存：弹窗选目录，默认根目录。取消返回 None。"""
        from views.folder_choice import choose_folder
        if not hint:
            hint = "这个请求还没有保存到数据库，请选择要保存到哪个目录："
        return choose_folder(self, title, hint)

    def _ask_save_as_folder(self):
        """「另存为」的目录选择：去处由用户当场指定，取消返回 None。"""
        from views.folder_choice import choose_folder
        return choose_folder(
            self, "另存为到目录",
            "请选择把当前请求另存到哪个目录（原请求保持不变）：")

    def on_new_folder(self):
        self.sidebar._new_folder(self.sidebar._target_folder_id())

    def on_save_current(self):
        tab = self.current_tab()
        if tab is None:
            self.statusBar().showMessage("没有打开的请求")
            return
        self.save_tab(tab)

    def save_tab(self, tab, already_saved=False):
        """保存指定标签页，并同步左侧列表里的名字/图标。

        请求页里的「保存」按钮原来直连 tab.on_save，保存后不通知本窗口，
        于是左侧树的名字不更新；现在两处入口都走这里。
        """
        new_id = tab.request_id if already_saved else tab.on_save()
        if not new_id:
            # 用户在选择保存目录时取消了，或校验没通过：什么都不用同步
            return
        self._sync_tab_key(tab)
        # 先把标签标题刷新掉（名字可能刚改过）
        self._refresh_tab_title(new_id)
        self.sidebar.refresh(clear_selection=False, collapse_all=False)
        self.sidebar._select(new_id, NODE_REQUEST)
        self._update_count()

    def on_send_current(self):
        tab = self.current_tab()
        if tab is None:
            self.statusBar().showMessage("没有打开的请求")
            return
        tab.on_send()

    # ------------------------------------------------------------ 历史请求

    def on_history(self):
        """工具栏「历史请求」：打开发送历史页面。

        非模态：开着也能继续在主界面发请求。只开一个实例，重复点只是
        把它叫到前面（和工具窗口同款策略，顺便防 GC）。
        """
        from views.history_dialog import HistoryDialog

        dlg = self._history_dialog
        if dlg is not None:
            try:
                dlg.refresh()
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
                return
            except RuntimeError:
                # C++ 对象已销毁，重建
                self._history_dialog = None
        dlg = HistoryDialog(self)
        dlg.open_requested.connect(self._open_history_request)
        self._history_dialog = dlg
        dlg.show()
        self.statusBar().showMessage("已打开历史请求")

    def _open_history_request(self, fields):
        """双击历史条目：关掉历史页，开一个**未保存**的新请求。

        内容原样填进请求页但**不写库** —— 用户不保存，关掉就没了；
        保存时弹窗选目录（默认根目录），和工具栏新建同一条路径。
        """
        if self._history_dialog is not None:
            self._history_dialog.close()
        tab = RequestTab(0)
        tab.apply_fields(fields)
        self._register_tab(tab)
        self.sidebar.refresh(clear_selection=False, collapse_all=False)
        self.statusBar().showMessage(
            "已从历史新建未保存请求（保存后才会保留）")

    def on_refresh(self):
        """刷新：把左边目录/请求、右边标签页、工具栏计数全部重来一遍。

        刷完不选中任何节点、所有目录收缩（由 Sidebar.on_refresh 保证），
        已经打开的标签页按库里的最新内容重新加载。
        """
        self.sidebar.on_refresh()

        for tab in list(self._tabs.values()):
            if not tab.request_id:
                # 未保存的新请求：库里本来就没有，刷新不该把它关掉
                continue
            if repo.get_request(tab.request_id):
                if tab.dirty:
                    # 有未保存改动时刷新不能拿库里的旧内容把界面覆盖掉
                    continue
                tab.load_from_db(tab.request_id)
            else:
                # 库里的记录已经没了，标签页留着也没意义
                idx = self.tabs.indexOf(tab)
                self._tabs.pop(self._tab_key(tab), None)
                if idx >= 0:
                    self.tabs.removeTab(idx)
                tab.prepare_for_removal()
                tab.deleteLater()

        self._update_count()
        self._update_empty()
        self._update_actions()
        self._refresh_env_combo()
        self.statusBar().showMessage("已刷新")

    def _set_all_expanded(self, state):
        for i in range(self.sidebar.tree.topLevelItemCount()):
            top = self.sidebar.tree.topLevelItem(i)
            if state:
                self.sidebar._expand_all(top)
            else:
                # 递归折叠：只折顶级的话子目录的展开标记还在，
                # 用户再点开顶级目录时里面的子目录会全部弹回来
                self.sidebar._collapse_all(top)
        self.statusBar().showMessage("已全部展开" if state else "已全部折叠")

    # ------------------------------------------------------------ 设置 / 托盘

    def on_settings(self):
        dlg = SettingsDialog(self)
        dlg.setObjectName("settingsDlg")   # 靠它找到对话框来一起重刷主题
        dlg.changed.connect(self._on_close_action_changed)
        dlg.confirm_changed.connect(self._on_confirm_changed)
        dlg.theme_changed.connect(self._on_theme_changed)
        dlg.exec()
        # 对话框关掉了，主窗口露出来，补刷它的主题（点主题时为了
        # 不卡顿只刷了对话框）
        self._refresh_theme_after_settings()

    def _on_theme_changed(self, value):
        """切换主题并**立刻全量生效**（不等关掉设置对话框）。

        分两步，顺序有讲究：

        1. 先刷设置对话框 —— 它是用户此刻正看着的窗口，只有几十个控件
           （~20ms），刷完立刻 `repaint()`，用户点下去的瞬间就能看到卡片
           和对话框底色变了；
        2. 再刷其余所有窗口，包括被这个模态框挡住的主窗口和开着的工具
           窗口。主窗口自己挂的那份全局 QSS 要给上千个后代重算样式
           （实测 200~300ms），放在第 2 步就不会挡住第 1 步的即时反馈。

        `include_covered=True` 是关键：默认逻辑会跳过「被模态框挡住」的
        窗口（省时间），但设置页里切主题必须让主窗口跟着变 —— 用户关掉
        对话框的下一眼就是它。
        """
        app = QApplication.instance()
        dlg = self.findChild(QDialog, "settingsDlg")
        if dlg is not None:
            theme.apply(app, value, [dlg])
            dlg.refresh_theme()      # 卡片/头尾底色是自绘的，样式表刷不到
            dlg.repaint()            # 先把对话框画出来，别等主窗口刷完
        rest = [w for w in (app.topLevelWidgets() if app else [])
                if w is not dlg]
        if rest:
            theme.apply(app, value, rest, include_covered=True)
        labels = dict(theme.THEME_ITEMS)
        self.statusBar().showMessage("主题已切换为：%s"
                                     % labels.get(value, value))

    def _refresh_theme_after_settings(self):
        """设置对话框关掉后，把主窗口的主题补上。

        前面为了不卡顿，只刷了对话框（主窗口被模态框完全挡住，
        刷它没意义）。对话框一关主窗口就露出来了，得马上补刷，
        否则用户会看到「设置里选了夜间，关掉后主窗口还是浅色」。
        """
        theme.apply(QApplication.instance(), theme.current_mode(), [self])
        self._sync_min_width()          # 主题换了按钮宽度可能变，重算最小宽度

    def apply_theme_at_startup(self):
        """启动时按上次的设置上色。"""
        return theme.load_saved()

    def _on_close_action_changed(self, value):
        self._sync_tray(value == CLOSE_TRAY)
        self.statusBar().showMessage(
            "关闭窗口方式已改为：%s"
            % ("最小化到托盘" if value == CLOSE_TRAY else "直接退出"))

    def _on_confirm_changed(self, enabled):
        self.statusBar().showMessage(
            "退出前确认已%s" % ("开启" if enabled else "关闭"))

    def _sync_tray(self, enabled):
        """按设置创建 / 销毁托盘图标。

        只有选了「最小化到托盘」才有托盘图标 —— 直接退出模式留个图标在
        托盘里反而让人以为程序还在后台跑。
        """
        if not enabled:
            self._destroy_tray()
            self._set_quit_on_last_closed(True)
            return

        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.statusBar().showMessage("当前系统没有可用的托盘区，关闭窗口将直接退出")
            return

        self._set_quit_on_last_closed(False)
        if self._tray is not None:
            self._tray.show()
            return

        tray = QSystemTrayIcon(get_logo_icon(), self)
        tray.setToolTip("HttpTools — HTTP 请求工具")
        menu = QMenu(self)
        act_open = menu.addAction("打开主窗口")
        # 必须用 lambda 包一层：triggered 会把 checked(False) 当第一个参数
        # 塞进槽里，正好把 show_from_tray 的 maximized 默认值顶成 False。
        act_open.triggered.connect(lambda *_: self.show_from_tray())
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self.quit_app)
        tray.setContextMenu(menu)
        # 左键单击/双击也直接把窗口叫回来，比只认右键菜单顺手
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    @staticmethod
    def _set_quit_on_last_closed(flag):
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(flag)

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_from_tray()

    def show_from_tray(self, maximized=True):
        """从托盘把窗口叫回来。

        默认最大化：用户是从托盘点「打开主窗口」回来的，多半是要接着干活，
        开成上次那个尺寸容易让人以为窗口没出来。想按原尺寸显示就传 False。
        """
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        if maximized:
            self.showMaximized()
        else:
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def activate_from_second_instance(self):
        """用户又双击了一次程序：把已经在运行的窗口切到前台。

        和 show_from_tray 的区别是**不改窗口状态**：
        - 藏在托盘 / 被最小化 → 按原尺寸、原最大化状态显示出来；
        - 本来就正常显示 → 只提到最前，不缩放、不抢最大化。
        """
        state = self.windowState()
        was_maximized = bool(state & Qt.WindowState.WindowMaximized)
        if state & Qt.WindowState.WindowMinimized:
            self.setWindowState(state & ~Qt.WindowState.WindowMinimized)
        # 托盘里藏着的窗口 isVisible() 是 False（close 只是隐藏），要 show；
        # 已显示的窗口不能再 showMaximized/showNormal，否则会改掉用户尺寸
        if not self.isVisible():
            if was_maximized:
                self.showMaximized()
            else:
                self.show()
        self.raise_()
        self.activateWindow()
        handle = self.windowHandle()
        if handle is not None:
            # Windows 上 raise_/activateWindow 常被前台锁定规则拦下，
            # requestActivate 是 Qt 给出的正规唤起入口，能少「只闪任务栏」
            handle.requestActivate()

    def quit_app(self):
        """托盘菜单「退出」：真退出，但仍走一遍未保存确认。

        注意不能在 close() 之后再看 _force_quit —— closeEvent 里已经把它
        复位了，那样永远判断成「被取消」，程序就一直挂在后台。
        close() 的返回值才是「窗口真的关了」的依据。
        """
        self._force_quit = True
        if not self.close():          # 用户在「未保存修改」里点了取消
            self._force_quit = False
            return
        self._quit_application()

    def _quit_application(self):
        """真正结束进程：撤托盘、放开 quitOnLastWindowClosed、退出事件循环。

        托盘模式下 quitOnLastWindowClosed 是关着的，光 close() 窗口只会
        隐藏、进程还挂在后台——这就是「点了退出没反应」的根因。
        """
        app = QApplication.instance()
        if app is None:
            return
        app.setQuitOnLastWindowClosed(True)
        self._destroy_tray()          # 不留幽灵图标
        self._close_all_tools()       # 工具窗口是独立顶层窗口，不关会挂住
        app.quit()

    def _stop_all_requests(self):
        """退出前掐掉还在飞的请求。

        发送线程挂在各请求页上，直接销毁窗口会触发
        「QThread: Destroyed while thread is still running」直接 abort。
        取消之后给它一点时间收尾（socket 已 shutdown，通常几十毫秒）。
        """
        for tab in list(self._tabs.values()):
            try:
                th = getattr(tab, "_thread", None)
                if th is None:
                    continue
                tab.on_cancel()
                try:
                    th.wait(300)
                except RuntimeError:      # 线程对象已被 Qt 回收
                    pass
            except RuntimeError:          # 控件已被 Qt 回收
                pass

    def _destroy_tray(self):
        if self._tray is not None:
            self._tray.hide()
            self._tray.setParent(None)
            self._tray.deleteLater()
            self._tray = None

    def _minimize_to_tray(self):
        """窗口该收进托盘就收，返回 True 表示这次关闭已被接管。"""
        if AppConfig.get("close_action") != CLOSE_TRAY:
            return False
        if self._tray is None or not self._tray.isVisible():
            return False
        save_geometry(self)
        self.hide()
        if not self._tray_hinted:
            self._tray.showMessage(
                "HttpTools",
                "程序已最小化到托盘，右键图标可以打开主窗口或退出。",
                QSystemTrayIcon.MessageIcon.Information, 3000)
            self._tray_hinted = True
        return True

    def _update_count(self):
        reqs = repo.list_all_requests()
        dirs = repo.list_all_folders()
        self.count_label.setText(" %d 个请求 · %d 个目录 " % (len(reqs), len(dirs)))

    # ------------------------------------------------------------ 窗口事件

    def _restore_window(self):
        restore_geometry(self)
        # 主工具栏常驻：restoreState 会把上次「被隐藏」的状态一并恢复回来，
        # 这里恢复完再强制显示一次，保证任何情况下都看得见。
        self.toolbar.setVisible(True)
        self.toolbar.setFloatable(False)
        self.toolbar.setAllowedAreas(Qt.ToolBarArea.TopToolBarArea)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)
        # 上次选了「最小化到托盘」的话，启动就把托盘挂上
        self._sync_tray(AppConfig.get("close_action") == CLOSE_TRAY)

    def _setup_actions(self):
        # ⚠️ 这里**不能加 Ctrl+F**：主窗口的 WindowShortcut 级 QAction
        # 会永远压过响应区里的 WidgetWithChildrenShortcut，Ctrl+F 就
        # 呼不出 Body 查找框了。Ctrl+F 归响应 Body 专属（见
        # ResponseBodyView 的 QShortcut）；侧栏搜索手动点击使用。
        for text, slot, shortcut in (
            ("新建请求", self.on_new_request, QKeySequence("Ctrl+N")),
            ("新建目录", self.on_new_folder, QKeySequence("Ctrl+Shift+N")),
            ("保存", self.on_save_current, QKeySequence("Ctrl+S")),
            ("发送", self.on_send_current, QKeySequence("Ctrl+Return")),
            ("刷新", self.on_refresh, QKeySequence("F5")),
            ("设置", self.on_settings, QKeySequence("Ctrl+.")),
            ("关闭标签", self.on_close_current_tab, QKeySequence("Ctrl+W")),
            ("关于", self.on_about, QKeySequence("Ctrl+H")),
        ):
            act = QAction(text, self)
            act.setShortcut(shortcut)
            act.triggered.connect(slot)
            self.addAction(act)

    def on_close_current_tab(self):
        idx = self.tabs.currentIndex()
        if idx >= 0:
            self.on_tab_close(idx)

    def closeEvent(self, event):
        # 先取走标记：托盘菜单「退出」要绕过下面的托盘拦截，但未保存确认
        # 还是得走一遍，不能因为从托盘退出就把用户改的内容悄悄丢掉。
        force = self._force_quit
        self._force_quit = False

        # 最小化到托盘：只有点标题栏关闭按钮才接管，托盘「退出」不接管
        if not force and self._minimize_to_tray():
            event.ignore()
            return

        # 有未保存的改动时统一问一次，不用逐个标签弹（这条始终提示）
        dirty = [t.display_name() for t in self._tabs.values() if t.dirty]
        if dirty:
            from utils.confirm import ask
            # 从托盘里退出时窗口是藏着的，确认框会飘在别处没焦点，
            # 先把窗口露出来再问。
            if not self.isVisible():
                self.show_from_tray()
            ok, _ = ask(
                self, "退出确认",
                "以下请求有未保存的修改：\n%s\n\n仍要退出吗？" % "\n".join(dirty),
                ok_text="仍要退出", cancel_text="取消")
            if not ok:
                event.ignore()
                return
        elif not force and AppConfig.get("confirm_exit", True):
            # 没有未保存内容时的兜底确认，防止误点标题栏的 X
            if not self._confirm_exit():
                event.ignore()
                return

        self._stop_all_requests()
        self._close_all_tools()
        save_geometry(self)
        event.accept()

    def _build_exit_box(self):
        """退出确认框（拆出来是为了测试时能替换掉）。

        ⚠️ 不用 setStandardButtons：标准按钮在未装 Qt 中文翻译时显示
        Yes / No，这里按语境写成「退出」「取消」。
        """
        from PySide6.QtWidgets import QCheckBox, QMessageBox
        box = QMessageBox(self)
        box.setWindowTitle("退出确认")
        box.setText("确定要退出 HttpTools 吗？")
        box.setIcon(QMessageBox.Icon.Question)
        box.addButton("退出", QMessageBox.ButtonRole.AcceptRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.setCheckBox(QCheckBox("以后不再提示", box))
        return box

    def _confirm_exit(self):
        """直接退出前的确认框。返回 True 表示用户确认退出。

        勾了「以后不再提示」就写进配置，下次关闭不再询问。
        """
        from utils.confirm import run
        box = self._build_exit_box()
        confirmed = run(box)
        if confirmed and box.checkBox() is not None and box.checkBox().isChecked():
            AppConfig.set("confirm_exit", False)
        return confirmed
