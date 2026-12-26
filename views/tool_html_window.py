# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""HTML 格式化工具窗口。

四件事：格式化排版 / 删除HTML标签（取正文） / 清理 / 复制结果。输出带 HTML
语法高亮（标签、属性名、属性值、注释、DOCTYPE 分色），注释跨多行也能正确着色。

⚠️ **排版不解析语义**：和 XML 工具同一个思路 —— 纯词法分词 + 重排标签之间的
空白缩进。文本内容（含 &amp; &quot; &apos; 这类实体）、注释、DOCTYPE、
属性引号风格一律按原文逐字保留。用 html.parser / BeautifulSoup 解析再序列化
会把实体解码、把属性引号统一、把 <br> 补成 </br>，那些都是内容改写。

比 XML 多出来的 HTML 特性：
* **空元素**（br/img/input/hr/meta/link/source/...）：本来就没有结束标签，
  不补 </br>，也不当成容器；
* **可省略结束标签**（li/p/td/tr/dt/dd/option...）：按 HTML 的自动闭合规则
  收尾，不会因为少写 </li> 就把后面的标签全嵌套进去；
* **原文元素**（script/style/pre/textarea）：内容整段按原文照抄、绝不重新缩进
  —— pre 里的空格、JS 模板字符串里的缩进都是有意义的；
* **宽松容错**：多根片段、野生结束标签、没闭合的标签都不报错（HTML 本身就是
  容错的），只有空输入才提示。
"""
import re
from html import unescape as _decode_entities

from PySide6.QtGui import QGuiApplication, QFontDatabase
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
    QPlainTextEdit, QPushButton,
)

# 高亮器与 XML 那套配色完全一致，直接复用，避免维护两份正则
from views.tool_xml_window import XmlHighlighter

INDENT = "  "       # 每层缩进两个空格
INLINE_LIMIT = 100  # 整段行内内容短于这个长度就压成一行（<p>hello</p>）

# 空元素：没有结束标签
_VOID = frozenset({
    "area", "base", "basefont", "br", "col", "embed", "frame", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
})

# 内容按原文照抄的元素：内部空白有意义，不能重新缩进
_RAW_TEXT = frozenset({"script", "style", "pre", "textarea"})

# 「删除HTML标签」时整棵子树都丢掉的元素：脚本/样式是代码，head 里全是
# 元信息（标题、meta、link），它们都不属于「富文本显示出来的正文」。
_DROP_TEXT = frozenset({"script", "style", "head", "title", "template",
                        "noscript"})

# 块级元素：各自占一行并缩进；不在这里的（a/b/span/code/...）留在文字流里
_BLOCK = frozenset({
    "html", "head", "body", "div", "p", "section", "article", "aside",
    "header", "footer", "nav", "main", "address", "blockquote", "figure",
    "figcaption", "details", "summary", "dialog", "fieldset", "legend",
    "form", "ul", "ol", "li", "dl", "dt", "dd", "table", "caption",
    "colgroup", "col", "thead", "tbody", "tfoot", "tr", "td", "th",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "pre", "script", "style",
    "textarea", "noscript", "template", "iframe", "video", "audio",
    "canvas", "svg", "picture", "select", "option", "optgroup",
    # 头部这几个虽然是「行内内容」，但排版上必须各占一行
    "meta", "link", "base", "title",
})

# 没写结束标签也合法：新开同类标签时，前面那个自动收尾
_AUTO_CLOSE = {
    "li": {"li"},
    "dt": {"dt", "dd"},
    "dd": {"dt", "dd"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "tr": {"tr", "td", "th"},
    "option": {"option"},
    "optgroup": {"optgroup"},
    "thead": {"thead", "tbody", "tfoot", "tr", "td", "th"},
    "tbody": {"thead", "tbody", "tfoot", "tr", "td", "th"},
    "tfoot": {"thead", "tbody", "tfoot", "tr", "td", "th"},
}


class _Node:
    """轻量节点：只记住原文片段，不做任何实体解码。"""

    __slots__ = ("kind", "raw", "name", "open_raw", "close_raw",
                 "text_raw", "children", "block")

    def __init__(self, kind, raw=""):
        self.kind = kind          # element/text/comment/cdata/pi/doctype
        self.raw = raw            # text/comment/cdata/pi/doctype 的原文
        self.name = ""
        self.open_raw = ""        # 元素：开始标签原文（含 > 或 />）
        self.close_raw = ""       # 元素：结束标签原文（省略 / 空元素为空）
        self.text_raw = ""        # script/style/pre/textarea 的内容原文
        self.children = []
        self.block = False        # 由 _mark_blocks() 预计算：是否独立成行


# 词法：按 < 开头逐个识别。顺序有意义 —— 注释/CDATA/DOCTYPE 必须在普通标签
# 之前，否则 <!-- 会被当成名为「!--」的标签。
_TOKEN = re.compile(
    r"(?P<comment><!--.*?-->)"
    r"|(?P<cdata><!\[CDATA\[.*?\]\]>)"
    r"|(?P<doctype><!DOCTYPE[^>]*>)"
    r"|(?P<pi><\?.*?\?>)"
    r"|(?P<close></\s*(?P<close_name>[A-Za-z][\w:.\-]*)\s*>)"
    r"|(?P<open><(?P<open_name>[A-Za-z][\w:.\-]*)"
    r"(?:[^>\"']|\"[^\"]*\"|'[^']*')*?(?P<empty>/)?>)",
    re.S | re.I,
)


def _auto_closed(new_name, top_name):
    """新开的标签是否会把栈顶那个「省略了结束标签」的元素收掉。"""
    if top_name in _AUTO_CLOSE.get(new_name, ()):
        return True
    # <div> 这类块级元素出现时，还开着的 <p> 自动收尾（HTML 里 p 不能套块级）
    return top_name == "p" and new_name in _BLOCK


def _parse(text):
    """把 HTML 切成节点树。全程只切原文：不解码实体、不合并文本、不补标签。"""
    root = _Node("root")
    stack = [root]
    lower = text.lower()
    pos, n = 0, len(text)
    while pos < n:
        lt = text.find("<", pos)
        if lt == -1:
            stack[-1].children.append(_Node("text", text[pos:]))
            break
        if lt > pos:
            stack[-1].children.append(_Node("text", text[pos:lt]))
        # 快速护栏：`<` 后面不是字母 / / ! ? 的绝不可能是标签（正文里的
        # "a < b"）。先判掉，免得让正则向前长扫 —— 大文件上的 O(n²) 卡点。
        nxt = text[lt + 1:lt + 2]
        if not nxt or not (nxt.isalpha() or nxt in "/!?"):
            stack[-1].children.append(_Node("text", "<"))
            pos = lt + 1
            continue
        m = _TOKEN.match(text, lt)
        if m is None:
            # 不是合法标签（正文里的 "a < b"）：当普通文本保留，不报错
            stack[-1].children.append(_Node("text", "<"))
            pos = lt + 1
            continue
        if m.group("comment") is not None:
            stack[-1].children.append(_Node("comment", m.group(0)))
            pos = m.end()
        elif m.group("cdata") is not None:
            stack[-1].children.append(_Node("cdata", m.group(0)))
            pos = m.end()
        elif m.group("pi") is not None:
            stack[-1].children.append(_Node("pi", m.group(0)))
            pos = m.end()
        elif m.group("doctype") is not None:
            stack[-1].children.append(_Node("doctype", m.group(0)))
            pos = m.end()
        elif m.group("close") is not None:
            name = m.group("close_name").lower()
            pos = m.end()
            idx = None
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].name == name:
                    idx = i
                    break
            if idx is None:
                # 野的结束标签：HTML 里会被忽略，这里照原样留在文本里，不丢内容
                stack[-1].children.append(_Node("text", m.group(0)))
                continue
            # 中间那些「省略了结束标签」的元素直接收尾（close_raw 留空）
            while len(stack) - 1 > idx:
                stack.pop()
            stack.pop().close_raw = m.group(0)
        else:                                   # open
            name = m.group("open_name").lower()
            while len(stack) > 1 and _auto_closed(name, stack[-1].name):
                stack.pop()
            node = _Node("element")
            node.name = name
            node.open_raw = m.group(0)
            stack[-1].children.append(node)
            pos = m.end()
            if m.group("empty") is not None or name in _VOID:
                continue                        # 自闭合 / 空元素：不进栈
            if name in _RAW_TEXT:
                # 内部整段当原文，不再分词（script 里的 "<b>" 不是标签）。
                # 节点仍然进栈，好让紧随其后的 </script> 能正常配对。
                end = lower.find("</" + name, pos)
                # find("</pre") 也会命中 "</pretend>" 的前缀 —— 浏览器的
                # RAWTEXT 只认精确的结束标签（后面必须跟空白或 >），
                # 不校验会把 </pretend>2 当结束位置，字面文本全被吞掉
                while end != -1:
                    after = lower[end + len(name) + 2:
                                  end + len(name) + 3]
                    if after == "" or after.isspace() or after == ">":
                        break
                    end = lower.find("</" + name, end + 1)
                if end == -1:
                    node.text_raw = text[pos:]
                    pos = n
                else:
                    node.text_raw = text[pos:end]
                    pos = end
                stack.append(node)
                continue
            stack.append(node)
    return root


def _collapse(text):
    """把空白压成一个空格（HTML 渲染时本来就折叠空白）。

    首尾的空白**不清洗** —— 它决定相邻行内元素之间要不要留空格。
    """
    return re.sub(r"[ \t\r\n]+", " ", text)


def _inline(node, compact=False):
    """把节点按原文拼成一行（不解释实体、不加缩进）。

    compact=True 时把文本里的空白折叠成单个空格 —— 只用于「压成一行」
    的判断和输出，绝不能用于 script/pre（那些走 text_raw 原样分支）。

    ⚠️ 用显式栈而不是递归：几千层嵌套的文档递归会直接 RecursionError。
    """
    out = []
    stack = [(node, False)]
    while stack:
        cur, closing = stack.pop()
        if cur.kind != "element":
            out.append(_collapse(cur.raw) if compact and cur.kind == "text"
                       else cur.raw)
            continue
        if cur.text_raw:
            out.append(cur.open_raw)
            out.append(cur.text_raw)
            out.append(cur.close_raw)
            continue
        if closing:
            out.append(cur.close_raw)
            continue
        out.append(cur.open_raw)
        stack.append((cur, True))
        for child in reversed(cur.children):
            stack.append((child, False))
    return "".join(out)


def _mark_blocks(root):
    """自底向上标出「要独立成行」的元素（块级，或内部套了块级东西）。

    迭代后序遍历：先在栈里排好「子节点处理完再处理父节点」，避免递归。
    """
    stack = [(c, False) for c in root.children]
    while stack:
        node, children_done = stack.pop()
        if node.kind != "element":
            continue
        if not children_done:
            stack.append((node, True))
            for child in node.children:
                stack.append((child, False))
            continue
        node.block = node.name in _BLOCK or any(c.block for c in node.children)


def _flush(run, depth, out):
    """把攒下的行内片段压成一行输出。"""
    if not run:
        return
    text = "".join(run).strip()
    run.clear()
    if text:
        out.append(INDENT * depth + text)


def _emit_block(node, depth, out, frames):
    """输出块级元素的开头，并把它的内容压成一个新的渲染帧。"""
    indent = INDENT * depth

    # script/style/pre/textarea：内容一个字符都不动 —— pre 的空格、JS 模板
    # 字符串的缩进都是有意义的，「补缩进」等于改内容。只把内容首尾那些纯
    # 空行去掉（那是排版残留；HTML 本来也会丢掉 <pre> 后的首个换行），
    # 否则每格式化一次就多一行，越排越乱。
    if node.name in _RAW_TEXT and node.text_raw:
        body = node.text_raw
        if "\n" not in body:
            out.append(indent + node.open_raw + body + node.close_raw)
            return
        lines = body.split("\n")
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        out.append(indent + node.open_raw)
        out.extend(lines)          # 原样输出，不加缩进
        if node.close_raw:
            out.append(indent + node.close_raw)
        return

    if not node.children:
        # 自闭合 <a/>：原样；省略结束标签的 <li>：也只输出开始标签
        out.append(indent + node.open_raw + node.close_raw)
        return

    if not any(c.block for c in node.children):
        # 内容全是行内东西：短就压成一行（<p>hello <b>w</b></p>），
        # 长才拆开。用折叠后的形式量长度，避免被源码换行误导。
        flat = _inline(node, compact=True)
        if "\n" not in flat and len(flat) + len(indent) <= INLINE_LIMIT:
            out.append(indent + flat.strip())
            return

    out.append(indent + node.open_raw)
    frames.append({
        "children": node.children,
        "i": 0,
        "depth": depth + 1,
        "run": [],
        # 结束标签等孩子都输出完再补（帧弹栈时写）
        "close": indent + node.close_raw if node.close_raw else "",
    })


def _render(root):
    """渲染整棵树：行内内容成组合一行，块级元素各自成块。

    ⚠️ 帧栈实现，不递归 —— 1 万行的文件不能靠递归深度换栈深度。
    """
    out = []
    frames = [{"children": root.children, "i": 0, "depth": 0, "run": [],
               "close": ""}]
    while frames:
        frame = frames[-1]
        if frame["i"] >= len(frame["children"]):
            _flush(frame["run"], frame["depth"], out)
            if frame["close"]:
                out.append(frame["close"])
            frames.pop()
            continue
        child = frame["children"][frame["i"]]
        frame["i"] += 1
        if child.kind == "text":
            if child.raw.strip():
                frame["run"].append(_collapse(child.raw))
            elif frame["run"]:
                # 行内元素之间的空白是内容（<b>a</b> <b>b</b> 中间要有空格）
                frame["run"].append(" ")
            continue
        if child.kind == "comment" and "\n" in child.raw:
            # 跨行注释单独占块、逐字保留，免得被压成一行改掉注释文字
            _flush(frame["run"], frame["depth"], out)
            out.append(INDENT * frame["depth"] + child.raw)
            continue
        if child.block:
            _flush(frame["run"], frame["depth"], out)
            _emit_block(child, frame["depth"], out, frames)
        else:
            frame["run"].append(_inline(child, compact=True))
    return out


def format_html(text):
    """只重排标签之间的空白缩进，内容（实体/注释/脚本/样式）原样保留。

    空输入抛 ValueError；HTML 本身容错，其它情况不报错。
    """
    if not text.strip():
        raise ValueError("请先在上面的文本框输入 HTML 内容")

    root = _parse(text)
    _mark_blocks(root)
    return "\n".join(_render(root)) + "\n"


def html_to_text(text):
    """删掉所有 HTML 标签，只留正文 —— 富文本 → 普通文本。

    和 format_html 的目的完全相反，所以规则也不同：

    * 标签、属性、注释、DOCTYPE、`<script>`/`<style>`/`<head>` 里的东西
      全部丢掉（那是代码和元信息，不是用户看到的文字）；
    * 块级标签各自成行、`<br>` 换行、`<td>`/`<th>` 之间留一个空格，
      这样 `<p>a</p><p>b</p>` 不会粘成「ab」，表格一行也还在同一行；
    * 实体按 HTML 的显示语义还原（`&amp;` → `&`、`&nbsp;` → 空格）——
      这一步就是要还原「屏幕上看到的样子」，和 format 的逐字保留是两件事；
    * 行内多余空白折成一个空格，空行全去掉（块级标签嵌套会堆出一堆空行）。

    空输入抛 ValueError；HTML 容错，其它情况不报错（可能返回空串 ——
    内容全是标签/脚本，交给调用方提示）。
    """
    if not text.strip():
        raise ValueError("请先在上面的文本框输入 HTML 内容")

    root = _parse(text)
    parts = []
    # 显式栈（不递归）：几千层嵌套也不会爆栈；字符串元素是「待插入的分隔符」
    stack = list(reversed(root.children))   # root 本身不是元素，直接吐它的子节点
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            parts.append(cur)
            continue
        if cur.kind == "text":
            parts.append(cur.raw)
            continue
        if cur.kind != "element":
            continue                     # 注释 / CDATA / DOCTYPE / PI
        name = cur.name
        if name in _DROP_TEXT:
            continue                     # 整棵子树都不要

        if name in ("br", "hr"):
            parts.append("\n")
            continue
        if name in ("td", "th"):
            # 单元格：内容后跟一个空格，一行里分出两列（不拆成两行）
            stack.append(" ")
            for child in reversed(cur.children):
                stack.append(child)
            continue

        block = name in _BLOCK
        if block:
            stack.append("\n")           # 块级：内容之后换行（最后才弹）
        if cur.text_raw:
            stack.append(cur.text_raw)   # pre/textarea 的正文存在这里
        else:
            for child in reversed(cur.children):
                stack.append(child)
        if block:
            stack.append("\n")           # 内容之前换行（先弹）

    text = _decode_entities("".join(parts))
    text = text.replace("\u00a0", " ")   # &nbsp; 还原成不换行空格，折成普通空格

    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\r\f\v]+", " ", line).strip()
        if line:
            lines.append(line)           # 空行全丢：块级标签层层嵌套会堆出一堆
    return "\n".join(lines)


class HtmlHighlighter(XmlHighlighter):
    """HTML 语法高亮：标签/属性/注释/DOCTYPE 的分色规则与 XML 完全一致。

    直接继承 XmlHighlighter —— 两边共用同一套正则和状态机（跨行注释靠
    previousBlockState 传递），HTML 里的 CDATA / <? ?> 分支留着也无害。
    """


class ToolHtmlWindow(QMainWindow):
    """HTML 格式化：上面输入、中间按钮、下面高亮结果。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("HTML格式化")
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

        # ---- 上：原始 HTML 输入区 ----
        input_group = QGroupBox("原始 HTML")
        input_layout = QVBoxLayout(input_group)
        self.src_edit = QPlainTextEdit()
        self.src_edit.setPlaceholderText(
            "在此粘贴 HTML 内容（可含 <!DOCTYPE>、注释、<script>/<style>）...")
        self.src_edit.setFont(mono)
        self.src_edit.setMinimumHeight(160)
        input_layout.addWidget(self.src_edit)
        main.addWidget(input_group)

        # ---- 中：四个按钮（格式化 / 去标签取正文 / 清理 / 复制） ----
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.fmt_btn = QPushButton("HTML格式化")
        self.fmt_btn.setFixedWidth(120)
        self.fmt_btn.setMinimumHeight(36)
        self.fmt_btn.clicked.connect(self._do_format)

        self.text_btn = QPushButton("删除HTML标签")
        self.text_btn.setFixedWidth(130)
        self.text_btn.setMinimumHeight(36)
        self.text_btn.clicked.connect(self._do_strip_tags)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.setFixedWidth(110)
        self.clear_btn.setMinimumHeight(36)
        self.clear_btn.clicked.connect(self._do_clear)

        self.copy_btn = QPushButton("复制结果")
        self.copy_btn.setFixedWidth(120)
        self.copy_btn.setMinimumHeight(36)
        self.copy_btn.clicked.connect(self._do_copy)

        btn_row.addWidget(self.fmt_btn)
        btn_row.addWidget(self.text_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addWidget(self.copy_btn)
        btn_row.addStretch()
        main.addLayout(btn_row)

        # ---- 下：结果输出区（带 HTML 高亮） ----
        out_group = QGroupBox("格式化结果（语法高亮）")
        out_layout = QVBoxLayout(out_group)
        self.out_edit = QPlainTextEdit()
        self.out_edit.setReadOnly(True)
        self.out_edit.setFont(mono)
        self.out_edit.setMinimumHeight(300)
        self.out_edit.setPlaceholderText(
            "点击「HTML格式化」或「删除HTML标签」后，结果显示在这里...")
        out_layout.addWidget(self.out_edit)
        self._highlighter = HtmlHighlighter(self.out_edit.document())
        main.addWidget(out_group)

    # ===================== 功能逻辑 =====================

    def _do_format(self):
        try:
            out = format_html(self.src_edit.toPlainText())
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        self.out_edit.setPlainText(out)
        # 大文件（1MB 级）也能秒出，把行数报出来，用户能确认整篇都排完了
        self.statusBar().showMessage(
            "格式化完成（缩进 %d 空格，共 %d 行）"
            % (len(INDENT), out.count("\n")), 5000)

    def _do_strip_tags(self):
        """删掉所有 HTML 标签，把正文（普通文本）显示在结果框。"""
        try:
            out = html_to_text(self.src_edit.toPlainText())
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        if not out:
            # 没正文时清空，别把上一次的格式化结果留着让人误解
            self.out_edit.clear()
            self.statusBar().showMessage(
                "没有可提取的正文（内容可能全是标签、脚本或样式）", 6000)
            return
        self.out_edit.setPlainText(out)
        self.statusBar().showMessage(
            "已删除全部 HTML 标签（共 %d 行，%d 字）"
            % (out.count("\n") + 1, len(out)), 5000)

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
