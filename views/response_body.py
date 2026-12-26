#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""响应结果展示区。

按响应内容类型分流：
- 图片：直接在下方渲染出来，顶部一个「下载」按钮；
- HTML / JSON / XML：语法高亮显示，顶部有「下载」（HTML 还有「预览」）；
- 其它文本：纯文本展示，可下载；
- 二进制（zip / pdf / excel…）：不尝试解码，只给下载按钮。

下载统一走 QFileDialog 存到磁盘，文件名按 URL 或 Content-Type 推断。
"""

import html
import json
import os
import re

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QFontDatabase, QKeySequence, QPixmap,
    QShortcut, QTextCharFormat, QTextOption, QSyntaxHighlighter,
)
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
)

from utils import icon_util
from utils.icon_util import get_icon
from utils.status_color import status_color as _status_color
from views.fold_edit import FindBar, FoldableTextEdit, compute_fold_ranges
from views.table_style import FastCombo

# 响应体显示格式（下拉框里的选项）
FMT_JSON = "JSON"
FMT_HTML = "HTML"
FMT_XML = "XML"
FMT_TEXT = "TEXT"

# 格式下拉的专属外观。
#
# ⚠️ **用 objectName 定位，不要直接写 QComboBox** —— FastCombo 自带
# 一份 COMBO_QSS（通用外观），这里再写一份 QComboBox 规则的话
# 两份会打架，QSS 是「后写的规则优先」，容易出现半深半浅。
#
# 这里想做出的是：跟旁边「在浏览器中预览」按钮一个高度、一档圆角，
# 看起来是同一组控件，而不是一个孤零零的系统下拉。
#
# ⚠️ **箭头图用运行时画的那张，不用「边框拼三角」**：Qt 对
# sub-control 的 border-triangle 支持不稳，Windows 上大小对不齐。
# 图是浅灰的（#7C8DA6），深色底上也看得见，一张图通吃两套主题。
FORMAT_COMBO_QSS = """
QComboBox#formatCombo {
    border:1px solid #C3CEDD;
    border-radius:4px;
    padding:3px 6px;
    background:#FFFFFF;
    color:#1F2430;
    font-weight:500;
}
QComboBox#formatCombo:hover {
    border-color:#9FB6D9;
    background:#FAFCFF;
}
QComboBox#formatCombo:focus,
QComboBox#formatCombo:on {
    border-color:#5B8DEF;
    background:#FFFFFF;
}
QComboBox#formatCombo::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width:18px;
    border:none;
    background:transparent;
}
QComboBox#formatCombo::down-arrow {
    image:url(%(arrow)s);
    width:10px;
    height:10px;
    margin-right:5px;
}
/* 弹出的列表 */
QComboBox#formatCombo QAbstractItemView {
    border:1px solid #C3CEDD;
    border-radius:4px;
    background:#FFFFFF;
    color:#1F2430;
    outline:0;
    padding:3px;
}
QComboBox#formatCombo QAbstractItemView::item {
    padding:4px 8px;
    border:none;
    background:#FFFFFF;
    border-radius:3px;
    min-width:60px;
}
QComboBox#formatCombo QAbstractItemView::item:hover {
    background:#EDF1F8;
    color:#1F2430;
}
QComboBox#formatCombo QAbstractItemView::item:selected {
    background:#5B8DEF;
    color:#FFFFFF;
}
QComboBox#formatCombo QAbstractItemView::item:selected:hover,
QComboBox#formatCombo QAbstractItemView::item:selected:active {
    background:#4B7BE0;
    color:#FFFFFF;
}
"""


def _format_combo_qss():
    """把箭头图的真实路径填进样式表。

    ⚠️ 路径要**运行时填**：图标是画在用户缓存目录里的，
    打包后路径才确定，写死到模块常量里会指错地方。
    """
    arrow = icon_util.arrow_path(10)
    if not arrow:
        # 取不到可写目录：干脆不画箭头（留个空 url() 会让 Qt 告警）
        return FORMAT_COMBO_QSS % {"arrow": ""}
    return FORMAT_COMBO_QSS % {"arrow": arrow.replace("\\", "/")}


def _mono(size=10):
    fams = QFontDatabase.families()
    for name in ("Consolas", "JetBrains Mono", "Menlo", "Courier New"):
        if name in fams:
            return QFont(name, size)
    f = QFont()
    f.setPointSize(size)
    f.setFamily("monospace")
    return f


def _fmt_elapsed(ms):
    """耗时按量级换单位：毫秒级给整数，超过 1s 用秒，保留两位。

    原来在 response_headers 里，Body 顶部信息条也要显示耗时后挪到这里
    共用（response_headers 反过来 import 这里，放那边会循环导入）。
    """
    try:
        ms = float(ms)
    except (TypeError, ValueError):
        return "—"
    if ms < 1000:
        return "%d ms" % round(ms)
    return "%.2f s" % (ms / 1000.0)


def _fmt(cls, pattern, color=None, bold=False, italic=False):
    f = QTextCharFormat()
    if color:
        f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Bold)
    f.setFontItalic(italic)
    return (cls, re.compile(pattern), f)


class XmlHighlighter(QSyntaxHighlighter):
    """XML / HTML 共用的一套轻量着色。"""

    RULES = [
        # 注释、CDATA 先匹配，避免内部的尖括号被后面的规则抢走
        _fmt("comment", r"<!--.*?-->", "#8A94A6", italic=True),
        _fmt("cdata", r"<!\[CDATA\[.*?\]\]>", "#8A94A6", italic=True),
        _fmt("doctype", r"<!DOCTYPE[^>]*>", "#8A94A6", italic=True),
        # 标签名
        _fmt("tag", r"</?[A-Za-z_][\w:.-]*", "#2F6FD0", bold=True),
        # 属性名
        _fmt("attr", r"\b[\w:.-]+(?=\s*=)", "#B26A00"),
        # 属性值
        _fmt("val", r"=\s*(\"[^\"]*\"|'[^']*')", "#2E9E5B"),
        # 实体
        _fmt("entity", r"&[#\w]+;", "#9C4DBB"),
    ]

    def __init__(self, document, multi_line_comments=True):
        super().__init__(document)
        self._multi = multi_line_comments
        self._comment_start = re.compile(r"<!--")
        self._comment_end = re.compile(r"-->")

    def highlightBlock(self, text):
        for cls, rx, fmt in self.RULES:
            for m in rx.finditer(text):
                if cls in ("comment", "cdata"):
                    continue        # 交给跨行状态机
                self.setFormat(m.start(), m.end() - m.start(), fmt)

        self._apply_multiline_comments(text)

    def _apply_multiline_comments(self, text):
        self.setCurrentBlockState(0)
        start = 0
        if self.previousBlockState() != 1:
            m = self._comment_start.search(text)
            start = m.start() if m else -1

        while start >= 0:
            end_m = self._comment_end.search(text, start)
            if end_m is not None:
                length = end_m.end() - start
                self.setFormat(start, length, self.RULES[0][2])
                m = self._comment_start.search(text, end_m.end())
                start = m.start() if m else -1
            else:
                self.setCurrentBlockState(1)
                self.setFormat(start, len(text) - start, self.RULES[0][2])
                break


class JsonHighlighter(QSyntaxHighlighter):
    """JSON 着色：key / 字符串 / 数字 / 布尔 null 各一色。"""

    RULES = [
        _fmt("key", r'"[^"\\]*(?:\\.[^"\\]*)*"(?=\s*:)', "#2F6FD0", bold=True),
        _fmt("str", r'"[^"\\]*(?:\\.[^"\\]*)*"', "#2E9E5B"),
        _fmt("num", r"\b-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b", "#B26A00"),
        _fmt("kw", r"\b(?:true|false|null)\b", "#9C4DBB", bold=True),
    ]

    def highlightBlock(self, text):
        for _cls, rx, fmt in self.RULES:
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)


class ResponseBodyView(QWidget):
    """响应 Body 区：按内容类型切换查看方式。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._result = None
        self._pixmap = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ---------- 顶部工具条
        bar = QWidget()
        self.toolbar = bar
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 6, 8, 6)
        bl.setSpacing(6)

        self.kind_label = QLabel("")
        self.kind_label.setStyleSheet("color:#7C8DA6;")
        bl.addWidget(self.kind_label)
        bl.addSpacing(8)

        # ---------- 响应概览：状态码 / 耗时 / 大小（和响应头页顶栏同一套
        # 信息，免得为了看这三个数还得切去「响应头」页签）。没发请求时
        # 全空，show_result 里填。
        self.status_label = QLabel("")
        sf = self.status_label.font()
        sf.setBold(True)
        self.status_label.setFont(sf)
        self.status_label.setStyleSheet("background:transparent;")
        bl.addWidget(self.status_label)

        self.time_label = QLabel("")
        self.time_label.setFont(_mono(10))
        self.time_label.setStyleSheet(
            "color:#3A4557;background:transparent;font-weight:bold;")
        bl.addWidget(self.time_label)

        self.size_label = QLabel("")
        self.size_label.setStyleSheet(
            "color:#7C8DA6;background:transparent;font-size:12px;")
        bl.addWidget(self.size_label)

        bl.addStretch(1)

        # 格式下拉：只对 HTML 响应显示。
        # 有些服务用 text/html 返回 JSON（接口调试时很常见），默认按
        # JSON 解析一遍更好读；解析不了就按 HTML 高亮，宽松点。
        #
        # 用 FastCombo（跟请求页「方法」「认证类型」同一个）：统一的
        # 描边配色 + 点开即现（Win11 原生会加淡入动画和投影，这里去掉）。
        self.format_combo = FastCombo()
        self.format_combo.setObjectName("formatCombo")
        # FastCombo 自带一份通用 COMBO_QSS，这里换成响应体专属的
        # （objectName 定位 + 自绘箭头 + 跟按钮同高的圆角）
        self.format_combo.setStyleSheet(_format_combo_qss())
        self.format_combo.addItems([FMT_JSON, FMT_HTML, FMT_XML, FMT_TEXT])
        self.format_combo.setCurrentText(FMT_JSON)
        self.format_combo.setToolTip(
            "选择响应内容的显示格式\n"
            "默认按 JSON 解析；解析不了会退回 HTML 着色")
        # 固定宽度：四个选项长度不一样（JSON 4 字、TEXT 4 字，
        # 但字体渲染宽度不同），不定宽的话切换时按钮会跳来跳去
        self.format_combo.setFixedWidth(96)
        self.format_combo.currentTextChanged.connect(self._on_format_changed)
        self.format_combo.hide()
        bl.addWidget(self.format_combo)

        self.preview_btn = QPushButton("在浏览器中预览")
        self.preview_btn.setToolTip("把 HTML 存到临时文件后用系统浏览器打开")
        self.preview_btn.clicked.connect(self._preview_html)
        self.preview_btn.hide()
        bl.addWidget(self.preview_btn)

        self.download_btn = QPushButton(get_icon("save", 14), "下载")
        self.download_btn.setToolTip("把响应体保存到磁盘")
        self.download_btn.clicked.connect(self._download)
        self.download_btn.hide()
        bl.addWidget(self.download_btn)

        lay.addWidget(bar)

        # ---------- 图片视图
        self.image_area = QScrollArea()
        self.image_area.setWidgetResizable(True)
        self.image_area.setAlignment(Qt.AlignCenter)
        self.image_area.setStyleSheet("QScrollArea{border:none;background:#FBFCFE;}")
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet("background:#FBFCFE;")
        self.image_area.setWidget(self.image_label)
        self.image_area.hide()
        lay.addWidget(self.image_area, 1)

        # ---------- 文本 / 高亮视图（带折叠栏：JSON/HTML 可按块收起）
        self.text_view = FoldableTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setFont(_mono(10))
        self.text_view.setPlaceholderText("响应内容会显示在这里")
        self.text_view.setLineWrapMode(QPlainTextEdit.WidgetWidth)  # 长行自动换行
        # ⚠️ 断行模式要显式给「Anywhere」：Base64、超长 URL 这类没有
        # 空格的内容，按「词边界」断不了行会顶出横向滚动条
        self.text_view.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        lay.addWidget(self.text_view, 1)

        # ---------- 查找条（默认藏起来，Ctrl+F 呼出；右侧有 ✕ 可关）
        self.find_bar = FindBar(self.text_view, self)
        self.find_bar.hide()
        # 插在工具条和正文之间：addWidget 追加会排到最后，手动挪位置
        lay.insertWidget(lay.indexOf(self.toolbar) + 1, self.find_bar)

        # Ctrl+F：焦点在响应区里时把查找条呼出。
        # ⚠️ 主窗口**不能**注册同名快捷键 —— WindowShortcut 级 QAction
        # 会永远压过这里这个 WidgetWithChildrenShortcut（抢键实测），
        # Ctrl+F 已经是响应区专属，侧栏搜索手动点击使用。
        find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find_shortcut.activated.connect(self._show_find_bar)

        # 高亮器挂在同一个 document 上，靠 enable() 切换，避免频繁重建
        self._json_hl = JsonHighlighter(self.text_view.document())
        self._xml_hl = XmlHighlighter(self.text_view.document())
        self._set_highlighter(None)

        self._binary_hint = QLabel("")
        self._binary_hint.setAlignment(Qt.AlignCenter)
        self._binary_hint.setStyleSheet("color:#5A6478;font-size:13px;")
        self._binary_hint.hide()
        lay.addWidget(self._binary_hint, 1)

    # ------------------------------------------------------------ 对外

    def _reset_summary(self):
        """清掉顶部的 状态码/耗时/大小（没在展示一次真实响应时都空着）。"""
        self.status_label.setText("")
        self.time_label.setText("")
        self.size_label.setText("")

    def clear(self):
        self._result = None
        self._pixmap = None
        self.kind_label.setText("")
        self._reset_summary()
        self.download_btn.hide()
        self.preview_btn.hide()
        self.format_combo.hide()
        self.find_bar.hide()
        self.image_area.hide()
        self._binary_hint.hide()
        self.text_view.show()
        self.text_view.set_fold_ranges({})      # 折叠栏一起收掉
        self.text_view.clear()

    def show_pending(self, method="", url=""):
        """请求已发出、还没回来：清掉上一次的内容，占位显示「请求中…」。

        发送时不切页签，用户就停在当前页（默认 Body），所以这一页也必须
        自己给出「正在进行」的反馈，否则看起来像点了没反应。
        """
        self._result = None
        self._pixmap = None
        self.download_btn.hide()
        self.preview_btn.hide()
        self.format_combo.hide()
        self.find_bar.hide()
        self.image_area.hide()
        self._binary_hint.hide()
        self.text_view.show()
        self._reset_summary()
        self._set_highlighter(None)
        self.kind_label.setText("请求中…")
        target = ("%s %s" % (method, url)).strip()
        self.text_view.setPlainText(
            "正在请求 %s …" % target if target else "正在请求…")

    def show_cancelled(self):
        """用户点了「停止」：给个明确结论，别让页面停在「请求中…」。"""
        self._result = None
        self._pixmap = None
        self.download_btn.hide()
        self.preview_btn.hide()
        self.format_combo.hide()
        self.find_bar.hide()
        self.image_area.hide()
        self._binary_hint.hide()
        self.text_view.show()
        self._reset_summary()
        self._set_highlighter(None)
        self.kind_label.setText("已停止")
        self.text_view.setPlainText("请求已被取消。")

    def show_error(self, message):
        """请求失败（连不上 / 超时）时只显示错误文字，没有下载按钮。"""
        self._result = None
        self._pixmap = None
        self.download_btn.hide()
        self.preview_btn.hide()
        self.format_combo.hide()
        self.find_bar.hide()
        self.image_area.hide()
        self._binary_hint.hide()
        self.text_view.show()
        self._reset_summary()
        self._set_highlighter(None)
        self.kind_label.setText("请求失败")
        self.text_view.setPlainText(message)

    def show_result(self, result):
        """按结果的内容类型切到对应的展示方式。"""
        self._result = result
        self._pixmap = None
        self.image_area.hide()
        self._binary_hint.hide()
        self.text_view.show()
        self.download_btn.setVisible(bool(result.body))
        self.preview_btn.hide()
        self.format_combo.hide()
        self.find_bar.hide()

        kind = result.body_kind()
        ctype = result.content_type() or "未知类型"
        self.kind_label.setText("%s  ·  %s" % (kind.upper(), ctype))

        # 顶部概览：状态码（按 2xx/3xx/4xx/5xx 上色，同响应头页）。
        # ⚠️ 颜色走**富文本**不走动态样式表：show_result 里会 show 其它
        # 控件，Show 事件同步触发主题补刷，补刷会把动态 setStyleSheet
        # 恢复成缓存原文 —— 刚设的状态色当场被抹掉（实测）。富文本在
        # label 的 text 里，主题管不到。
        code = result.status
        if code:
            self.status_label.setText(
                '<span style="color:%s">%d</span>' % (_status_color(code), code))
            self.status_label.setVisible(True)
        else:
            self.status_label.setText("")
            self.status_label.setVisible(False)
        self.time_label.setText("耗时 %s" % _fmt_elapsed(result.elapsed))
        self.time_label.setVisible(True)
        self.size_label.setText("· %s" % result.size_text())
        self.size_label.setVisible(True)

        if kind == "image":
            self._show_image(result)
        elif kind == "binary":
            self._show_binary(result, ctype)
        else:
            self._show_text(result, kind)

    # ------------------------------------------------------------ 查找

    def _show_find_bar(self):
        """Ctrl+F：呼出查找条（焦点已经在响应区里才会触发）。

        正文里有选中文字时把选区预填进输入框并立即查找（多行选区
        只取第一段非空文字，见 FindBar.open_with）；没有选区就是
        普通呼出，保留上次的关键字。

        当前显示的是图片/二进制（正文视图藏着）就不弹，免得查找框
        盖在一个没有文本的页面上。
        """
        if self.text_view.isHidden():
            return
        self.find_bar.open_with(self.text_view.textCursor().selectedText())

    # ------------------------------------------------------------ 折叠

    def _sync_folds(self, parsed_json, looks_html):
        """按当前显示的内容注入可折叠区间。

        只对「解析成功的 JSON」和「确实是 HTML 的排版结果」开折叠：
        两者都是缩进排版，按缩进算区间才可靠。其它内容清空折叠栏。
        """
        ranges = {}
        if parsed_json or looks_html:
            ranges = compute_fold_ranges(self.text_view.toPlainText())
        self.text_view.set_fold_ranges(ranges)

    # ------------------------------------------------------------ 各视图

    def _show_image(self, result):
        pm = QPixmap()
        if pm.loadFromData(result.body):
            self._pixmap = pm
            self.text_view.hide()
            self.image_label.setPixmap(pm)
            self.image_label.setMinimumSize(QSize(1, 1))
            self.image_label.adjustSize()
            self.image_area.show()
            self.kind_label.setText(
                "图片 %d×%d  ·  %s  ·  %s"
                % (pm.width(), pm.height(), result.content_type(),
                   result.size_text()))
        else:
            # 声明是图片但解不出来（可能被截断或加密）
            self._show_binary(result, result.content_type(), "图片无法解析")

    def _show_text(self, result, kind):
        text = result.body_text()
        # 查找框默认不显示，Ctrl+F（焦点在响应区里）才呼出
        if kind == "html":
            # HTML 响应带格式下拉：默认按 JSON 解析（有些服务用
            # text/html 返回 JSON），解析不了就退回 HTML 着色
            self.preview_btn.show()
            self.format_combo.show()
            # 新的响应回到默认 JSON 解析；否则上一次手动选的 TEXT/XML
            # 会悄悄沿用到这次响应，同一类内容显示前后不一致。
            # setCurrentText 与当前值不同时会同步触发 _on_format_changed
            # 渲染一次，屏蔽信号后由下一行显式渲染，大响应不做两遍
            self.format_combo.blockSignals(True)
            self.format_combo.setCurrentText(FMT_JSON)
            self.format_combo.blockSignals(False)
            self._apply_format(text, FMT_JSON)
            return
        self._set_highlighter(
            {"json": self._json_hl, "html": self._xml_hl,
             "xml": self._xml_hl}.get(kind))
        if kind == "json":
            text = _pretty_json(text)
        self.text_view.setPlainText(text)
        # ⚠️ 折叠区间要在文本真正进去之后算（算的是编辑器里的当前内容）
        if kind == "json":
            self._sync_folds(_is_valid_json(text), False)
        else:
            self._sync_folds(False, False)
        self.kind_label.setText("%s  ·  %s" % (kind.upper(), result.content_type()))

    # ------------------------------------------------------------ 格式切换

    def _on_format_changed(self, fmt):
        """下拉框换格式：按新格式重新渲染当前响应。

        切格式时不重新请求 —— 直接拿已经收到的 body 重新排版。
        """
        if self._result is None:
            return
        self._apply_format(self._result.body_text(), fmt)

    def _apply_format(self, text, fmt):
        """按指定格式排版 + 高亮。

        ⚠️ **JSON 解析不了不算错**：直接原样显示 + JSON 着色，
        顶多颜色乱一点，但内容一个字符都不改 —— 用户要看到的是
        服务端真实返回的东西。
        """
        if fmt == FMT_TEXT:
            self._set_highlighter(None)
            self.text_view.setPlainText(text)
        elif fmt == FMT_XML:
            self._set_highlighter(self._xml_hl)
            self.text_view.setPlainText(_pretty_xml(text))
        elif fmt == FMT_HTML:
            self._set_highlighter(self._xml_hl)
            self.text_view.setPlainText(_pretty_html(text))
        else:                                    # FMT_JSON
            pretty = _pretty_json(text)
            if pretty != text:
                # 解析成功：用格式化后的内容
                self._set_highlighter(self._json_hl)
                self.text_view.setPlainText(pretty)
            else:
                # 解析失败：内容原样保留，只按 JSON 的规则着色
                #（key/字符串/数字各一色，乱的地方也就那样）
                self._set_highlighter(self._json_hl)
                self.text_view.setPlainText(text)

        # 折叠栏跟着格式走：只有 JSON（解析成功）和 HTML 才有
        if fmt == FMT_JSON:
            self._sync_folds(_is_valid_json(text), False)
        elif fmt == FMT_HTML:
            self._sync_folds(False, _looks_like_html(text))
        else:
            self._sync_folds(False, False)

        if self._result is not None:
            self.kind_label.setText(
                "%s  ·  %s" % (fmt, self._result.content_type()))

    def _show_binary(self, result, ctype, note=""):
        """非图片的文件类内容不解码，提示类型 + 文件名 + 大小，引导下载。"""
        self.text_view.hide()
        self._binary_hint.show()
        name = result.suggested_filename()
        self._binary_hint.setText(
            "%s\n\n文件名：%s\n类型：%s\n大小：%s\n\n点击右上角「下载」保存到磁盘。"
            % (note or "该响应不是文本内容，无法直接显示。",
               name, ctype or "未知类型", result.size_text()))
        self.kind_label.setText("%s  ·  %s" % (name, ctype or "未知类型"))

    def _set_highlighter(self, hl):
        for h in (self._json_hl, self._xml_hl):
            if h is not None:
                h.setDocument(None if hl is not h else self.text_view.document())
        if hl is not None:
            hl.setDocument(self.text_view.document())
            hl.rehighlight()

    # ------------------------------------------------------------ 下载 / 预览

    def _download(self):
        if self._result is None or not self._result.body:
            return
        default = os.path.join(
            os.path.expanduser("~"), self._result.suggested_filename())
        path, _ = QFileDialog.getSaveFileName(
            self, "保存响应内容", default, "所有文件 (*.*)")
        if not path:
            return
        try:
            with open(path, "wb") as f:
                f.write(self._result.body)
        except OSError as e:
            self.kind_label.setText("保存失败：%s" % e)
            return
        self.kind_label.setText("已保存到 %s" % path)

    def _preview_html(self):
        """HTML 用系统浏览器打开（存临时文件，不污染用户目录）。"""
        if self._result is None or not self._result.body:
            return
        import tempfile

        path = os.path.join(tempfile.gettempdir(),
                            "httptools_preview_%d.html" % os.getpid())
        try:
            with open(path, "wb") as f:
                f.write(self._result.body)
        except OSError as e:
            self.kind_label.setText("预览失败：%s" % e)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def _pretty_json(text):
    """能格式化就格式化，格式不对原样返回（不吞掉用户看到的原始内容）。"""
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return text
    except RecursionError:
        return text      # 深嵌套 JSON：原样显示，别让异常漏到槽外


def _is_valid_json(text):
    """这段文本是不是能解析的 JSON（折叠栏开不开看它）。"""
    try:
        json.loads(text)
        return True
    except (ValueError, TypeError):
        return False
    except RecursionError:
        return False


# HTML 标签里属于「自闭合/不产生子节点」的那些，缩进时不该多一级
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}

# 常见的 HTML 根标签/结构标签（用于判断一段文本是不是 HTML）


def _looks_like_html(text):
    """这段文本像 HTML 吗？

    ⚠️ **误判的代价是不对称的**：把 JSON 当 HTML 处理会吃掉内容
    （`{"a":"<b>"}` 里的 `<b>` 会被当成标签），把 HTML 当 JSON 处理
    只是不格式化 —— 所以宁可信「不是 HTML」。

    判据：首个非空白字符是 `<`（JSON 一定是 `{` 或 `[` 开头），
    且能找到至少一个成对出现的 HTML 标签。
    """
    stripped = text.lstrip()
    if not stripped.startswith("<"):
        return False
    # JSON 一定是 { 或 [ 开头，不可能是 HTML
    if stripped[0] in "{[":
        return False
    head = stripped[:4000].lower()
    # 要有开标签也要有闭标签（或自闭合）—— 只有开标签多半是片段
    if not re.search(r"<\s*(?:html|head|body|div|p|span|a|ul|ol|li|table|"
                     r"tr|td|th|tbody|thead|form|section|article|header|"
                     r"footer|nav|aside|main|h[1-6]|pre|code|script|style|"
                     r"title|meta|link|br|hr|img|button|label|input|"
                     r"select|option|textarea|iframe|svg|canvas|video|"
                     r"audio|dl|dt|dd|blockquote|strong|em|b|i|span)\b",
                     head):
        return False
    return True


def _pretty_xml(text):
    """XML 缩进。

    XML 和 HTML 结构上很像，但 XML 的自闭合标签更多、不能有 HTML
    那种「未闭合也算数」的宽松语义 —— 所以这里用更保守的规则：
    遇到解析不了的内容就原样返回。
    """
    if not text or not text.strip():
        return text
    try:
        import xml.etree.ElementTree as ET
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        # 不是合法 XML：退一步用 HTML 那套缩进（对 XML 也能看）
        return _pretty_html(text)

    lines = []

    def walk(node, depth):
        pad = "  " * depth
        attrs = "".join(' %s="%s"' % (k, v) for k, v in node.attrib.items())
        children = list(node)
        text_part = (node.text or "").strip()
        if not children and not text_part:
            lines.append("%s<%s%s/>" % (pad, node.tag, attrs))
            return
        head = "%s<%s%s>" % (pad, node.tag, attrs)
        if not children:
            lines.append(head)
            if text_part:
                lines.append("%s  %s" % (pad, text_part))
            lines.append("%s</%s>" % (pad, node.tag))
            return
        lines.append(head)
        if text_part:
            lines.append("%s  %s" % (pad, text_part))
        for child in children:
            walk(child, depth + 1)
        lines.append("%s</%s>" % (pad, node.tag))

    walk(root, 0)
    return "\n".join(lines)


# HTML 分词正则。
#
# ⚠️ **所有分支加起来必须覆盖整段文本，一个字符都不能漏**。
# 之前只有「`<` + 字母 = 标签」和「非 `<` = 文本」两个分支，
# `<!DOCTYPE html>`、`<!-- 注释 -->`、`<?xml ...?>` 这种「`<` + 非字母」
# 两边都匹配不上：正则引擎在 `<` 处两个分支都失败，就往前挪一格，
# 从 `!` / `-` / `?` 开始当普通文本吃掉 —— **那个 `<` 就被吞了**。
# 百度首页第一行正好是 `<!DOCTYPE html>`，所以用户看到的是
# 「最前面的 `<` 没了」。
#
# 现在补上 comment / cdata / decl / pi 四个分支，再加一个兜底分支
# `(?P<lt><)` 收留落单的 `<`（残缺标签、`a < b` 这类），保证无损。
_HTML_TOKEN_RE = re.compile(
    r"(?P<comment><!--.*?-->)"
    r"|(?P<cdata><!\[CDATA\[.*?\]\]>)"
    r"|(?P<decl><![^<>]*>)"                      # <!DOCTYPE html>
    r"|(?P<pi><\?.*?\?>)"                        # <?xml version="1.0"?>
    r"|(?P<close></\s*(?P<closetag>[A-Za-z][\w:.-]*)[^<>]*>)"
    r"|(?P<open><\s*(?P<tag>[A-Za-z][\w:.-]*)"
    r"(?P<attrs>[^<>]*?)(?P<selfclose>/?)>)"
    r"|(?P<plain>[^<]+)"
    r"|(?P<lt><)",
    re.S,
)


def _pretty_html(text):
    """把 HTML 缩进成可读的结构。

    ⚠️ **纯字符串处理，不引入 HTML 解析库**：标准库没有，
    第三方依赖会让打包变复杂；而这里的目的是「看着清楚」，
    不是「严格正确」—— 改不动就原样返回。

    ⚠️ **必须先确认「这确实是 HTML」再动手**：JSON 里也会有 `<`，
    比如 `{"a":"<b>"}` —— 要是当 HTML 缩进，标签会被吃掉、
    内容被改坏，用户看到的就不是服务端真实返回的东西了。
    判据：第一个非空白字符是 `<`，且能匹配到一个成对的标签。

    ⚠️ 排版只增删**空白**，不增删任何实义字符（见 `_HTML_TOKEN_RE`）。
    """
    if not text or not text.strip():
        return text
    if not _looks_like_html(text):
        return text
    # 先把 <script>/<style> 里的内容挖出来，别被里面的 < 干扰
    stash = []

    def _keep(m):
        stash.append(m.group(0))
        return "\x00%d\x00" % (len(stash) - 1)

    text = re.sub(r"<(script|style|pre|textarea)\b.*?</\1\s*>",
                  _keep, text, flags=re.S | re.I)

    out = []
    depth = 0
    # 连续的文本（含落单的 <）先攒着，遇到标签再整体吐成一行 ——
    # 否则 `<p>3 < 4</p>` 会被拆成「3」「<」「4」三行
    buf = []

    def _flush(_pad=None):
        chunk = "".join(buf).strip()
        buf.clear()
        if chunk:
            # 纯文本节点单独一行，缩进比所在层级深一级：
            #   <h1>
            #     标题
            #   </h1>
            out.append((_pad if _pad is not None else "  " * depth) + chunk)

    # 逐个 token 处理：标签 / 注释 / 声明 / 文本
    for m in _HTML_TOKEN_RE.finditer(text):
        kind = m.lastgroup

        if kind == "plain":
            buf.append(m.group(0))
            continue

        if kind == "lt":
            # 落单的 < （残缺标签、正文里未转义的比较符）：原样留着
            buf.append("<")
            continue

        _flush()
        pad = "  " * depth

        if kind in ("comment", "cdata", "decl", "pi"):
            # <!DOCTYPE> / <!-- --> / <?xml ?> 整块保留，不参与缩进层级。
            # 多行注释每行都补上缩进，避免第二行顶到最左边。
            block = m.group(0).strip()
            out.append("\n".join(pad + ln.strip()
                                 for ln in block.splitlines()))
            continue

        if kind == "close":
            tag = m.group("closetag").lower()
            depth = max(0, depth - 1)
            out.append("  " * depth + "</%s>" % tag)
            continue

        # open
        tag = m.group("tag").lower()
        attrs = m.group("attrs")
        selfclose = m.group("selfclose")
        if selfclose or tag in _VOID_TAGS:
            out.append(pad + "<%s%s%s>" % (tag, attrs, selfclose))
        else:
            out.append(pad + "<%s%s>" % (tag, attrs))
            depth += 1

    _flush()

    result = "\n".join(out)
    # 把挖出来的内容放回去
    for i, raw in enumerate(stash):
        result = result.replace("\x00%d\x00" % i, raw)
    return result if result.strip() else text
