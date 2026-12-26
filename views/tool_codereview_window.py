#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""CodeReview 风格文件对比工具。

视觉与算法思路参考开源项目 FabriceSalvaire/CodeReview（GPLv3）——Patience
算法 + 并排视图 + 中间分隔条上的差异连接色带 + 行内字符级高亮。这里用
PySide6 独立实现，不依赖 CodeReview 的任何源码与第三方库，方便和本项目的
``文件对比``（Git 风格）直接对比哪种显示效果更好。

- 差异算法：``utils.patience_diff``（纯正 Patience，Bram Cohen 版）
- 左右两侧按差异块对齐（aligned mode），行号栏显示原文件行号
- 中间分隔条用多边形色带连接左右对应的差异块（CodeReview 的招牌效果）
"""
from dataclasses import dataclass, field
import os

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontDatabase, QGuiApplication, QKeySequence,
    QPainter, QPen, QPolygonF, QShortcut, QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPlainTextEdit, QPushButton, QSplitter, QSplitterHandle,
    QVBoxLayout, QWidget,
)

from utils import icon_util
from utils.diff_engine import DiffError, format_size, read_text_file
from utils.patience_diff import opcodes as patience_opcodes


# CodeReview 原始配色（原汁原味，便于对比两种工具的观感差异）
CR_COLORS = {
    "equal":     {"bg": "#FFFFFF", "line": "#9AA7B4"},
    "insert":    {"bg": "#B4FFB4", "line": "#50D250"},   # 新增：绿
    "delete":    {"bg": "#FFA0B4", "line": "#C83C5A"},   # 删除：红
    "replace":   {"bg": "#CEE2FA", "line": "#5A82B4"},   # 修改：蓝
    "intra":     {"bg": "#8FB6EC"},                      # 行内字符差异：深蓝
    "current":   {"bg": "#FFE08A", "bar": "#E08A00"},     # 当前导航到的差异块
    "num_text":  "#5A6478",
    "num_bg":    "#F2F4F8",
}


@dataclass
class CRRow:
    """一行对齐后的显示行；占位行 text 为 None。"""
    left_text: object      # str 或 None
    right_text: object
    left_no: object        # 原文件行号（1 起），占位为 None
    right_no: object
    kind: str              # equal / insert / delete / replace
    block: int             # 所属差异块编号，-1 表示普通相同行
    left_intra: list = field(default_factory=list)    # [(start, end), ...]
    right_intra: list = field(default_factory=list)


@dataclass
class CRBlock:
    number: int
    start: int             # 起始行下标（含）
    end: int               # 结束行下标（不含）
    kind: str


def _norm(line, ignore_ws, ignore_case):
    if ignore_ws:
        line = "".join(line.split())
    if ignore_case:
        line = line.casefold()
    return line


def _intra_ranges(left_line, right_line):
    """同一差异行内，用 Patience 对字符求真正不同的字符区间。"""
    if not left_line or not right_line:
        return [], []
    # 超长行跳过字符级 diff，只保留整行块背景，避免卡顿。
    if len(left_line) > 2000 or len(right_line) > 2000:
        return [], []
    left_ranges, right_ranges = [], []
    for tag, i0, i1, j0, j1 in patience_opcodes(list(left_line),
                                                list(right_line)):
        if tag == "equal":
            continue
        if i1 > i0:
            left_ranges.append((i0, i1))
        if j1 > j0:
            right_ranges.append((j0, j1))
    return left_ranges, right_ranges


def build_cr_model(left_lines, right_lines, ignore_ws=False,
                   ignore_case=False, inline=True):
    """把两侧行列表转成对齐的显示模型 ``(rows, blocks)``。

    每个 opcode 段生成一组左右配对行；行数不一致时用占位行补齐，使左右
    文档行数完全相同（CodeReview 的 aligned mode），对应差异块天然对齐。
    """
    key_a = [_norm(x, ignore_ws, ignore_case) for x in left_lines]
    key_b = [_norm(x, ignore_ws, ignore_case) for x in right_lines]
    rows = []
    blocks = []

    for tag, i0, i1, j0, j1 in patience_opcodes(key_a, key_b):
        seg_a = list(range(i0, i1))
        seg_b = list(range(j0, j1))
        same = tag == "equal"
        count = max(len(seg_a), len(seg_b))
        if count == 0:
            continue

        block_no = -1
        if not same:
            block_no = len(blocks)
            start = len(rows)

        for k in range(count):
            a_idx = seg_a[k] if k < len(seg_a) else None
            b_idx = seg_b[k] if k < len(seg_b) else None
            a_text = left_lines[a_idx] if a_idx is not None else None
            b_text = right_lines[b_idx] if b_idx is not None else None
            li = ri = []
            if inline and not same and a_text is not None and b_text is not None:
                li, ri = _intra_ranges(a_text, b_text)
            rows.append(CRRow(
                left_text=a_text,
                right_text=b_text,
                left_no=(a_idx + 1) if a_idx is not None else None,
                right_no=(b_idx + 1) if b_idx is not None else None,
                kind=tag,
                block=block_no,
                left_intra=li,
                right_intra=ri,
            ))

        if not same:
            blocks.append(CRBlock(block_no, start, len(rows), tag))

    return rows, blocks


def _mono(size=10):
    names = QFontDatabase.families()
    for name in ("Cascadia Mono", "JetBrains Mono", "Consolas", "Courier New"):
        if name in names:
            return QFont(name, size)
    return QFont("monospace", size)


class FileLineEdit(QLineEdit):
    """路径框：可手输 / 粘贴，也能把资源管理器里的文件拖进来。"""

    fileDropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setClearButtonEnabled(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            path = urls[0].toLocalFile()
            self.setText(path)
            self.fileDropped.emit(path)
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class _LineNumberArea(QWidget):
    """差异窗格左侧的原文件行号栏（占位行不画号）。"""

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane

    def sizeHint(self):
        return QSize(self._pane.line_number_width(), 0)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(CR_COLORS["num_bg"]))
        pane = self._pane
        font = pane.font()
        painter.setFont(font)
        block = pane.firstVisibleBlock()
        number = block.blockNumber()
        top = pane.blockBoundingGeometry(block).translated(
            pane.contentOffset()).top()
        bottom = top + pane.blockBoundingRect(block).height()
        rows = pane.rows
        bar_w = 4
        width = self.width() - bar_w - 4
        current = pane.current_block
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                height = int(pane.blockBoundingRect(block).height())
                row = rows[number] if 0 <= number < len(rows) else None
                is_current = row is not None and row.block == current
                if is_current:
                    # 当前导航到的差异块：行号栏铺黄底 + 紧贴正文的琥珀色
                    # 强调条。画在行号栏里而不是正文视口：QPlainTextEdit 滚动
                    # 用位块搬运、只重绘露出的窄带，画在正文上的覆盖层会在
                    # 旧位置留残影（表现为「刚开始偏几行，多点几次才对」）。
                    painter.fillRect(QRect(0, int(top), self.width(), height),
                                     QColor(CR_COLORS["current"]["bg"]))
                    painter.fillRect(
                        QRect(self.width() - bar_w, int(top), bar_w, height),
                        QColor(CR_COLORS["current"]["bar"]))
                text = ""
                if row is not None:
                    no = row.left_no if pane.side == "left" else row.right_no
                    if no is not None:
                        text = str(no)
                painter.setPen(QColor(CR_COLORS["num_text"]))
                painter.drawText(0, int(top), width, height,
                                 Qt.AlignmentFlag.AlignRight
                                 | Qt.AlignmentFlag.AlignVCenter, text)
            block = block.next()
            top = bottom
            bottom = top + pane.blockBoundingRect(block).height()
            number += 1
        painter.end()


class DiffPane(QPlainTextEdit):
    """一侧只读差异窗格：渲染对齐文本、块背景与行内字符高亮。"""

    focused = Signal(str)

    def __init__(self, side, parent=None):
        super().__init__(parent)
        self.side = side
        self.rows = []
        self.blocks = []
        self.current_block = -1
        self.show_inline = True
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(_mono())
        # 固定浅色配色，不受全局主题影响 —— 保持 CodeReview 原味，
        # 也是和「文件对比」区分开的直观观感。
        self.setStyleSheet(
            "QPlainTextEdit { background:#FFFFFF; color:#1F2430; "
            "border:1px solid #C3CEDD; }")
        self._line_area = _LineNumberArea(self)
        self._update_line_area_width()
        # 行号栏必须跟着滚动刷新：QPlainTextEdit 滚动时只重绘露出的窄带，
        # 不刷新行号栏就会出现行号/当前块标记停在旧位置。
        self.updateRequest.connect(self._on_update_request)
        self.verticalScrollBar().valueChanged.connect(
            lambda _v: self._line_area.update())

    def _on_update_request(self, _rect, _dy):
        self._line_area.update()

    # ---- 行号栏 ----
    def line_number_width(self):
        widest = 0
        for row in self.rows:
            no = row.left_no if self.side == "left" else row.right_no
            if no is not None:
                widest = max(widest, len(str(no)))
        # 右侧留出 4px 强调条 + 4px 间隙，行号不会贴到竖条上。
        return 28 + widest * 8

    def _update_line_area_width(self):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        rect = self.contentsRect()
        self._line_area.setGeometry(
            QRect(rect.left(), rect.top(), self.line_number_width(),
                  rect.height()))

    # ---- 数据 / 渲染 ----
    def set_model(self, rows, blocks):
        self.rows = rows
        self.blocks = blocks
        texts = []
        for row in rows:
            value = row.left_text if self.side == "left" else row.right_text
            texts.append(value if value is not None else "")
        self.setPlainText("\n".join(texts))
        self._update_line_area_width()
        self.document().setModified(False)
        self._apply_highlight()

    def block_rect(self, row_index):
        """某显示行在 viewport 中的 y 范围（已含滚动偏移）。

        供中间分隔条画连接色带用。⚠️ `blockBoundingGeometry().translated(
        contentOffset())` 返回的**已经是视口坐标**（contentOffset 里含滚动
        偏移），不能再减一次滚动条值 —— 滚动条单位还是「行」不是像素，多减
        会让色带整体偏移「滚动行数」像素，和差异行对不上。
        """
        doc = self.document()
        if not (0 <= row_index < doc.blockCount()):
            return None
        block = doc.findBlockByNumber(row_index)
        rect = self.blockBoundingGeometry(block).translated(self.contentOffset())
        return rect.top(), rect.bottom()

    def absolute_row_y(self, row_index):
        """某显示行在文档中的绝对 y（像素，用于绘制/计算）。

        这里是纯几何量，只描述文档内部位置，**不能**直接当作滚动条的值。
        """
        from PySide6.QtGui import QFontMetrics
        line_height = QFontMetrics(self.font()).lineSpacing()
        # 首行顶部有约 4px 固定内边距（QPlainTextEdit 文档 margin），
        # 不随滚动变化；不能用 blockBoundingGeometry 取基准，它在滚动后
        # 返回的是视图坐标。
        return 4 + row_index * line_height

    def scroll_for_row(self, row_index):
        """算出把某显示行滚到视口上部约 1/3 处所需的滚动条值（只算不设）。

        ⚠️ QPlainTextEdit 的垂直滚动条单位是「行」，不是像素：179 行文档、
        视口 42 行时 maximum 恰好是 137（=179-42），pageStep 也等于可见行数。
        早先把像素坐标（行号 × 15px）当滚动值用，一超过 maximum 就被钳到底
        部，于是「点几下不知道跳到哪了」。这里改成直接用行号对齐 pageStep。
        """
        bar = self.verticalScrollBar()
        page = bar.pageStep()
        if page <= 1:
            # 文档刚 setPlainText、布局还没算完时 pageStep 可能是 0/1，
            # 用视口高度 / 行高兜底，避免定位到 0 行。
            from PySide6.QtGui import QFontMetrics
            line_height = max(1, QFontMetrics(self.font()).lineSpacing())
            page = max(1, self.viewport().height() // line_height)
        target = row_index - page // 3
        return max(bar.minimum(), min(target, bar.maximum()))

    def _apply_highlight(self):
        selections = []
        doc = self.document()
        for block in self.blocks:
            kind = block.kind
            # 当前块不换底色（保留新增/删除/修改语义色），定位靠行号栏的
            # 黄底 + 琥珀强调条，见 _LineNumberArea.paintEvent。
            base = QColor(CR_COLORS[kind]["bg"])
            for index in range(block.start, block.end):
                if not (0 <= index < doc.blockCount()):
                    continue
                text_block = doc.findBlockByNumber(index)
                cursor = QTextCursor(text_block)
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock,
                                    QTextCursor.MoveMode.KeepAnchor)
                sel = QTextEditSelection(cursor, base)
                selections.append(sel)
                # 行内字符差异叠更深底色
                if self.show_inline:
                    row = self.rows[index]
                    ranges = (row.left_intra if self.side == "left"
                              else row.right_intra)
                    start = text_block.position()
                    for lo, hi in ranges:
                        cur = QTextCursor(self.document())
                        cur.setPosition(start + lo)
                        cur.setPosition(start + hi,
                                        QTextCursor.MoveMode.KeepAnchor)
                        selections.append(QTextEditSelection(
                            cur, QColor(CR_COLORS["intra"]["bg"])))
        self.setExtraSelections(selections)
        self._line_area.update()

    def set_current_block(self, number):
        if self.current_block == number:
            return
        self.current_block = number
        self._apply_highlight()
        self._line_area.update()
        self.viewport().update()

    def focusInEvent(self, event):
        self.focused.emit(self.side)
        super().focusInEvent(event)


def QTextEditSelection(cursor, color):
    """构造一个只铺背景色的 ExtraSelection。"""
    from PySide6.QtWidgets import QTextEdit
    selection = QTextEdit.ExtraSelection()
    selection.cursor = cursor
    fmt = QTextCharFormat()
    fmt.setBackground(QBrush(color))
    selection.format = fmt
    return selection


class ConnectorHandle(QSplitterHandle):
    """中间分隔条：把左右对应差异块用梯形色带连起来（CodeReview 招牌）。"""

    def __init__(self, parent):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setMinimumWidth(24)

    def paintEvent(self, event):
        splitter = self.splitter()
        if splitter is None or not hasattr(splitter, "left_pane"):
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setClipRect(event.rect())
        width = self.width()
        height = self.height()
        left, right = splitter.left_pane, splitter.right_pane
        for block in splitter.blocks:
            if block.kind == "equal":
                continue
            l0 = left.block_rect(block.start)
            l1 = left.block_rect(block.end - 1)
            r0 = right.block_rect(block.start)
            r1 = right.block_rect(block.end - 1)
            if not (l0 and l1 and r0 and r1):
                continue
            lt, lb = int(l0[0]) - 1, int(l1[1]) + 1
            rt, rb = int(r0[0]) - 1, int(r1[1]) + 1
            if lb < 0 and rb < 0:
                continue
            if lt > height and rt > height:
                break
            color = QColor(CR_COLORS[block.kind]["line"])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(CR_COLORS[block.kind]["bg"])))
            poly = QPolygonF([_pt(0, lt), _pt(width, rt),
                              _pt(width, rb), _pt(0, lb)])
            painter.drawPolygon(poly)
            painter.setPen(QPen(color, 1))
            painter.drawLine(0, lt, width, rt)
            painter.drawLine(0, lb, width, rb)
        painter.end()


def _pt(x, y):
    from PySide6.QtCore import QPointF
    return QPointF(float(x), float(y))


class ReviewSplitter(QSplitter):
    """承载左右窗格，并创建带色带的中间 handle。"""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(24)
        self.blocks = []
        # 程序化同步滚动时的守卫：避免左右 valueChanged 互相回灌。
        # ⚠️ 不能用 bar.blockSignals()：QPlainTextEdit 内部也靠滚动条的
        # valueChanged 更新视图偏移，屏蔽掉信号会让「值变了但画面不动」。
        self._syncing = False
        self.left_pane = DiffPane("left", self)
        self.right_pane = DiffPane("right", self)
        self.addWidget(self.left_pane)
        self.addWidget(self.right_pane)
        self.setSizes([600, 600])

    def createHandle(self):
        return ConnectorHandle(self)

    def set_blocks(self, blocks):
        self.blocks = blocks

    def sync_scroll(self, source):
        if self._syncing:
            return
        target = self.right_pane if source is self.left_pane else self.left_pane
        src_bar = source.verticalScrollBar()
        dst_bar = target.verticalScrollBar()
        # 滚动条单位是「行」。对齐模型下两侧行数相同，直接同步同一个值最准；
        # 只有行数不同才退化成按比例换算（避免两侧视口高度差 1 行就漂移）。
        if source.document().blockCount() == target.document().blockCount():
            value = src_bar.value()
        elif src_bar.maximum() > 0 and dst_bar.maximum() > 0:
            value = round(dst_bar.minimum() + dst_bar.maximum() *
                          (src_bar.value() - src_bar.minimum())
                          / src_bar.maximum())
        else:
            return
        value = max(dst_bar.minimum(), min(value, dst_bar.maximum()))
        if value == dst_bar.value():
            self.handle(1).update()
            return
        self._syncing = True
        try:
            dst_bar.setValue(value)
        finally:
            self._syncing = False
        self.handle(1).update()


class ToolCodeReviewWindow(QMainWindow):
    """并排文件对比窗口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("文件对比")
        self.resize(1400, 860)
        self._rows = []
        self._blocks = []
        self._current = -1
        self._init_ui()
        self._connect()
        self._center_on_screen()
        self.statusBar().showMessage(
            "选择两个文件，或把文件拖到路径框，自动对齐对比")

    def _center_on_screen(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    # ---- 界面 ----
    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(8)

        grid = QHBoxLayout()
        grid.setSpacing(8)
        grid.addLayout(self._make_picker("文件 A（左）", "left"), 1)
        grid.addLayout(self._make_picker("文件 B（右）", "right"), 1)
        root.addLayout(grid)

        actions = QHBoxLayout()
        actions.setSpacing(8)

        self.compare_btn = QPushButton("开始对比")
        self.compare_btn.setIcon(icon_util.get_icon("compare_all", 16))
        self.compare_btn.setMinimumHeight(32)
        actions.addWidget(self.compare_btn)

        self.align_check = QCheckBox("对齐显示")
        self.align_check.setChecked(True)
        self.align_check.setToolTip("左右差异块占用相同行数，逐行对齐")
        actions.addWidget(self.align_check)

        self.inline_check = QCheckBox("行内差异高亮")
        self.inline_check.setChecked(True)
        actions.addWidget(self.inline_check)

        self.prev_btn = QPushButton("上一个差异")
        self.prev_btn.setIcon(icon_util.get_icon("compare_up", 16))
        self.next_btn = QPushButton("下一个差异")
        self.next_btn.setIcon(icon_util.get_icon("compare_next", 16))
        actions.addWidget(self.prev_btn)
        actions.addWidget(self.next_btn)
        actions.addStretch()
        root.addLayout(actions)

        self.splitter = ReviewSplitter(self)
        root.addWidget(self.splitter, 1)

    def _make_picker(self, title, side):
        box = QVBoxLayout()
        box.setSpacing(3)
        label = QLabel(title)
        label.setObjectName("diffPickerLabel")
        box.addWidget(label)
        row = QHBoxLayout()
        row.setSpacing(5)
        edit = FileLineEdit()
        edit.setPlaceholderText("选择文件，或把文件拖到这里")
        edit.setMinimumHeight(29)
        browse = QPushButton("浏览…")
        browse.setFixedWidth(66)
        row.addWidget(edit, 1)
        row.addWidget(browse)
        box.addLayout(row)
        if side == "left":
            self.left_path_edit = edit
            self.left_browse_btn = browse
        else:
            self.right_path_edit = edit
            self.right_browse_btn = browse
        return box

    # ---- 信号 ----
    def _connect(self):
        self.compare_btn.clicked.connect(self._start_compare)
        self.left_browse_btn.clicked.connect(lambda: self._browse("left"))
        self.right_browse_btn.clicked.connect(lambda: self._browse("right"))
        self.left_path_edit.fileDropped.connect(
            lambda _p: self._load_path("left"))
        self.right_path_edit.fileDropped.connect(
            lambda _p: self._load_path("right"))
        self.prev_btn.clicked.connect(lambda: self._goto_block(-1))
        self.next_btn.clicked.connect(lambda: self._goto_block(1))
        self.inline_check.toggled.connect(self._on_option_changed)
        for pane in (self.splitter.left_pane, self.splitter.right_pane):
            pane.verticalScrollBar().valueChanged.connect(
                lambda _v, p=pane: self.splitter.sync_scroll(p))
        QShortcut(QKeySequence("F7"), self, lambda: self._goto_block(-1))
        QShortcut(QKeySequence("F8"), self, lambda: self._goto_block(1))

    # ---- 操作 ----
    def _path_edit(self, side):
        return self.left_path_edit if side == "left" else self.right_path_edit

    def _browse(self, side):
        edit = self._path_edit(side)
        path, _ = QFileDialog.getOpenFileName(
            self, "选择文件", edit.text().strip(), "所有文件 (*.*)")
        if path:
            edit.setText(path)
            self._load_path(side)

    def _load_path(self, side):
        path = self._path_edit(side).text().strip()
        if path and os.path.isfile(path):
            self._start_compare()

    def _read(self, side):
        """读一侧；返回 (lines, caption)；未选择文件返回 (None, caption)。"""
        path = self._path_edit(side).text().strip()
        if not path or not os.path.isfile(path):
            return None, "未选择文件"
        try:
            content = read_text_file(path)
        except (DiffError, OSError) as exc:
            self.statusBar().showMessage("读取失败：%s" % exc)
            return None, "读取失败"
        caption = "%s  [%s · %s · %d 行]" % (
            os.path.basename(path), content.encoding,
            format_size(content.size), len(content.lines))
        return content.lines, caption

    def _start_compare(self):
        left_lines, left_caption = self._read("left")
        right_lines, right_caption = self._read("right")
        if left_lines is None and right_lines is None:
            self.statusBar().showMessage("请先选择至少一个文件")
            return
        left_lines = left_lines if left_lines is not None else []
        right_lines = right_lines if right_lines is not None else []
        self.splitter.left_pane.rows = []
        self.splitter.right_pane.rows = []
        rows, blocks = build_cr_model(
            left_lines, right_lines, inline=self.inline_check.isChecked())
        self._rows = rows
        self._blocks = blocks
        self._current = -1
        self.splitter.set_blocks(blocks)
        self.splitter.left_pane.set_model(rows, blocks)
        self.splitter.right_pane.set_model(rows, blocks)
        self.splitter.left_pane.set_current_block(-1)
        self.splitter.right_pane.set_current_block(-1)
        self.splitter.left_pane.setWindowTitle(left_caption)
        self._left_caption = left_caption
        self._right_caption = right_caption
        self.statusBar().showMessage(
            "%s ｜ %s ｜ 共 %d 处差异" %
            (left_caption, right_caption, len(blocks)))

    def _on_option_changed(self):
        if self._rows or self.splitter.left_pane.rows:
            self._start_compare()

    def _goto_block(self, step):
        if not self._blocks:
            return
        if self._current < 0:
            self._current = 0 if step > 0 else len(self._blocks) - 1
        else:
            self._current = (self._current + step) % len(self._blocks)
        block = self._blocks[self._current]
        left = self.splitter.left_pane
        right = self.splitter.right_pane
        for pane in (left, right):
            pane.set_current_block(block.number)

        # ⚠️ 对齐模型下左右行数、行高完全相同，两侧滚到同一个行号即可 ——
        # 这也是 Beyond Compare / 原版 CodeReview 的行为：差异块在左右两侧
        # 始终处于同一水平线。
        # ⚠️ 不能用 bar.blockSignals() 防回灌：QPlainTextEdit 内部也监听
        # 滚动条 valueChanged 来更新视图偏移，屏蔽后值变了画面却不动，表现
        # 为「点几下不知道跳到哪了」。改用 splitter._syncing 守卫。
        target = left.scroll_for_row(block.start)
        splitter = self.splitter
        splitter._syncing = True
        try:
            for pane in (left, right):
                pane.verticalScrollBar().setValue(target)
        finally:
            splitter._syncing = False
        splitter.handle(1).update()
        self.statusBar().showMessage(
            "差异 %d / %d ｜ %s" %
            (self._current + 1, len(self._blocks),
             self._block_line_label(block)))

    def _block_line_label(self, block):
        """当前差异块在左右两侧对应的原文件起始行号，便于确认跳到哪了。"""
        left_no = right_no = None
        for row in self._rows[block.start:block.end]:
            if left_no is None and row.left_no is not None:
                left_no = row.left_no
            if right_no is None and row.right_no is not None:
                right_no = row.right_no
        parts = []
        if left_no is not None:
            parts.append("左起第 %d 行" % left_no)
        if right_no is not None:
            parts.append("右起第 %d 行" % right_no)
        return "，".join(parts)

    # 便于测试：直接注入文本
    def set_texts(self, left_text, right_text):
        self.left_path_edit.clear()
        self.right_path_edit.clear()
        rows, blocks = build_cr_model(
            left_text.splitlines(), right_text.splitlines(),
            inline=self.inline_check.isChecked())
        self._rows = rows
        self._blocks = blocks
        self._current = -1
        self.splitter.set_blocks(blocks)
        self.splitter.left_pane.set_model(rows, blocks)
        self.splitter.right_pane.set_model(rows, blocks)
        return rows, blocks
