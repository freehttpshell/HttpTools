# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""XML 格式化工具窗口。

三件事：格式化排版 / 清理 / 复制结果。输出带 XML 语法高亮（标签、
属性名、属性值、注释、CDATA、处理指令分色），注释和 CDATA 跨多行
也能正确着色 —— 高亮器跨块记录状态，不是逐行无脑扫。

⚠️ **排版不解析语义**：这里只用词法分词 + 重排标签之间的空白缩进，
文本内容（含 &amp; &lt; &quot; &apos; 这类实体）、注释、CDATA、
处理指令一律按原文逐字保留。

为什么不用 xml.etree / minidom：它们是「解析 → 建树 → 再序列化」，
往返一次必丢信息 —— &quot; 会被解码成真引号 " 再输出（因为文本节点里
的引号不需要转义），&apos; 变 '，CDATA 变普通文本（尖括号被重新转义），
注释默认被丢、属性引号风格和空的 <a></a> 写法也会被改。
用户 2026-11-23 报的 BUG 正是这个：格式化后 &quot; &apos; 被转换了。
格式化器的职责只有「缩进对齐」，任何内容层面的改写都是 BUG。
"""
import re

from PySide6.QtGui import (
    QGuiApplication, QFontDatabase, QSyntaxHighlighter, QTextCharFormat,
    QColor,
)
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
    QPlainTextEdit, QPushButton,
)

INDENT = "  "   # 每层缩进两个空格


class _Node:
    """轻量节点：只记住原文片段，不做任何实体解码。"""

    __slots__ = ("kind", "raw", "name", "open_raw", "close_raw", "children")

    def __init__(self, kind, raw=""):
        self.kind = kind          # element/text/comment/cdata/pi/doctype
        self.raw = raw            # text/comment/cdata/pi/doctype 的原文
        self.name = ""
        self.open_raw = ""        # 元素：开始标签原文（含 > 或 />）
        self.close_raw = ""       # 元素：结束标签原文（自闭合为空）
        self.children = []


# 词法：按 < 开头逐个识别。顺序有意义 —— 注释/CDATA/处理指令/DOCTYPE
# 必须在普通标签之前，否则 <!-- 会被当成名为「!--」的标签。
_TOKEN = re.compile(
    r"(?P<comment><!--.*?-->)"
    r"|(?P<cdata><!\[CDATA\[.*?\]\]>)"
    r"|(?P<pi><\?.*?\?>)"
    r"|(?P<doctype><!DOCTYPE[^>]*>)"
    r"|(?P<close></\s*(?P<close_name>[\w:.\-]+)\s*>)"
    r"|(?P<open><(?P<open_name>[\w:.\-]+)(?:[^>\"']|\"[^\"]*\"|'[^']*')*?(?P<empty>/)?>)",
    re.S,
)


def _line_col(text, offset):
    """偏移量 -> (行号, 列号)，都从 1 开始。"""
    lineno = text.count("\n", 0, offset) + 1
    last_nl = text.rfind("\n", 0, offset)
    colno = offset - last_nl
    return lineno, colno


def _error(text, offset, detail):
    """统一构造带行列 + 出错行原文的 ValueError（和原来 ET 的提示口径一致）。"""
    lineno, colno = _line_col(text, offset)
    msg = "XML 格式错误：第 %d 行 第 %d 列  %s" % (lineno, colno, detail)
    lines = text.splitlines()
    if 1 <= lineno <= len(lines):
        bad_line = lines[lineno - 1]
        show = bad_line[:80] + ("..." if len(bad_line) > 80 else "")
        msg += " ｜ 出错行：%s" % show
    return ValueError(msg)


def _parse(text):
    """把 XML 切成节点树。全程只切原文，不解释实体、不合并文本。

    栈里存 (节点, 开标签偏移)：未闭合报错要用开标签的位置定位，
    固定报 1:1 的话千行文件里少个 </foo> 根本没法找。
    """
    root = _Node("root")
    stack = [(root, 0)]
    pos, n = 0, len(text)
    while pos < n:
        lt = text.find("<", pos)
        if lt == -1:
            stack[-1][0].children.append(_Node("text", text[pos:]))
            break
        if lt > pos:
            stack[-1][0].children.append(_Node("text", text[pos:lt]))
        # 快速护栏：XML 名字只能以字母/数字/_/:/./- 开头，后面接 / ! ? 的
        # 才可能是注释/CDATA/声明/结束标签。其余 `<` 一定在正文里，先判掉
        # 省得让正则向前长扫（大文件上的 O(n²) 卡点）。
        nxt = text[lt + 1:lt + 2]
        if not nxt or not (nxt.isalnum() or nxt in "_:/.-!?"):
            stack[-1][0].children.append(_Node("text", "<"))
            pos = lt + 1
            continue
        m = _TOKEN.match(text, lt)
        if m is None:
            # 不是合法标签（比如正文里的 "a < b"）：按普通文本保留，不报错
            stack[-1][0].children.append(_Node("text", "<"))
            pos = lt + 1
            continue
        if m.group("comment") is not None:
            stack[-1][0].children.append(_Node("comment", m.group(0)))
        elif m.group("cdata") is not None:
            stack[-1][0].children.append(_Node("cdata", m.group(0)))
        elif m.group("pi") is not None:
            stack[-1][0].children.append(_Node("pi", m.group(0)))
        elif m.group("doctype") is not None:
            stack[-1][0].children.append(_Node("doctype", m.group(0)))
        elif m.group("close") is not None:
            name = m.group("close_name")
            if len(stack) == 1 or stack[-1][0].name != name:
                open_name = stack[-1][0].name if len(stack) > 1 else "（无）"
                raise _error(text, lt,
                             "标签不匹配 (mismatched tag)：<%s> 与 </%s>"
                             % (open_name, name))
            node, _off = stack.pop()
            node.close_raw = m.group(0)
        else:                                    # open
            node = _Node("element")
            node.name = m.group("open_name")
            node.open_raw = m.group(0)
            stack[-1][0].children.append(node)
            if m.group("empty") is None:         # <a/> 不进栈
                stack.append((node, lt))
        pos = m.end()

    if len(stack) > 1:
        node, open_off = stack[-1]
        raise _error(text, open_off,
                     "标签未闭合：<%s> 缺少结束标签" % node.name)
    return root


def _is_block(node):
    """子节点里没有「非空白文本」→ 可以一层一行地排；否则整体保持原样。"""
    return not any(c.kind == "text" and c.raw.strip() for c in node.children)


def _inline(node):
    """把节点按原文拼成一行（用于混合内容，不加任何换行/缩进）。"""
    if node.kind == "element":
        return node.open_raw + "".join(_inline(c) for c in node.children) \
            + node.close_raw
    return node.raw


def _render(node, depth, out):
    """块级渲染：标签之间换行缩进，文本内容一个字符都不动。"""
    if node.kind != "element":
        out.append(INDENT * depth + node.raw)
        return
    if not node.children:
        # <a/> 原样一行；<a></a> 不能只输出开始标签，否则输出不可再解析
        if node.close_raw:
            out.append(INDENT * depth + node.open_raw + node.close_raw)
        else:
            out.append(INDENT * depth + node.open_raw)
        return
    if _is_block(node):
        out.append(INDENT * depth + node.open_raw)
        for child in node.children:
            # 纯空白文本在块模式下只是排版残留，丢掉重排（否则重复
            # 格式化会一行行叠加空白，越排越乱）
            if child.kind == "text" and not child.raw.strip():
                continue
            _render(child, depth + 1, out)
        out.append(INDENT * depth + node.close_raw)
    else:
        # 元素里夹着文本：整段拼回一行，文本（含实体）原样保留。
        # 文本里如果自带换行也照旧保留 —— 改它就不是「格式化」了。
        out.append(INDENT * depth + _inline(node))


def format_xml(text):
    """只重排标签之间的空白缩进，内容（实体/注释/CDATA/声明）原样保留。

    成功返回排版结果；失败抛 ValueError，带出错行列，消息里附出错行
    原文片段（截 80 字符），方便定位。
    """
    if not text.strip():
        raise ValueError("请先在上面的文本框输入 XML 内容")

    root = _parse(text)
    out = []
    try:
        for child in root.children:
            if child.kind == "text" and not child.raw.strip():
                continue                 # 顶层标签之间的空白：丢掉重排
            _render(child, 0, out)
    except RecursionError:
        # 渲染是递归的，几万层嵌套会撞 Python 递归上限。给个能看懂的提示，
        # 别把 RecursionError 的堆栈甩到用户脸上。
        raise ValueError("XML 嵌套层级过深，超出可排版范围") from None
    return "\n".join(out) + "\n"


# 高亮配色（静态色，与 JSON 工具同一套风格；不含背景，两种主题都可读）
_C_COMMENT = "#7F8C8D"     # 注释
_C_DECL = "#AA22FF"        # <?xml ...?> / <!DOCTYPE ...> / CDATA
_C_TAG = "#1C7E33"         # 标签名
_C_ATTR = "#C41A16"        # 属性名
_C_VALUE = "#164BC7"       # 属性值
_C_PUNCT = "#7F5A1E"       # <> / </> / <? ?> 等括号


def _fmt(color):
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    return f


class XmlHighlighter(QSyntaxHighlighter):
    """XML 语法高亮。

    注释和 CDATA 能跨行，所以不能只对单块跑正则：用 previousBlockState
    把「上一行结束时是否还在注释/CDATA 里」传下去，行内先收尾跨行段，
    再扫正常部分。

    ⚠️ 性能红线（2026-11-23 格式化 1MB 的 baidu.html 卡死就是这里）：
    1) 正则对象一律**模块加载时编译一次**，绝不在 highlightBlock 里现场
       new QRegularExpression —— 每编译一次是微秒级，而纯文本按字符前进的
       写法会让 1MB 文件做上百万次编译，界面直接冻住几十秒；
    2) 普通文本不要一个字符一个字符走，用 str.find("<") 整段跳过。
    改完 1MB / 1 万行的高亮从 ~50 秒降到亚秒级。
    """

    ST_NORMAL, ST_COMMENT, ST_CDATA = 0, 1, 2

    # 标签整体（括号 + 标签名 + 属性区）：<name ...>、</name>、<name/>
    _RE_TAG = QRegularExpression(
        r"(</?)([\w:.\-]+)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)(/?>)")
    _RE_PI_DOCTYPE = QRegularExpression(r"<\?[^>]*\?>|<!DOCTYPE[^>]*>")
    _RE_ATTR_NAME = QRegularExpression(r"[\w:.\-]+(?=\s*=)")
    _RE_ATTR_VALUE = QRegularExpression(r"\"[^\"]*\"|'[^']*'")

    def __init__(self, doc):
        super().__init__(doc)
        self.f_comment = _fmt(_C_COMMENT)
        self.f_decl = _fmt(_C_DECL)
        self.f_tag = _fmt(_C_TAG)
        self.f_attr = _fmt(_C_ATTR)
        self.f_value = _fmt(_C_VALUE)
        self.f_punct = _fmt(_C_PUNCT)

    # ---- 单块着色 ----

    def highlightBlock(self, text):
        state = self.previousBlockState()
        if state < 0:
            state = self.ST_NORMAL

        pos = 0
        if state == self.ST_COMMENT:
            pos = self._consume(text, 0, "-->", self.f_comment,
                                self.ST_COMMENT)
            state = self.currentBlockState()
        elif state == self.ST_CDATA:
            pos = self._consume(text, 0, "]]>", self.f_decl, self.ST_CDATA)
            state = self.currentBlockState()

        # 行内剩余部分按正常语法扫
        while pos < len(text):
            pos, state = self._scan_normal(text, pos)
        self.setCurrentBlockState(state)

    def _consume(self, text, start, closer, fmt, stay_state):
        """从 start 起找 closer：找到就染到结束符末尾并回到正常态；
        找不到整段都是该语法，保持原状态。返回新的扫描位置。"""
        end = text.find(closer, start)
        if end == -1:
            self.setFormat(start, len(text) - start, fmt)
            self.setCurrentBlockState(stay_state)
            return len(text)
        length = end + len(closer) - start
        self.setFormat(start, length, fmt)
        self.setCurrentBlockState(self.ST_NORMAL)
        return end + len(closer)

    def _scan_normal(self, text, pos):
        """处理 pos 之后的第一段语法。返回 (新位置, 新状态)。

        普通文本整段跳过（直接跳到下一个 <），不要按字符挪 —— 那是
        1MB 文件卡死的另一个原因。
        """
        lt = text.find("<", pos)
        if lt == -1:
            return len(text), self.ST_NORMAL
        if lt > pos:
            return lt, self.ST_NORMAL        # 中间全是普通文本，不上色

        # 快速护栏：`<` 后面不是字母 / / ! ? 的，绝不可能是标签
        # （正文里的 "a < b"、数学比较式都走这条），直接跳过，省掉一次
        # 向前长扫的正则匹配
        nxt = text[pos + 1:pos + 2]
        if not nxt or not (nxt.isalpha() or nxt in "/!?"):
            return pos + 1, self.ST_NORMAL

        # 1) 注释
        if text.startswith("<!--", pos):
            new_pos = self._consume(text, pos, "-->", self.f_comment,
                                    self.ST_COMMENT)
            return new_pos, self.currentBlockState()

        # 2) CDATA
        if text.startswith("<![CDATA[", pos):
            new_pos = self._consume(text, pos, "]]>", self.f_decl,
                                    self.ST_CDATA)
            return new_pos, self.currentBlockState()

        # 3) 处理指令 / DOCTYPE（单行整段）
        m = self._match_at(text, pos, self._RE_PI_DOCTYPE)
        if m is not None:
            self.setFormat(pos, m.capturedLength(), self.f_decl)
            return pos + m.capturedLength(), self.ST_NORMAL

        # 4) 标签
        m = self._match_at(text, pos, self._RE_TAG)
        if m is not None:
            self._color_tag(pos, m)
            return pos + m.capturedLength(), self.ST_NORMAL

        # 5) 不是标签（正文里的 "a < b"）：越过这个 < 继续找
        return pos + 1, self.ST_NORMAL

    @staticmethod
    def _match_at(text, pos, rx):
        """只认正好从 pos 开始的匹配（正则对象传进来，别在这里编译）。"""
        m = rx.match(text, pos)
        return m if m.hasMatch() and m.capturedStart() == pos else None

    def _color_tag(self, base, m):
        """标签内部上色：括号、标签名、属性名、属性值各归各色。"""
        # 捕获组：1 开括号 / 2 标签名 / 3 属性区 / 4 闭括号
        self.setFormat(base + m.capturedStart(1), len(m.captured(1)),
                       self.f_punct)
        self.setFormat(base + m.capturedStart(2), len(m.captured(2)),
                       self.f_tag)
        attrs = m.captured(3)
        if attrs:
            attr_start = base + m.capturedStart(3)
            # 属性区里再拆 属性名 / 属性值（正则用类属性，不现场构造）
            it = self._RE_ATTR_NAME.globalMatch(attrs)
            while it.hasNext():
                am = it.next()
                self.setFormat(attr_start + am.capturedStart(),
                               am.capturedLength(), self.f_attr)
            it = self._RE_ATTR_VALUE.globalMatch(attrs)
            while it.hasNext():
                am = it.next()
                self.setFormat(attr_start + am.capturedStart(),
                               am.capturedLength(), self.f_value)
        self.setFormat(base + m.capturedStart(4), len(m.captured(4)),
                       self.f_punct)


class ToolXmlWindow(QMainWindow):
    """XML 格式化：上面输入、中间按钮、下面高亮结果。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("XML格式化")
        self.setGeometry(200, 200, 860, 620)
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

        # ---- 上：原始 XML 输入区 ----
        input_group = QGroupBox("原始 XML")
        input_layout = QVBoxLayout(input_group)
        self.src_edit = QPlainTextEdit()
        self.src_edit.setPlaceholderText(
            "在此粘贴 XML 内容（可含 <?xml ?> 声明、注释、CDATA）...")
        self.src_edit.setFont(mono)
        self.src_edit.setMinimumHeight(160)
        input_layout.addWidget(self.src_edit)
        main.addWidget(input_group)

        # ---- 中：三个按钮 ----
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.fmt_btn = QPushButton("XML格式化")
        self.fmt_btn.setFixedWidth(120)
        self.fmt_btn.setMinimumHeight(36)
        self.fmt_btn.clicked.connect(self._do_format)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.setFixedWidth(110)
        self.clear_btn.setMinimumHeight(36)
        self.clear_btn.clicked.connect(self._do_clear)

        self.copy_btn = QPushButton("复制结果")
        self.copy_btn.setFixedWidth(120)
        self.copy_btn.setMinimumHeight(36)
        self.copy_btn.clicked.connect(self._do_copy)

        btn_row.addWidget(self.fmt_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addWidget(self.copy_btn)
        btn_row.addStretch()
        main.addLayout(btn_row)

        # ---- 下：结果输出区（带 XML 高亮） ----
        out_group = QGroupBox("格式化结果（语法高亮）")
        out_layout = QVBoxLayout(out_group)
        self.out_edit = QPlainTextEdit()
        self.out_edit.setReadOnly(True)
        self.out_edit.setFont(mono)
        self.out_edit.setMinimumHeight(300)
        self.out_edit.setPlaceholderText("点击「XML格式化」后，结果显示在这里...")
        out_layout.addWidget(self.out_edit)
        self._highlighter = XmlHighlighter(self.out_edit.document())
        main.addWidget(out_group)

    # ===================== 功能逻辑 =====================

    def _do_format(self):
        try:
            out = format_xml(self.src_edit.toPlainText())
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        self.out_edit.setPlainText(out)
        self.statusBar().showMessage("格式化完成（缩进 %d 空格）"
                                     % len(INDENT), 3000)

    def _do_clear(self):
        self.src_edit.clear()
        self.out_edit.clear()
        self.statusBar().showMessage("已清理输入和结果", 3000)

    def _do_copy(self):
        text = self.out_edit.toPlainText()
        if not text:
            self.statusBar().showMessage("结果为空，没有内容可复制", 3000)
            return
        QGuiApplication.clipboard().setText(text)
        self.statusBar().showMessage("已复制结果到剪贴板", 3000)
