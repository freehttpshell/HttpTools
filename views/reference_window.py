#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""「帮助」里的速查页：HTTP状态码 / 请求头 / 响应头 / ASCII对照表 / HTML和XML特殊字符。

几个页面长得一样，只有数据不同 —— 所以做成**一个通用窗口类**
`ReferenceWindow`（标题 + 表头 + 行数据），底下几个子类只是喂不同的
数据（数据在 views/reference_data.py，改资料不用碰界面）。

交互约定（对齐响应 Body 的查找习惯）：
* 查找条**默认隐藏**，`Ctrl+F` 才呼出；条右侧的 ✕ 关掉查找并把表格
  恢复成全部行；
* 查找是**过滤式**：输入即筛，只留下命中的行，命中数实时显示
  「匹配 N / 共 M 条」——比「高亮后逐个跳」在速查表里更好用；
* 双击任意一行复制「左列内容」到剪贴板（复制表头名/状态码很常用）。
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout,
    QWidget,
)

from views.table_style import TABLE_QSS

FINDBAR_QSS = """
QWidget#refFindBar {
    background:#F5F7FA;
    border-bottom:1px solid #E3E8EF;
}
QWidget#refFindBar QLineEdit {
    background:#FFFFFF;
    border:1px solid #C3CEDD;
    border-radius:3px;
    padding:3px 6px;
    color:#1F2430;
}
QWidget#refFindBar QLineEdit:focus { border-color:#5B8DEF; }
QWidget#refFindBar QLabel { color:#7C8DA6; }
QWidget#refFindBar QToolButton {
    color:#5A6478;
    background:transparent;
    border:none;
    padding:2px 6px;
    border-radius:3px;
}
QWidget#refFindBar QToolButton:hover { background:#E3E8EF; }
"""


class ReferenceWindow(QMainWindow):
    """通用速查窗口：一张只读表 + 可开合的过滤式查找条。"""

    # 子类覆盖这几项
    PAGE_TITLE = "速查"
    HEADERS = ("名称", "说明")
    ROWS = ()
    WIDTH = 900
    HEIGHT = 640
    # None = 最后一列拉伸（说明列）；指定列号 = 只拉伸该列，其它按内容定宽
    STRETCH_COLUMN = None
    # 需要按 ✓(绿) / ✗(红) 上色的列号，如 HTML/XML 支持列
    MARK_COLUMNS = ()

    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.PAGE_TITLE)
        self.resize(self.WIDTH, self.HEIGHT)

        self._rows = list(self.ROWS)
        self._build_ui()
        self._fill_table()
        self._center_on_screen()

        # Ctrl+F 呼出查找条：挂在窗口上（本窗口独立，不跟主窗口抢键位）
        self._find_sc = QShortcut(QKeySequence("Ctrl+F"), self)
        self._find_sc.setContext(Qt.ShortcutContext.WindowShortcut)
        self._find_sc.activated.connect(self.open_find_bar)

        self.statusBar().showMessage(
            "共 %d 条 · Ctrl+F 搜索 · 双击一行复制左侧内容" % len(self._rows))

    # ------------------------------------------------------------ UI

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 查找条（默认隐藏，Ctrl+F 才出现）
        self.find_bar = QWidget()
        self.find_bar.setObjectName("refFindBar")
        self.find_bar.setStyleSheet(FINDBAR_QSS)
        self.find_bar.setVisible(False)
        fb = QHBoxLayout(self.find_bar)
        fb.setContentsMargins(8, 5, 8, 5)
        fb.setSpacing(6)

        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("输入关键字筛选（Esc 关闭查找）")
        self.find_edit.setClearButtonEnabled(True)
        fb.addWidget(self.find_edit, 1)

        self.count_label = QLabel("")
        fb.addWidget(self.count_label)

        self.close_btn = QToolButton()
        self.close_btn.setText("✕")
        self.close_btn.setToolTip("关闭查找框 (Esc)")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.close_find_bar)
        fb.addWidget(self.close_btn)

        root.addWidget(self.find_bar)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.setStyleSheet(TABLE_QSS)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        # 默认：第一列（状态码/头名）够宽即可，最后一列（解释）撑满；
        # 像 HTML/XML 对照表那种「勾叉列在末尾」的，要改拉伸第二列，
        # 否则最后一列会被拉成一大片空白。
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        stretch_col = (len(self.HEADERS) - 1 if self.STRETCH_COLUMN is None
                       else self.STRETCH_COLUMN)
        header.setSectionResizeMode(stretch_col,
                                    QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(stretch_col == len(self.HEADERS) - 1)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.doubleClicked.connect(self._copy_row)
        root.addWidget(self.table, 1)

        self.find_edit.textChanged.connect(self._apply_filter)
        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.find_edit)
        esc.activated.connect(self.close_find_bar)

    def _fill_table(self):
        self.table.setRowCount(len(self._rows))
        for r, cells in enumerate(self._rows):
            for c, text in enumerate(cells):
                text = str(text)
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if c == 0:
                    # 左列是「键」，单行显示更整齐
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignVCenter)
                elif c in self.MARK_COLUMNS:
                    # ✓(绿) / ✗(红) 居中显示。用 item 级前景色：
                    # 业务代码动态 setStyleSheet 会被主题补刷抹掉。
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if text == "✓":
                        item.setForeground(QColor("#2E9E5B"))
                    elif text == "✗":
                        item.setForeground(QColor("#D64545"))
                self.table.setItem(r, c, item)
        self.table.resizeRowsToContents()

    def _center_on_screen(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    # ------------------------------------------------------------ 查找

    def open_find_bar(self):
        """Ctrl+F：显示查找条并聚焦（再按一次 = 全选关键字重输）。"""
        self.find_bar.setVisible(True)
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def close_find_bar(self):
        """✕ / Esc：收起查找条并把表格恢复成全部行。"""
        self.find_bar.setVisible(False)
        self.find_edit.clear()          # 触发 _apply_filter → 全部显示
        self.table.setFocus()

    def _apply_filter(self):
        query = self.find_edit.text().strip().lower()
        if not query:
            for r in range(self.table.rowCount()):
                self.table.setRowHidden(r, False)
            self.count_label.setText("")
            self.statusBar().showMessage(
                "共 %d 条 · Ctrl+F 搜索 · 双击一行复制左侧内容"
                % len(self._rows))
            return

        shown = 0
        for r, cells in enumerate(self._rows):
            hit = any(query in str(c).lower() for c in cells)
            self.table.setRowHidden(r, not hit)
            if hit:
                shown += 1
        self.count_label.setText(
            "匹配 %d / 共 %d 条" % (shown, len(self._rows))
            if shown else "未找到「%s」" % self.find_edit.text().strip())
        if shown:
            for r in range(self.table.rowCount()):
                if not self.table.isRowHidden(r):
                    self.table.scrollToItem(self.table.item(r, 0))
                    break

    # ------------------------------------------------------------ 复制

    def _copy_row(self, index):
        """双击复制该行左侧内容（状态码 / 头名 / ASCII 值）。"""
        item = self.table.item(index.row(), 0)
        if item is None:
            return
        QGuiApplication.clipboard().setText(item.text())
        self.statusBar().showMessage("已复制：%s" % item.text(), 2000)


# ------------------------------------------------------------ 各个页面

class StatusCodeWindow(ReferenceWindow):
    PAGE_TITLE = "HTTP状态码"
    HEADERS = ("状态码", "含义说明")
    ROWS = ()
    WIDTH = 940

    def __init__(self):
        from views.reference_data import HTTP_STATUS_CODES
        self.ROWS = [(str(code), desc) for code, desc in HTTP_STATUS_CODES]
        super().__init__()


class RequestHeaderWindow(ReferenceWindow):
    PAGE_TITLE = "HTTP请求头"
    HEADERS = ("请求头", "含义说明")
    ROWS = ()
    WIDTH = 940

    def __init__(self):
        from views.reference_data import HTTP_REQUEST_HEADERS
        self.ROWS = HTTP_REQUEST_HEADERS
        super().__init__()


class ResponseHeaderWindow(ReferenceWindow):
    PAGE_TITLE = "HTTP响应头"
    HEADERS = ("响应头", "含义说明")
    ROWS = ()
    WIDTH = 940

    def __init__(self):
        from views.reference_data import HTTP_RESPONSE_HEADERS
        self.ROWS = HTTP_RESPONSE_HEADERS
        super().__init__()


class AsciiTableWindow(ReferenceWindow):
    PAGE_TITLE = "ASCII对照表"
    HEADERS = ("十进制", "十六进制", "字符", "说明")
    ROWS = ()
    WIDTH = 820

    def __init__(self):
        from views.reference_data import ASCII_TABLE
        self.ROWS = ASCII_TABLE
        super().__init__()


class HtmlXmlEscapeWindow(ReferenceWindow):
    """HTML/XML 特殊字符对照：✓绿 / ✗红，都支持的排在最上面。"""
    PAGE_TITLE = "HTML和XML特殊字符"
    HEADERS = ("特殊符号", "对应的转义字符", "HTML支持", "XML支持")
    ROWS = ()
    WIDTH = 720
    HEIGHT = 600
    STRETCH_COLUMN = 1           # 转义字符列拉伸，两个勾叉列按内容定宽
    MARK_COLUMNS = (2, 3)

    def __init__(self):
        from views.reference_data import HTML_XML_ESCAPE_TABLE
        self.ROWS = HTML_XML_ESCAPE_TABLE
        super().__init__()
