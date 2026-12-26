#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""响应区「请求信息」页。

把这次真正发出去的请求完整摊开：请求行（方法 + URL）、Query 参数、
请求头、Cookie、请求体。每段独立成卡片，右上角有「复制」按钮，
方便把某一段单独拷走；底部还有一个「复制全部」。

为什么不复用一个 QPlainTextEdit：分块能对齐成 key/value 两列，
方法还能按 GET/POST 上色，比一整坨文本好读；而且复制可以按段来，
不用手动框选。
"""

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from utils.icon_util import get_icon
from utils.curl_builder import build_curl
from utils.method_color import method_color
from utils.status_color import status_color


def _mono(size=9):
    fams = QFontDatabase.families()
    for name in ("Consolas", "JetBrains Mono", "Menlo", "Courier New"):
        if name in fams:
            f = QFont(name, size)
            return f
    f = QFont()
    f.setPointSize(size)
    f.setFamily("monospace")
    return f


class _Section(QFrame):
    """一段请求内容：标题 + 复制按钮 + 内容区。"""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("reqSection")
        self.setStyleSheet(
            "QFrame#reqSection{background:#FFFFFF;border:1px solid #E3E8EF;"
            "border-radius:6px;}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.title_label = QLabel(title)
        tf = QFont()
        tf.setBold(True)
        tf.setPointSize(9)
        self.title_label.setFont(tf)
        self.title_label.setStyleSheet("color:#5A6478;")
        head.addWidget(self.title_label)

        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color:#98A2B3;font-size:11px;")
        head.addWidget(self.count_label)
        head.addStretch(1)

        self.copy_btn = QPushButton("复制")
        self.copy_btn.setIcon(get_icon("copy", 12))
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setFixedHeight(22)
        self.copy_btn.setStyleSheet(
            "QPushButton{border:none;color:#5B8DEF;padding:0 6px;"
            "border-radius:3px;font-size:12px;}"
            "QPushButton:hover{background:#EAF1FE;}")
        self.copy_btn.clicked.connect(self._copy)
        head.addWidget(self.copy_btn)

        lay.addLayout(head)

        # 内容：默认按 key/value 两列排，值可选中复制
        self.body = QWidget()
        self.grid = QGridLayout(self.body)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(3)
        self.grid.setColumnStretch(1, 1)
        lay.addWidget(self.body)

        self._plain = ""      # 「复制」时用的纯文本

    # ------------------------------------------------------------ 内容

    def clear_rows(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._plain = ""

    def add_code(self, text):
        """代码块（cURL 命令用）：等宽、浅底、可整段选中。

        用 QPlainTextEdit 而不是 QLabel，是因为命令往往很长要横向滚动，
        而且用户习惯 Ctrl+A / Ctrl+C 整段带走。
        """
        view = QPlainTextEdit()
        view.setPlainText(text)
        view.setReadOnly(True)
        view.setFont(_mono(9))
        view.setLineWrapMode(QPlainTextEdit.NoWrap)
        # 高度按内容行数自适应，最多 14 行，超出内部滚动
        lines = max(1, min(text.count("\n") + 1, 14))
        fm = view.fontMetrics()
        view.setFixedHeight(int(fm.lineSpacing() * lines + 16))
        view.setStyleSheet(
            "QPlainTextEdit{border:1px solid #EDF1F6;border-radius:4px;"
            "background:#FBFCFE;color:#1F2430;padding:6px;}")
        self.grid.addWidget(view, self.grid.rowCount(), 0, 1, 2)
        self._plain = text
        return view

    def add_text(self, text, color=None, wrap=True):
        """一整段等宽文本（请求行、请求体用）。"""
        lab = QLabel(text)
        lab.setFont(_mono(9))
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse |
                                    Qt.TextSelectableByKeyboard)
        lab.setWordWrap(wrap)
        lab.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        if color:
            lab.setStyleSheet("color:%s;background:transparent;" % color)
        else:
            lab.setStyleSheet("background:transparent;color:#1F2430;")
        self.grid.addWidget(lab, self.grid.rowCount(), 0, 1, 2)
        self._plain = text
        return lab

    def add_pairs(self, pairs):
        """key/value 两列。key 灰色等宽，value 可选中等宽。"""
        row = 0
        for key, value, hint in pairs:
            k = QLabel(key)
            k.setFont(_mono(9))
            k.setStyleSheet("color:#7C8DA6;background:transparent;")
            k.setAlignment(Qt.AlignRight | Qt.AlignTop)
            k.setFixedWidth(150)
            k.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.grid.addWidget(k, row, 0)

            v = QLabel(value if value else "—")
            v.setFont(_mono(9))
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse |
                                      Qt.TextSelectableByKeyboard)
            v.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            if hint:
                v.setStyleSheet("color:%s;background:transparent;" % hint)
            elif value:
                v.setStyleSheet("color:#1F2430;background:transparent;")
            else:
                v.setStyleSheet("color:#B4BCC8;background:transparent;")
            self.grid.addWidget(v, row, 1)
            row += 1
        self._plain = "\n".join(
            "%s: %s" % (k, v) for k, v, _h in pairs if v)

    def add_redirect_chain(self, hops):
        """重定向链：左侧状态码（按 2xx/3xx/4xx/5xx 上色），右侧地址。

        hops 是 [(code, reason, url, 位置标注), ...]，标注只有首尾两行
        有值（「原始地址」/「最终地址」），中间留空让链条看着连贯。
        """
        row = 0
        for code, reason, url, tag in hops:
            badge = QLabel("%d" % code if code else "—")
            badge.setFont(_mono(9))
            badge.setAlignment(Qt.AlignRight | Qt.AlignTop)
            badge.setFixedWidth(46)
            badge.setStyleSheet(
                "color:%s;font-weight:bold;background:transparent;"
                % status_color(code))
            badge.setToolTip(reason or "")
            self.grid.addWidget(badge, row, 0)

            # 地址上面挂一行小字标注，首尾才能看出「从哪来、到哪去」
            cell = QWidget()
            cell.setStyleSheet("background:transparent;")
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(1)
            if tag:
                t = QLabel(tag)
                t.setStyleSheet(
                    "color:#98A2B3;font-size:11px;background:transparent;")
                cl.addWidget(t)
            u = QLabel(url or "—")
            u.setFont(_mono(9))
            u.setWordWrap(True)
            u.setTextInteractionFlags(Qt.TextSelectableByMouse |
                                      Qt.TextSelectableByKeyboard)
            u.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            u.setStyleSheet("color:#1F2430;background:transparent;")
            cl.addWidget(u)
            self.grid.addWidget(cell, row, 1)
            row += 1

        self._plain = "\n".join(
            "%s%s  %s" % ("%d " % code if code else "", reason or "", url)
            for code, reason, url, _tag in hops)

    def set_plain(self, text):
        self._plain = text or ""

    # ------------------------------------------------------------ 复制

    def _copy(self):
        text = self._plain or ""
        # 两列模式下 _plain 可能是空（没有值的行），退回扫一遍控件文本
        if not text:
            parts = []
            for r in range(self.grid.rowCount()):
                ks = self.grid.itemAtPosition(r, 0)
                vs = self.grid.itemAtPosition(r, 1)
                k = ks.widget().text() if ks and ks.widget() else ""
                v = vs.widget().text() if vs and vs.widget() else ""
                if k or v:
                    parts.append("%s: %s" % (k, v) if k else v)
            text = "\n".join(parts)

        QGuiApplication.clipboard().setText(text)
        self.copy_btn.setText("已复制")
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1200, lambda: self.copy_btn.setText("复制"))


class CurlView(QWidget):
    """独立的 cURL 页：一条命令 + 复制按钮。

    单独成页而不是塞在「请求信息」的卡片里，是因为命令往往又长又多行，
    独立页能占满整个响应区，横竖都能看清；复制按钮也就在右上角，
    点一下就能粘到终端里跑。
    """

    # 平台 → (标题说明, 复制成功提示)
    _PLATFORM_HINT = {
        "windows": "可直接粘贴到 cmd / PowerShell 执行",
        "linux": "可直接粘贴到 bash / zsh 执行",
    }

    def __init__(self, platform="linux", parent=None):
        super().__init__(parent)
        self._platform = platform
        self._command = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QWidget()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 6)
        bl.setSpacing(8)

        self.hint_label = QLabel(self._PLATFORM_HINT.get(platform, ""))
        self.hint_label.setStyleSheet("color:#7C8DA6;")
        bl.addWidget(self.hint_label)
        bl.addStretch(1)

        self.copy_btn = QPushButton("复制命令")
        self.copy_btn.setIcon(get_icon("copy", 13))
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setStyleSheet(
            "QPushButton{border:1px solid #D8DEE7;border-radius:4px;"
            "padding:3px 10px;background:#FFFFFF;color:#3A4557;}"
            "QPushButton:hover{background:#F3F6FB;border-color:#5B8DEF;}"
            "QPushButton:disabled{color:#B4BCC8;}")
        self.copy_btn.clicked.connect(self._copy)
        self.copy_btn.setEnabled(False)
        bl.addWidget(self.copy_btn)
        root.addWidget(bar)

        self.code_view = QPlainTextEdit()
        self.code_view.setObjectName("curlCode")
        self.code_view.setReadOnly(True)
        self.code_view.setFont(_mono(10))
        self.code_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.code_view.setStyleSheet(
            "QPlainTextEdit#curlCode{border:1px solid #E3E8EF;border-radius:6px;"
            "background:#FBFCFE;color:#1F2430;padding:10px;}")
        root.addWidget(self.code_view, 1)

        self._placeholder = "# 发送请求后，这里会生成对应的 cURL 命令"
        self.code_view.setPlainText(self._placeholder)

    # ------------------------------------------------------------ 填充

    def show_result(self, result):
        try:
            self._command = build_curl(result, self._platform)
        except Exception as e:            # 生成失败不能拖垮整个响应区
            self._command = "# 生成 cURL 失败：%s" % e
        self.code_view.setPlainText(self._command)
        self.copy_btn.setEnabled(bool(self._command))
        self.copy_btn.setText("复制命令")

    def clear(self):
        self._command = ""
        self.code_view.setPlainText(self._placeholder)
        self.copy_btn.setEnabled(False)
        self.copy_btn.setText("复制命令")

    # ------------------------------------------------------------ 复制

    def _copy(self):
        if not self._command:
            return
        QGuiApplication.clipboard().setText(self._command)
        self.copy_btn.setText("已复制")
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1200, lambda: self.copy_btn.setText("复制命令"))


class RequestInfoView(QWidget):
    """「请求信息」页：方法 / URL / 参数 / 头 / Cookie / 请求体。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._result = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部：总复制按钮
        bar = QWidget()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 6)
        bl.setSpacing(8)
        self.summary = QLabel("尚未发送请求")
        self.summary.setStyleSheet("color:#7C8DA6;")
        bl.addWidget(self.summary)
        bl.addStretch(1)

        self.copy_all_btn = QPushButton("复制全部")
        self.copy_all_btn.setIcon(get_icon("copy", 13))
        self.copy_all_btn.setCursor(Qt.PointingHandCursor)
        self.copy_all_btn.setStyleSheet(
            "QPushButton{border:1px solid #D8DEE7;border-radius:4px;"
            "padding:3px 10px;background:#FFFFFF;color:#3A4557;}"
            "QPushButton:hover{background:#F3F6FB;border-color:#5B8DEF;}")
        self.copy_all_btn.clicked.connect(self._copy_all)
        bl.addWidget(self.copy_all_btn)
        root.addWidget(bar)

        # 滚动区里堆卡片
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea{background:#F7F9FC;}")
        inner = QWidget()
        inner.setStyleSheet("background:#F7F9FC;")
        self.stack = QVBoxLayout(inner)
        self.stack.setContentsMargins(10, 0, 10, 10)
        self.stack.setSpacing(8)

        self.line_section = _Section("请求行")
        self.stack.addWidget(self.line_section)

        # 重定向链：有跳转才出现，否则整张卡隐藏
        self.redirect_section = _Section("重定向")
        self.stack.addWidget(self.redirect_section)

        self.query_section = _Section("请求参数 (Query)")
        self.stack.addWidget(self.query_section)

        self.form_section = _Section("表单参数")
        self.stack.addWidget(self.form_section)

        self.header_section = _Section("请求头")
        self.stack.addWidget(self.header_section)

        self.cookie_section = _Section("Cookie")
        self.stack.addWidget(self.cookie_section)

        self.body_section = _Section("请求体")
        self.stack.addWidget(self.body_section)

        self.stack.addStretch(1)
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

    # ------------------------------------------------------------ 填充

    def _sections(self):
        return (self.line_section, self.redirect_section, self.query_section,
                self.form_section, self.header_section, self.cookie_section,
                self.body_section)

    def clear(self):
        self._result = None
        self.summary.setText("尚未发送请求")
        for s in self._sections():
            s.clear_rows()
            s.setVisible(False)
        self.copy_all_btn.setEnabled(False)

    def show_result(self, result):
        self._result = result
        self.copy_all_btn.setEnabled(True)

        method = result.request_method or ""
        url = result.request_url or ""
        color = method_color(method) if method else None

        # ---- 请求行
        self.line_section.clear_rows()
        self.line_section.add_text("%s  %s" % (method, url), color=color)
        self.line_section.set_plain("%s %s" % (method, url))
        self.line_section.setVisible(True)

        # ---- 重定向链（有跳转才出现）
        self._fill_redirect(result, url)

        # ---- Query 参数
        params = list(getattr(result, "request_query", None) or [])
        if not params:                     # 老路径兜底：从 URL 里拆
            params = _query_pairs(url)
        self.query_section.clear_rows()
        if params:
            self.query_section.count_label.setText("%d 项" % len(params))
            self.query_section.add_pairs(
                [(k, v, None) for k, v in params])
            self.query_section.set_plain(
                "\n".join("%s=%s" % (k, v) for k, v in params))
        self.query_section.setVisible(bool(params))

        # ---- 表单参数（form-data / urlencode 时才有，和 Query 分开展示）
        form = list(getattr(result, "request_form", None) or [])
        self.form_section.clear_rows()
        if form:
            self.form_section.count_label.setText("%d 项" % len(form))
            rows = []
            for r in form:
                k = str(r.get("key", ""))
                v = str(r.get("value", ""))
                kind = str(r.get("type", "") or "string")
                if kind == "file":
                    f = r.get("file") or ""
                    v = "%s（文件）%s" % (v or "<未选择>", f)
                rows.append((k, v, None))
            self.form_section.add_pairs(rows)
            self.form_section.set_plain(
                "\n".join("%s: %s" % (k, v) for k, v, _h in rows))
        self.form_section.setVisible(bool(form))

        # ---- 请求头
        headers = [(k, v) for k, v in (result.request_headers or [])
                   if not k.startswith("__")]
        self.header_section.clear_rows()
        self.header_section.count_label.setText("%d 项" % len(headers))
        self.header_section.add_pairs([(k, v, None) for k, v in headers])
        self.header_section.set_plain(
            "\n".join("%s: %s" % (k, v) for k, v in headers))
        self.header_section.setVisible(True)

        # ---- Cookie（从请求头里摘出来单独一张卡，方便单独复制）
        cookie_val = ""
        for k, v in headers:
            if k.lower() == "cookie":
                cookie_val = v
                break
        cookies = [(p.split("=", 1)[0], p.split("=", 1)[1] if "=" in p else "")
                   for p in cookie_val.split(";") if p.strip()]
        self.cookie_section.clear_rows()
        if cookies:
            self.cookie_section.count_label.setText("%d 项" % len(cookies))
            self.cookie_section.add_pairs([(k, v, None) for k, v in cookies])
            self.cookie_section.set_plain(cookie_val)
        self.cookie_section.setVisible(bool(cookies))

        # ---- 请求体
        body = result.request_body or b""
        self.body_section.clear_rows()
        if body:
            ctype = ""
            for k, v in headers:
                if k.lower() == "content-type":
                    ctype = v
                    break
            self.body_section.count_label.setText(
                "%d 字节%s" % (len(body), (" · " + ctype) if ctype else ""))
            text = _decode(body, ctype)
            if "json" in ctype.lower():
                text = _pretty_json(text)
            self.body_section.add_text(text)
            self.body_section.set_plain(text)
        self.body_section.setVisible(bool(body))

        self.summary.setText("%s  ·  %s" % (method, _shorten(url, 90)))

    def _fill_redirect(self, result, url):
        """把重定向链摊开：起始地址 → 各跳 → 最终地址。

        没有跳转但有 Location（用户关掉了「跟随重定向」）时也提示一下，
        不然只看到 302 会以为请求失败。
        """
        sec = self.redirect_section
        sec.clear_rows()
        sec.count_label.setText("")

        hist = list(getattr(result, "history", None) or [])
        if hist:
            last = len(hist) - 1
            hops = []
            for i, hop in enumerate(hist):
                code = hop.get("status") or 0
                tag = ""
                if i == 0:
                    tag = "原始地址"
                elif i == last:
                    tag = "最终地址"
                hops.append((code, hop.get("reason") or "",
                             hop.get("url") or "", tag))
            sec.count_label.setText("%d 次跳转" % last)
            sec.add_redirect_chain(hops)
            sec.setVisible(True)
            return

        location = ""
        for k, v in (result.headers or []):
            if str(k).lower() == "location":
                location = v
                break
        code = result.status or 0
        if location and 300 <= code < 400:
            sec.count_label.setText("未跟随")
            sec.add_pairs([("Location", location, None)])
            sec.setVisible(True)
            return

        sec.setVisible(False)

    # ------------------------------------------------------------ 复制

    def _copy_all(self):
        if self._result is None:
            return
        blocks = []
        for sec in self._sections():
            if sec.isHidden() or not sec._plain:
                continue
            blocks.append("### %s\n%s" % (sec.title_label.text(), sec._plain))
        QGuiApplication.clipboard().setText("\n\n".join(blocks))
        self.copy_all_btn.setText("已复制全部")
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1200,
                          lambda: self.copy_all_btn.setText("复制全部"))


# ---------------------------------------------------------------- 工具


def _query_pairs(url):
    from urllib.parse import parse_qsl, urlsplit
    try:
        q = urlsplit(url).query
    except ValueError:
        return []
    return parse_qsl(q, keep_blank_values=True)


def _decode(raw, content_type):
    charset = None
    ct = (content_type or "").lower()
    if "charset=" in ct:
        charset = ct.split("charset=", 1)[1].split(";")[0].strip().strip('"')
    for enc in (charset, "utf-8", "gbk", "latin-1"):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    # 二进制（表单里有文件）：不硬解，给出体量提示
    return "<二进制请求体，共 %d 字节>" % len(raw)


def _pretty_json(text):
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return text


def _shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"
