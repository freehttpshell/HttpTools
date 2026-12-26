#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""带「括号折叠」「行号栏」和「查找条」的文本编辑器。

两处使用：

1. **响应 Body**（只读展示）：折叠区间由 ResponseBodyView 在内容
   就绪后注入（JSON 解析成功 / HTML 才给），查找条负责 Ctrl+F。

2. **请求 Body 的 JSON 页**（可编辑）：每次文本变化由 RequestTab
   重算折叠区间（sync_edit_ranges），不要求 JSON 合法 —— 只认
   「行尾 { [ / 行首 } ]」的缩进结构；行数没变时保留已折叠状态。

折叠的交互：左侧一列圆圈标记，点 [-] 把一个括号/标签块的内容收起来，
点 [+]（或行尾的「 ...}」）展开 —— 就是 JSON 查看器里那种通用交互。
查找条（响应 Body 用）：Ctrl+F 呼出，Enter 向下、Shift+Enter 向上，
循环查找并显示「第 n / 共 m 处」。

折叠的实现走 QTextBlock.setVisible()：QPlainTextEdit 的布局会跳过
不可见块，这是 Qt 官方支持的隐藏方式（QPlainTextDocumentLayout）。
"""

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QPainter, QPalette, QTextCursor, QTextDocument,
)
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget, QPlainTextEdit,
)

from utils import theme

# 折叠栏宽度：一个 12px 圆圈 + 两侧各 3px 留白
GUTTER_WIDTH = 18

# 编辑态缩进：Tab / Shift+Tab 一次加减 4 个空格。
# 用空格而不是 \t：JSON 里混入制表符会让高亮/校验的列号对不上，
# 而且 \t 在不同编辑器里宽度不一（现状「一个退格跳 10 格」就是它）。
INDENT_TEXT = "    "
INDENT_WIDTH = 4

# 「块结束」的判定：这些行首字符说明上一层的块在这里闭合
_CLOSE_PREFIXES = ("}", "]", "</")

# 「块开始」的判定：这些行尾字符说明后面跟着缩进更深的内容
_OPEN_SUFFIXES = ("{", "[", ">")


# ---------------------------------------------------------------- 纯函数

def compute_fold_ranges(text):
    """按缩进层级算出可折叠区间。返回 {起始行号: (起始行号, 结束行号)}。

    规则（对缩进排版都成立，不管是 JSON 的大括号还是 HTML 的标签）：
    - 一行以 { [ > 结尾（且不是 </ 开头的闭标签）→ 块开始
    - 之后出现以 } ] </ 开头、缩进回到同一层的行 → 块在这行结束
    - 起止之间至少隔一行（中间真有内容）才算可折叠
    - 没闭合的块（残缺内容）直接丢弃，不给标记

    ⚠️ 中间夹着的空行不影响判定（空行没有缩进，直接跳过）。
    """
    ranges = {}
    if not text:
        return ranges
    stack = []          # [(indent, line_no), ...] 还没闭合的块
    for i, line in enumerate(text.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        indent = len(line) - len(line.lstrip(" "))

        if stripped.startswith(_CLOSE_PREFIXES):
            # 闭合行：先把缩进比它深的未闭合块扔掉（残缺内容），
            # 再看栈顶是不是正好这一层的开始
            while stack and stack[-1][0] > indent:
                stack.pop()
            if stack and stack[-1][0] == indent:
                start = stack.pop()[1]
                if i > start + 1:                     # 中间真有内容
                    ranges[start] = (start, i)
            continue

        if stripped.endswith(_OPEN_SUFFIXES):
            stack.append((indent, i))
    return ranges


# ---------------------------------------------------------------- 编辑器

class FoldableTextEdit(QPlainTextEdit):
    """带折叠栏的 QPlainTextEdit。折叠状态由外部通过
    set_fold_ranges() 注入（文本内容怎么排版是调用方的事）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ranges = {}       # 行号 -> (起, 止)
        self._folded = set()    # 已折叠块的起始行号
        self._hover_line = -1   # 折叠栏悬停行（画高亮圈用）
        # 编辑态同步用（见 sync_edit_ranges）：记录上次同步时的文档行数
        self._last_block_count = self.document().blockCount()

        self._gutter = _FoldGutter(self)
        self._line_area = _LineNumberArea(self)
        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._update_gutter)
        self._update_gutter_width()
        # 当前行高亮要跟着光标走（查找命中也会挪光标）
        self.cursorPositionChanged.connect(self._line_area.update)
        # 悬停「 ...}」要变手型：不开跟踪的话，鼠标移动事件只在
        # 按着键拖动时才来（viewport 默认 mouseTracking=False）
        self.viewport().setMouseTracking(True)
        # 文档里历史遗留的 \t（服务端返回、别人粘贴的）也按 4 空格宽显示，
        # 不再出现「一个 tab 跳十来格」的观感
        self.setTabStopDistance(
            max(1, QFontMetrics(self.font()).horizontalAdvance(INDENT_TEXT)))

    # ---- 缩进键：Tab / Shift+Tab / Backspace ----

    def keyPressEvent(self, event):
        """编辑 JSON 时 Tab 缩进、退格反缩进，都按 4 空格、支持多行。

        - Tab：选中多行 → 每行行首加 4 空格（**不替换选区**）；
          没选中 → 光标处插 4 空格。
        - Shift+Tab：选中多行 → 每行行首最多减 4 空格；没选中 → 当前行减。
        - Backspace：选中多行 → 等同于 Shift+Tab（整批退格）；
          光标在行首空白里 → 一次删最多 4 个空格；其余照默认删一个字符。

        ⚠️ 必须 `event.accept()`：Shift+Tab 在 Qt 里默认是「焦点切到上一个
        控件」的快捷键，只 `return` 不 accept 时系统会接着处理，表现为
        内容像被「吃掉」/焦点跑掉。Ctrl/Meta 组合留给系统（复制粘贴等）。
        """
        key = event.key()
        mods = event.modifiers()
        nav = mods & (Qt.KeyboardModifier.ControlModifier
                      | Qt.KeyboardModifier.MetaModifier)
        # ⚠️ 真实键盘里 Shift+Tab 的 key() 在部分平台/Qt 版本上报
        # Key_Backtab（不是 Key_Tab 带 Shift），旧代码只认 Key_Tab，
        # 于是落到 super() 变成「焦点切到上一个控件」——用户看到的就是
        # 缩不回去 / 内容像被吃掉。两种都要接管。
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not nav:
            outdent = (key == Qt.Key.Key_Backtab
                       or bool(mods & Qt.KeyboardModifier.ShiftModifier))
            self._indent_lines(-1 if outdent else 1)
            event.accept()
            return
        if key == Qt.Key.Key_Backspace and not nav:
            cur = self.textCursor()
            if cur.hasSelection() and self._selection_spans_lines(cur):
                self._indent_lines(-1)
                event.accept()
                return
            if self._delete_leading_spaces(cur):
                event.accept()
                return
        super().keyPressEvent(event)

    @staticmethod
    def _selection_spans_lines(cur):
        """选区是否跨了两行以上。选区正好停在下一行行首不算跨行。"""
        doc = cur.document()
        start = doc.findBlock(cur.selectionStart())
        end = doc.findBlock(cur.selectionEnd())
        if (start.isValid() and end.isValid() and end != start
                and cur.selectionEnd() == end.position()):
            end = end.previous()
        return (start.isValid() and end.isValid()
                and start.blockNumber() < end.blockNumber())

    def _delete_leading_spaces(self, cur):
        """退格时若光标左侧（到行首）全是空格，一次删掉最多 4 个。

        这样连按退格能 4 格一档退出缩进；普通文字里的退格仍删一个字符，
        不会把 JSON 的值删掉一大截。
        """
        if cur.hasSelection():
            return False
        block = cur.block()
        col = cur.position() - block.position()
        if col <= 0:
            return False
        left = block.text()[:col]
        spaces = len(left) - len(left.lstrip(" "))
        if spaces != col:            # 左边有非空格字符：交给默认行为
            return False
        cur.beginEditBlock()
        for _ in range(min(INDENT_WIDTH, spaces)):
            cur.deletePreviousChar()
        cur.endEditBlock()
        return True

    def _indent_lines(self, delta):
        """选中区涉及的每一行行首加/减 4 空格；整批操作算一次撤销。

        ⚠️ 全程只用 self.textCursor() 这一个 cursor（不再另造
        QTextCursor(block)）。另造的 cursor 与 edit block / 选区重设叠加时
        会在真实按键路径上错位，Shift+Tab 表现为删掉整段内容。
        """
        cur = self.textCursor()
        doc = cur.document()
        had_selection = cur.hasSelection()
        lo = hi = None
        if had_selection:
            s, e = cur.selectionStart(), cur.selectionEnd()
            b1 = doc.findBlock(s)
            b2 = doc.findBlock(e)
            if b2.isValid() and b2 != b1 and e == b2.position():
                b2 = b2.previous()
            if not b1.isValid() or not b2.isValid():
                return
            lo, hi = b1.blockNumber(), b2.blockNumber()
        else:
            lo = hi = cur.block().blockNumber()
        if hi < lo:
            return

        cur.beginEditBlock()
        if had_selection:
            # 从后往前：后面的增删不影响前面的行号；setPosition 会清掉旧选区，
            # 所以每次都先定位到行首再动手，绝不让选区参与删除。
            for line_no in range(hi, lo - 1, -1):
                self._indent_block(cur, line_no, delta)
        else:
            # 没选中：Tab 在光标处插 4 空格；Shift+Tab 退当前行
            if delta > 0:
                cur.insertText(INDENT_TEXT)
            else:
                self._indent_block(cur, lo, -1)
        cur.endEditBlock()

        if had_selection:
            # 文档已变，按行号重新选中同一批行，方便连按继续缩进。
            # ⚠️ end 取到「最后一行文本末尾」（不含换行）：若用
            # position()+length() 会落到文档末尾，下次 findBlock 拿不到
            # 有效块 → 选区丢失，连按 Tab 只缩了第一行。
            first = doc.findBlockByNumber(lo)
            last = doc.findBlockByNumber(hi)
            if first.isValid() and last.isValid():
                keep = QTextCursor(doc)
                keep.setPosition(first.position())
                keep.setPosition(last.position() + len(last.text()),
                                 QTextCursor.MoveMode.KeepAnchor)
                self.setTextCursor(keep)

    @staticmethod
    def _indent_block(cur, line_no, delta):
        """单行加/减 4 空格。空行跳过；反缩进只删行首空格，绝不碰内容。"""
        doc = cur.document()
        block = doc.findBlockByNumber(line_no)
        if not block.isValid() or not block.text().strip():
            return
        start = block.position()
        if delta > 0:
            cur.setPosition(start)
            cur.insertText(INDENT_TEXT)
            return
        # ⚠️ 显式选中「行首的 n 个空格」再删，范围锁死在空白里：
        # 绝不可能因为选区/列宽错位而吃掉 JSON 的值。
        # 旧写法 setPosition(start)+deleteChar() 依赖「光标在行首且
        # 右边一定是空格」，一旦 start 落在非空格处就会删到内容。
        n = min(INDENT_WIDTH, len(block.text()) - len(block.text().lstrip(" ")))
        if n <= 0:
            return
        cur.setPosition(start)
        cur.setPosition(start + n, QTextCursor.MoveMode.KeepAnchor)
        cur.removeSelectedText()

    # ---- 对外 ----
    def set_fold_ranges(self, ranges, keep_folded=False):
        """注入新的可折叠区间。

        keep_folded=False（响应 Body 的用法）：先展开所有已折叠的块。
        keep_folded=True（请求 Body 的编辑态用法）：仍然有效的折叠
        原样保留；区间失效（行没了 / 起止变了）的先把被藏的块显回来
        再丢弃 —— 否则内容一改，被折叠的行会永远看不见。
        """
        new_ranges = dict(ranges or {})
        if keep_folded and self._folded:
            for line_no in list(self._folded):
                old = self._ranges.get(line_no)
                if old and (line_no not in new_ranges
                            or new_ranges[line_no] != old):
                    self._set_range_visible(old[0], old[1], True)
                    self._folded.discard(line_no)
            self._folded &= set(new_ranges)
        else:
            for line_no in list(self._folded):
                start, end = self._ranges[line_no]
                self._set_range_visible(start, end, True)
            self._folded.clear()
        self._ranges = new_ranges
        self._last_block_count = self.document().blockCount()
        self._update_gutter_width()
        self._gutter.update()
        self._line_area.update()

    def sync_edit_ranges(self, ranges):
        """编辑态同步（请求 Body 的 JSON 页用）：文本每次变化后重算区间。

        行数没变 → 行号没有漂移，保留已折叠状态（改改键名、改个值
        不至于把折叠全抖开）；行数变了（增删了行）→ 行号整体对不上，
        全部展开。这样「折叠是否保留」只取决于一行硬标准，不会把
        折叠保到错误的行上。
        """
        same = self.document().blockCount() == self._last_block_count
        self.set_fold_ranges(ranges, keep_folded=same)

    def has_folds(self):
        return bool(self._ranges)

    def is_foldable(self, line_no):
        return line_no in self._ranges

    def toggle_fold(self, line_no):
        """折叠/展开一个块。折叠时光标在块里要先挪到块首行，
        免得跟着藏进看不见的地方；展开时不动光标（选区要保住）。"""
        if line_no not in self._ranges:
            return
        start, end = self._ranges[line_no]
        folding = line_no not in self._folded

        if folding:
            cur = self.textCursor()
            cur_line = cur.blockNumber()
            if start < cur_line <= end:
                cur.movePosition(QTextCursor.MoveOperation.Start,
                                 QTextCursor.MoveMode.MoveAnchor)
                cur.movePosition(QTextCursor.MoveOperation.NextBlock,
                                 QTextCursor.MoveMode.MoveAnchor, start)
                self.setTextCursor(cur)
            self._folded.add(line_no)
            self._set_range_visible(start, end, False)
        else:
            self._folded.discard(line_no)
            self._set_range_visible(start, end, True)
            # 展开父块时，里面嵌套的已折叠子块要继续保持折叠
            for other, (s2, e2) in self._ranges.items():
                if other in self._folded and s2 >= start and e2 <= end:
                    self._set_range_visible(s2, e2, False)

        self._relayout()
        self._gutter.update()
        self._line_area.update()

    def ensure_line_visible(self, line_no):
        """查找用：目标行在折叠块里就把沿途的折叠都展开。"""
        changed = True
        while changed:
            changed = False
            for line, (start, end) in self._ranges.items():
                if line in self._folded and start <= line_no <= end:
                    self.toggle_fold(line)      # toggle 会展开并递归处理
                    changed = True
                    break

    def folded_suffix(self, line_no):
        """折叠行末尾要补的提示文本，如 ' ...}' / ' ...]' / ' ...</div>'。

        ⚠️ **不改文档内容**，只是绘制时画在行尾 —— 复制、搜索、
        下载拿到的仍然是服务端原文。未折叠/取不到闭合行时返回空串。
        """
        if line_no not in self._folded:
            return ""
        rng = self._ranges.get(line_no)
        if not rng:
            return ""
        close_block = self.document().findBlockByNumber(rng[1])
        if not close_block.isValid():
            return ""
        close = close_block.text().strip()
        # 闭合行常常带逗号（"  },"）：省略号后面跟「,」看着别扭，
        # 去掉 —— 只影响提示文字，文档原文不动
        if close.endswith(","):
            close = close[:-1].rstrip()
        return (" ..." + close) if close else ""

    def paintEvent(self, event):
        """在折叠行的文字末尾补画「 ...}」这样的提示。

        画在 viewport 上（super() 之后），用光标矩形定位行尾：
        cursorRect 给的是视口坐标，已经算进滚动偏移，横向滚动也对。
        """
        super().paintEvent(event)
        if not self._folded:
            return
        painter = QPainter(self.viewport())
        painter.setFont(self.font())
        painter.setPen(QColor(theme.color("key_text")))
        for line_no in sorted(self._folded):
            rect = self._suffix_rect(line_no)
            if rect.isNull():
                continue
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.folded_suffix(line_no))

    def _suffix_rect(self, line_no):
        """折叠行行尾提示所占的矩形（视口坐标）。不显示时返回空 QRect。

        绘制和点击命中都用它 —— 一处算出来，不会画在 A 处却要
        点 B 处才响应。
        """
        block = self.document().findBlockByNumber(line_no)
        if not block.isValid() or not block.isVisible():
            return QRect()          # 被外层折叠藏起来的行不画
        suffix = self.folded_suffix(line_no)
        if not suffix:
            return QRect()
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        line_rect = self.cursorRect(cursor)
        width = self.fontMetrics().horizontalAdvance(suffix)
        return QRect(line_rect.right() + 5, line_rect.top(),
                     width, line_rect.height())

    def _folded_at(self, pos):
        """视口坐标 pos 落在哪个折叠行的「 ...}」上？没有返回 -1。"""
        for line_no in self._folded:
            if self._suffix_rect(line_no).contains(pos):
                return line_no
        return -1

    def expand_all(self):
        """展开所有折叠（搜索兜底用：QTextDocument.find 会跳过隐藏块，
        匹配全被折起来时只能先展开再找）。"""
        self.set_fold_ranges(self._ranges)

    # ---- 内部 ----

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_gutter()

    def _place_gutter(self):
        """把行号栏、折叠栏摆到视口左边的留白处（行号在左，折叠在右）。

        ⚠️ **子控件不会自己布局**：QPlainTextEdit 不管自己的任意子控件，
        不在 resizeEvent（和视口边距变化）里手动 setGeometry 的话，
        子控件的尺寸是默认的 0/残缺，画了也看不见 —— 这是「圆圈不出现」
        的根因。经典行号栏（Code Editor 示例）也是这么摆的。
        """
        cr = self.contentsRect()
        w_line = self._line_area_width()
        self._line_area.setGeometry(
            QRect(cr.left(), cr.top(), w_line, cr.height()))
        self._gutter.setGeometry(
            QRect(cr.left() + w_line, cr.top(),
                  self._gutter_width(), cr.height()))

    # ---- 鼠标 ----

    def mousePressEvent(self, event):
        """点行尾的「 ...}」= 点前面的 [+]，把这块展开。

        ⚠️ 这里拿到的是**视口坐标**（QAbstractScrollArea 把 viewport
        的事件转进来时坐标不动），和 cursorRect/_suffix_rect 同一套，
        不需要再换算。
        """
        if event.button() == Qt.MouseButton.LeftButton:
            line_no = self._folded_at(event.position().toPoint())
            if line_no >= 0:
                self.toggle_fold(line_no)
                self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # 悬停在「 ...}」上换手型：告诉用户这里能点
        if self._folded and self._folded_at(event.position().toPoint()) >= 0:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            # ⚠️ 显式设回 IBeam，不能 unsetCursor()：unset 会把
            # QPlainTextEdit 自带的文本光标一起清掉，变成普通箭头
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        super().leaveEvent(event)

    def _set_range_visible(self, start, end, visible):
        doc = self.document()
        for n in range(start + 1, end + 1):
            doc.findBlockByNumber(n).setVisible(visible)

    def _relayout(self):
        """块可见性变了之后催布局重算（Qt 不会自己发现）。"""
        self.document().documentLayout().requestUpdate()
        self.viewport().update()

    def _gutter_width(self):
        return GUTTER_WIDTH if self._ranges else 0

    def _line_area_width(self):
        """行号栏宽度：按当前行数最多的位数算，空文档（占位提示态）不显示。"""
        doc = self.document()
        if doc.isEmpty():
            return 0
        digits = max(2, len(str(max(1, doc.blockCount()))))
        return 12 + self.fontMetrics().horizontalAdvance("9" * digits)

    def _update_gutter_width(self, *args):
        self.setViewportMargins(
            self._line_area_width() + self._gutter_width(), 0, 0, 0)
        self._place_gutter()

    def _update_gutter(self, rect, dy):
        if dy:
            self._line_area.scroll(0, dy)
            self._gutter.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(),
                                   rect.height())
            self._gutter.update(0, rect.y(), self._gutter.width(),
                                rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_width()

    def _gutter_line_at(self, y):
        """折叠栏上的 y 坐标 -> 对应的文本行号（不可折叠返回 -1）。"""
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block)
                    .translated(self.contentOffset()).top())
        while block.isValid():
            height = round(self.blockBoundingRect(block).height())
            if block.isVisible() and top <= y < top + height:
                n = block.blockNumber()
                return n if n in self._ranges else -1
            top += height
            block = block.next()
        return -1


class _LineNumberArea(QWidget):
    """行号栏：给每个可见块画行号，光标所在行加深。

    行号跟着**块**走而不是跟着屏幕走：折叠掉的块不可见就不画，
    所以折叠块之间不会出现「跳号」的错觉 —— 显示的行号永远是
    服务端原文的真实行号，复制/对照日志都直接能用。
    """

    def __init__(self, editor):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self):
        return QSize(self._editor._line_area_width(), 0)

    def paintEvent(self, event):
        editor = self._editor
        if editor.document().isEmpty():
            return
        painter = QPainter(self)
        painter.setFont(editor.font())
        pen_normal = QColor(theme.color("key_text"))
        pen_current = QColor(theme.color("val_text"))
        font_current = QFont(editor.font())
        font_current.setBold(True)

        current = editor.textCursor().blockNumber()
        block = editor.firstVisibleBlock()
        top = round(editor.blockBoundingGeometry(block)
                    .translated(editor.contentOffset()).top())
        while block.isValid() and top <= event.rect().bottom():
            height = round(editor.blockBoundingRect(block).height())
            if block.isVisible():
                n = block.blockNumber()
                if n == current:
                    painter.setPen(pen_current)
                    painter.setFont(font_current)
                else:
                    painter.setPen(pen_normal)
                    painter.setFont(editor.font())
                painter.drawText(
                    0, top, self.width() - 6, height,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    str(n + 1))
            top += height
            block = block.next()


class _FoldGutter(QWidget):
    """左侧折叠栏：给每个可折叠块画 [-]/[+] 圆圈，点了切换折叠。"""

    def __init__(self, editor):
        super().__init__(editor)
        self._editor = editor
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)      # hover 高亮要跟鼠标

    def sizeHint(self):
        return QSize(self._editor._gutter_width(), 0)

    # ---- 画 ----

    def paintEvent(self, event):
        editor = self._editor
        if not editor._ranges:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        border = theme.color("hover_border")
        glyph = theme.color("key_text")
        hover_bg = QColor(theme.color("drop_ok"))
        hover_bg.setAlpha(40)

        block = editor.firstVisibleBlock()
        top = round(editor.blockBoundingGeometry(block)
                    .translated(editor.contentOffset()).top())
        while block.isValid() and top <= event.rect().bottom():
            height = round(editor.blockBoundingRect(block).height())
            if block.isVisible():
                n = block.blockNumber()
                if n in editor._ranges:
                    folded = n in editor._folded
                    center_y = top + height // 2
                    self._draw_marker(painter, center_y, folded,
                                      hover_bg if n == editor._hover_line
                                      else None, border, glyph)
            top += height
            block = block.next()

    def _draw_marker(self, painter, center_y, folded, bg, border, glyph):
        cx = self.width() // 2
        r = 6
        painter.setPen(Qt.PenStyle.NoPen)
        if bg is not None:
            painter.setBrush(bg)
            painter.drawEllipse(cx - r - 2, center_y - r - 2,
                                (r + 2) * 2, (r + 2) * 2)
        painter.setBrush(self.palette().color(QPalette.ColorRole.Base))
        painter.setPen(border)
        painter.drawEllipse(cx - r, center_y - r, r * 2, r * 2)
        # 圈里的 - / +：两段短线
        pen_width = 1.4
        painter.setPen(glyph)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setRenderHint(QPainter.Antialiasing, True)
        from PySide6.QtGui import QPen
        pen = QPen(glyph)
        pen.setWidthF(pen_width)
        painter.setPen(pen)
        # 横线（- 和 + 都有）
        painter.drawLine(cx - 3, center_y, cx + 3, center_y)
        # 竖线（只有 + 才画）
        if folded:
            painter.drawLine(cx, center_y - 3, cx, center_y + 3)

    # ---- 鼠标 ----

    def mousePressEvent(self, event):
        n = self._editor._gutter_line_at(event.position().y())
        if n >= 0:
            self._editor.toggle_fold(n)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        n = self._editor._gutter_line_at(event.position().y())
        if n != self._editor._hover_line:
            self._editor._hover_line = n
            self.update()

    def leaveEvent(self, event):
        self._editor._hover_line = -1
        self.update()
        super().leaveEvent(event)


# ---------------------------------------------------------------- 查找条

class FindBar(QWidget):
    """顶部查找条：输入即查，Enter 下一个，Shift+Enter 上一个。"""

    def __init__(self, editor, parent=None):
        super().__init__(parent)
        self._editor = editor
        self._query = ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(6)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("查找内容（Enter 下一个，Shift+Enter 上一个）")
        self.edit.setClearButtonEnabled(True)
        lay.addWidget(self.edit, 1)

        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color:#7C8DA6;")
        lay.addWidget(self.count_label)

        self.prev_btn = QToolButton()
        self.prev_btn.setText("▲")
        self.prev_btn.setToolTip("上一个 (Shift+Enter)")
        lay.addWidget(self.prev_btn)
        self.next_btn = QToolButton()
        self.next_btn.setText("▼")
        self.next_btn.setToolTip("下一个 (Enter)")
        lay.addWidget(self.next_btn)

        # ✕ 关闭按钮：查找框默认藏起来、Ctrl+F 才呼出（见 ResponseBodyView），
        # 用完就关；Esc 关输入框焦点的行为保留（close_bar 里顺带收起选区）
        self.close_btn = QToolButton()
        self.close_btn.setText("✕")
        self.close_btn.setToolTip("关闭查找框 (Esc)")
        self.close_btn.clicked.connect(self.close_bar)
        lay.addWidget(self.close_btn)

        self.edit.textChanged.connect(self._on_text_changed)
        self.edit.returnPressed.connect(self.find_next)
        self.next_btn.clicked.connect(self.find_next)
        self.prev_btn.clicked.connect(self.find_prev)
        # Esc 关闭：装在输入框上（焦点在它上面时按 Esc 才触发）
        from PySide6.QtGui import QShortcut, QKeySequence
        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.edit)
        esc.activated.connect(self.close_bar)

    # ---- 对外 ----

    def open(self):
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()
        if self._query:
            self._find(self._query, backward=False, from_scratch=True)

    def open_with(self, text):
        """呼出并把 text 预填进输入框立即查找（选中文字后按 Ctrl+F）。

        多行选区只取第一段非空文字：查找是子串匹配，把换行符
        拼进关键字几乎永远找不到。取不到有效文字（空选区/纯空白）
        就退回普通 open，不覆盖框里已有的关键字。
        """
        query = ""
        for line in (text or "").splitlines():
            line = line.strip()
            if line:
                query = line
                break
        if not query:
            self.open()
            return
        self.show()
        self.edit.setFocus()
        # setText 会触发 _on_text_changed → _find(from_scratch)，
        # 输入即查，不需要再手动调一次
        self.edit.setText(query)
        self.edit.selectAll()

    def close_bar(self):
        self.hide()
        cursor = self._editor.textCursor()
        cursor.clearSelection()
        self._editor.setTextCursor(cursor)
        self._editor.setFocus()

    # ---- 查找 ----

    def find_next(self):
        self._find(self.edit.text(), backward=False)

    def find_prev(self):
        self._find(self.edit.text(), backward=True)

    def _on_text_changed(self, text):
        self._find(text, backward=False, from_scratch=True)

    def _find(self, text, backward, from_scratch=False):
        self._query = text
        plain = self._editor.toPlainText()
        query = (text or "").strip()
        if not query:
            self.count_label.setText("")
            return

        low = plain.lower()
        q = query.lower()
        total = low.count(q)
        if total == 0:
            self.count_label.setText("未找到「%s」" % query)
            return

        flags = QTextDocument.FindFlag(0)
        if backward:
            flags |= QTextDocument.FindFlag.FindBackward

        cursor = self._editor.textCursor()
        if from_scratch:
            # 新关键字从头/尾开始找
            cursor = QTextCursor(self._editor.document())
            if backward:
                cursor.movePosition(QTextCursor.MoveOperation.End)
        elif cursor.hasSelection():
            # ⚠️ 先把光标挪到当前选区的边界：向后找从选区尾出发
            #（下一个），向前找从选区头出发（上一个）—— 不挪的话
            # backward 每次都原地命中同一个匹配，走不动
            sel_start = min(cursor.selectionStart(), cursor.selectionEnd())
            sel_end = max(cursor.selectionStart(), cursor.selectionEnd())
            cursor.setPosition(sel_end if not backward else sel_start)

        found = self._editor.document().find(query, cursor, flags)
        if found.isNull():
            # 到头了：绕回去再找一次（循环查找）
            cursor = QTextCursor(self._editor.document())
            if backward:
                cursor.movePosition(QTextCursor.MoveOperation.End)
            found = self._editor.document().find(query, cursor, flags)
        if found.isNull() and self._editor.has_folds():
            # 还是没找到而匹配数又 > 0：多半命中的都在折叠块里
            #（find 会跳过隐藏块）—— 全部展开再找最后一遍
            self._editor.expand_all()
            cursor = QTextCursor(self._editor.document())
            if backward:
                cursor.movePosition(QTextCursor.MoveOperation.End)
            found = self._editor.document().find(query, cursor, flags)
        if found.isNull():
            self.count_label.setText("未找到「%s」" % query)
            return

        # ⚠️ 先展开折叠、再设选区：ensure_line_visible 内部的 toggle_fold
        # 折叠分支会挪光标，反过来会把自己刚选中的内容清掉
        self._editor.ensure_line_visible(found.blockNumber())
        self._editor.setTextCursor(found)

        # 「第 n / 共 m 处」：数一下选中点之前有多少个匹配
        first = min(found.selectionStart(), found.selectionEnd())
        current = low.count(q, 0, first) + 1
        self.count_label.setText("%d / %d" % (current, total))
