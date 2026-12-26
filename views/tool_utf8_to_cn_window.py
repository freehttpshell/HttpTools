#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""乱码转中文工具窗口。

把日志里常见的转义字节还原成可读中文：

* ``\\xNN``：连续的字节按 UTF-8 → GB18030 自动识别；
* ``\\uNNNN`` / ``\\UNNNNNNNN``：Unicode 码点，连续代理对会合并成一个字符；
* ``\\n`` / ``\\r`` / ``\\t`` / ``\\\\`` / 引号：常见转义字符。

解码算法内置在本模块（从原 ``utils/utf8_to_cn_demo.py`` 迁移而来），
不再依赖外部 demo 文件。布局是上下两个文本框、中间三个按钮。
"""

import re

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from utils import theme

# ---------------------------------------------------------------- 解码逻辑
# 从原 utils/utf8_to_cn_demo.py 迁移而来，随工具页一起维护。

# 匹配三类转义：
#   \xNN                      单个字节（可能是 GB18030 / UTF-8 等编码的字节）
#   \uNNNN / \UNNNNNNNN       Unicode 码点（连续出现时一起匹配，方便处理代理对）
#   \n \r \t \\ \" \'         常见转义字符
_TOKEN_RE = re.compile(
    r"\\x[0-9a-fA-F]{2}"
    r"|(?:\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8})+"
    r"|\\n|\\r|\\t|\\\\|\\\"|\\'"
)

_SIMPLE_ESCAPES = {
    r"\n": "\n",
    r"\r": "\r",
    r"\t": "\t",
    r"\\": "\\",
    r'\"': '"',
    r"\'": "'",
}


def decode_bytes(raw: bytes, encoding: str = "auto") -> str:
    """把一段连续字节解码成字符串。

    encoding='auto'（默认）时按 UTF-8 -> GB18030 的顺序尝试严格解码：
      - 纯 ASCII 直接解；
      - UTF-8 成功就用 UTF-8（s1 这种三字节中文走这里）；
      - UTF-8 失败再试 GB18030（s 这种两字节中文走这里）；
      - 都失败才用 GB18030 容错解码，保证不抛异常。
    """
    if not raw:
        return ""
    if all(b < 0x80 for b in raw):  # 纯 ASCII，任何编码都一样
        return raw.decode("ascii")
    if encoding != "auto":  # 调用方指定了编码，尊重指定
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            return raw.decode(encoding, errors="replace")
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gb18030", errors="replace")


def _decode_unicode_seq(seq: str) -> str:
    r"""解码连续的 \uXXXX / \UXXXXXXXX，并把代理对合并成一个字符。

    例如 \ud83d\ude00 是一个 emoji（U+1F600），不能拆成两个 \ufffd。
    """
    cps = []
    for m in re.finditer(r"\\u([0-9a-fA-F]{4})|\\U([0-9a-fA-F]{8})", seq):
        cps.append(int(m.group(1) or m.group(2), 16))

    out = []
    i = 0
    while i < len(cps):
        cp = cps[i]
        # 高代理 + 低代理 -> 合并为真实码点
        if (
            0xD800 <= cp <= 0xDBFF
            and i + 1 < len(cps)
            and 0xDC00 <= cps[i + 1] <= 0xDFFF
        ):
            combined = 0x10000 + ((cp - 0xD800) << 10) + (cps[i + 1] - 0xDC00)
            out.append(chr(combined))
            i += 2
        else:
            out.append(chr(cp) if cp <= 0x10FFFF else "\ufffd")
            i += 1
    return "".join(out)


def unescape(text: str, encoding: str = "auto") -> str:
    r"""把日志里的 \xNN / \uNNNN 等转义还原成可读字符串。

    :param text: 含转义的字符串（建议用原始字符串 r"..." 传入，避免被 Python 提前转义）
    :param encoding: 'auto' 自动识别编码；也可指定 'gb18030' / 'utf-8' 等
    """
    out = []
    buf = bytearray()  # 暂存连续的 \xNN 字节
    pos = 0

    def flush_bytes():
        if buf:
            out.append(decode_bytes(bytes(buf), encoding))
            buf.clear()

    for m in _TOKEN_RE.finditer(text):
        start, end = m.span()
        if start > pos:  # 两个转义之间的普通文本
            flush_bytes()
            out.append(text[pos:start])

        token = m.group(0)
        if token.startswith(r"\x"):  # \xNN -> 累积到字节缓冲
            buf.append(int(token[2:], 16))
        else:  # \u / \U / 常见转义 -> 先把字节缓冲解码掉
            flush_bytes()
            if token.startswith((r"\u", r"\U")):
                out.append(_decode_unicode_seq(token))
            else:
                out.append(_SIMPLE_ESCAPES[token])
        pos = end

    if pos < len(text):  # 尾部普通文本
        flush_bytes()
        out.append(text[pos:])
    flush_bytes()
    return "".join(out)


# 兼容旧代码的调用名
parse_log_escapes = unescape


class _LineNumberArea(QWidget):
    """文本编辑框左侧的行号栏（给每个可见块画行号）。"""

    def __init__(self, editor):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self):
        return QSize(self._editor._line_area_width(), 0)

    def paintEvent(self, event):
        editor = self._editor
        painter = QPainter(self)
        painter.setFont(editor.font())
        painter.setPen(QColor(theme.color("key_text")))
        block = editor.firstVisibleBlock()
        top = round(editor.blockBoundingGeometry(block)
                    .translated(editor.contentOffset()).top())
        while block.isValid() and top <= event.rect().bottom():
            # 软换行时一个逻辑块会折成多个视觉行，blockBoundingRect 的高度是
            # 整块高度。若用整块高度画行号，AlignVCenter 会把号压到块中间
            # （输入区长文本「1」跑到第 3 行就是这个原因）。行号只贴首行，
            # 用单行高度算垂直居中；top 仍按整块高度推进。
            block_h = editor.blockBoundingRect(block).height()
            visual_lines = max(1, block.lineCount())
            line_h = round(block_h / visual_lines)
            painter.drawText(
                0, top, self.width() - 4, line_h,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                str(block.blockNumber() + 1))
            top += block_h
            block = block.next()
        painter.end()


class LineNumberEdit(QPlainTextEdit):
    """带左侧行号栏的纯文本编辑框，输入区和结果区共用。"""

    def __init__(self):
        super().__init__()
        self._line_area = _LineNumberArea(self)
        self.blockCountChanged.connect(self._update_line_area_width)
        self.updateRequest.connect(self._on_update_request)
        self._update_line_area_width()

    def _line_area_width(self):
        digits = max(2, len(str(max(1, self.document().blockCount()))))
        return 10 + self.fontMetrics().horizontalAdvance("9" * digits)

    def _update_line_area_width(self, *args):
        self.setViewportMargins(self._line_area_width(), 0, 0, 0)

    def _on_update_request(self, rect, dy):
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(
                0, rect.y(), self._line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_line_area_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_area.setGeometry(
            QRect(cr.left(), cr.top(), self._line_area_width(), cr.height()))


class ToolUtf8ToCnWindow(QMainWindow):
    """上方输入乱码，下方可复制的解码结果。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("乱码转中文")
        self.setGeometry(200, 200, 860, 620)
        self.setMinimumSize(640, 420)

        self._init_ui()
        self._center_on_screen()

    def _center_on_screen(self):
        """打开时居中显示到主屏幕可用区域。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setSpacing(10)
        main.setContentsMargins(16, 16, 16, 16)

        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        mono.setPointSize(10)

        # ---- 上：输入区 ----
        input_group = QGroupBox("乱码内容")
        input_layout = QVBoxLayout(input_group)
        self.input_edit = LineNumberEdit()
        self.input_edit.setFont(mono)
        self.input_edit.setPlaceholderText(
            r"在此粘贴含 \xNN、\uNNNN 等转义的乱码内容，例如：\xe4\xbd\xa0\xe5\xa5\xbd")
        input_layout.addWidget(self.input_edit)
        main.addWidget(input_group, 1)

        # ---- 中：解码 / 清理 / 复制结果 ----
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.decode_btn = QPushButton("解码")
        self.decode_btn.setFixedWidth(110)
        self.decode_btn.setMinimumHeight(36)
        self.decode_btn.clicked.connect(self._do_decode)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.setFixedWidth(110)
        self.clear_btn.setMinimumHeight(36)
        self.clear_btn.clicked.connect(self._do_clear)

        self.copy_btn = QPushButton("复制结果")
        self.copy_btn.setFixedWidth(120)
        self.copy_btn.setMinimumHeight(36)
        self.copy_btn.clicked.connect(self._do_copy)

        # 三个按钮居左对齐，右侧剩余空间统一由 stretch 吸收
        btn_row.addWidget(self.decode_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addWidget(self.copy_btn)
        btn_row.addStretch(1)
        main.addLayout(btn_row)

        # ---- 下：结果区 ----
        output_group = QGroupBox("解码结果")
        output_layout = QVBoxLayout(output_group)
        self.output_edit = LineNumberEdit()
        self.output_edit.setReadOnly(True)
        self.output_edit.setFont(mono)
        self.output_edit.setPlaceholderText("点击「解码」后，结果显示在这里...")
        output_layout.addWidget(self.output_edit)
        main.addWidget(output_group, 1)

    def _do_decode(self):
        text = self.input_edit.toPlainText()
        try:
            result = unescape(text)
        except Exception as exc:
            self.statusBar().showMessage("解码失败：%s" % exc, 8000)
            return
        self.output_edit.setPlainText(result)
        self.statusBar().showMessage(
            "解码完成（共 %d 字符）" % len(result), 3000)

    def _do_clear(self):
        self.input_edit.clear()
        self.output_edit.clear()
        self.statusBar().showMessage("已清理输入和结果", 3000)

    def _do_copy(self):
        text = self.output_edit.toPlainText()
        if not text:
            self.statusBar().showMessage("结果为空，没有内容可复制", 3000)
            return
        QGuiApplication.clipboard().setText(text)
        self.statusBar().showMessage("已复制结果到剪贴板", 3000)
