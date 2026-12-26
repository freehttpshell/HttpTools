#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""带类型列的表单体表格（form-data / x-www-form-urlencoded 共用）。

列结构：
- 第 1 列 Key
- 第 2 列 Value
- 第 3 列 类型：下拉选择 string / number / boolean（form-data 额外有 file）

⚠️ 类型名一律用**英文**：库里存英文，界面显示英文，导出的文档里
也是同一套英文名。中英混排最容易看错（界面上写「布尔值」、
文档里写 boolean，读者得自己在脑子里翻译一遍）。
第 4 列 必填：勾选后该行是必填项，发送时不能为空
- 第 5 列 说明：解释参数含义
- 第 6 列 示例：参数的具体例子

没有独立的「文件」列。文件的选择流程：
1. 把类型切到「file」-> 立刻弹出文件选择对话框；
2. Value 单元格变成只读，显示已选文件名（悬停看完整路径）；
3. 想换文件就**点一下 Value 单元格**，再次弹出对话框；
4. 类型切回 string/number/boolean -> Value 恢复可编辑，文件记录清空。

数据结构：[{key, value, type, file, required, desc, example}]，
type ∈ string/number/boolean/file。
"""

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHeaderView, QMenu,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from utils.icon_util import get_icon
from views.table_style import (
    FastCombo, ParamTable, apply_table_qss, install_required_check,
    recenter_required_checks, refresh_outline_for_selection,
    remove_required_check, update_hover_outline,
)

TYPE_STRING, TYPE_NUMBER, TYPE_BOOL, TYPE_FILE = "string", "number", "boolean", "file"

# 老版本布尔类型存的是 "bool"，改成 "boolean" 之后老库里那些行
# 会匹配不到下拉项（findData 返回 -1，类型列直接空白）。
# 读取时统一过一道 normalize_type()，把旧值映射成新值。
_LEGACY_TYPES = {"bool": TYPE_BOOL, "boolean": TYPE_BOOL,
                  "str": TYPE_STRING, "int": TYPE_NUMBER,
                  "float": TYPE_NUMBER}


def normalize_type(value):
    """把库里存的类型值归一成当前的四种语义值。"""
    v = (value or "").strip().lower()
    v = _LEGACY_TYPES.get(v, v)
    return v if v in (TYPE_STRING, TYPE_NUMBER, TYPE_BOOL,
                      TYPE_FILE) else TYPE_STRING

# 下拉里显示的**英文**名称。库里存的是英文语义值（string/number/
# boolean/file），界面上和导出文档里都用同一套英文名 —— 中英混排
# （界面中文、文档英文，或者反过来）反而更容易看错。
TYPE_ITEMS = [(TYPE_STRING, "string"), (TYPE_NUMBER, "number"),
              (TYPE_BOOL, "boolean")]

HEADERS = ["Key", "Value", "类型", "必填", "说明", "示例"]

COL_KEY, COL_VALUE, COL_TYPE = 0, 1, 2
COL_REQUIRED, COL_DESC, COL_EXAMPLE = 3, 4, 5

# 类型、必填两列固定窄宽，剩下四列按权重瓜分。
# 类型列要放得下最宽的选项「boolean」（7 个字符，比原来的「布尔值」
# 还宽一点）：ResizeToContents 量的是 cellWidget 的 sizeHint，会被下拉
# 箭头挤掉、也量不到真实文字宽度，实测只有 60px 出头，「布尔值」显示不全。
# 所以直接给一个够用的定宽，让整列的字都完整显示。
TYPE_COL_WIDTH = 92
FIXED_WIDTH = {COL_TYPE: TYPE_COL_WIDTH, COL_REQUIRED: 52}
WIDTH_WEIGHTS = {COL_KEY: 3, COL_VALUE: 3, COL_DESC: 3, COL_EXAMPLE: 3}


class FormTable(QWidget):
    """key / value / 类型 / 必填 / 说明 / 示例 六列表格。

    allow_file=True 时类型里多一个「文件」。
    """

    changed = Signal()

    def __init__(self, allow_file=False, parent=None):
        super().__init__(parent)
        self.allow_file = allow_file
        self._loading = False
        self._syncing_width = False

        self.table = ParamTable(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_menu)
        # 单击任意可编辑格子就进编辑。不能用 AllEditTriggers ——
        # 它含 CurrentChanged，会让 set_data / 方向键移动选中格时
        # 凭空冒出编辑框。
        self.table.setEditTriggers(QAbstractItemView.SelectedClicked
                                   | QAbstractItemView.DoubleClicked
                                   | QAbstractItemView.EditKeyPressed)
        apply_table_qss(self.table)
        # 轮廓由 ParamTable.paintEvent 自己画，选中行时也不会被盖掉
        self._outline = self.table.overlay

        hh = self.table.horizontalHeader()
        for col in (COL_KEY, COL_VALUE, COL_DESC, COL_EXAMPLE):
            hh.setSectionResizeMode(col, QHeaderView.Interactive)
        # 类型列定宽：要保证「布尔值」这类最宽的选项完整显示，
        # 不能靠 ResizeToContents（它量的是下拉框 sizeHint，含被藏掉的箭头，
        # 而且中文宽度算不准）。必填列同样固定窄宽。
        hh.setSectionResizeMode(COL_TYPE, QHeaderView.Fixed)
        hh.setSectionResizeMode(COL_REQUIRED, QHeaderView.Fixed)
        hh.setStretchLastSection(False)
        self.table.setColumnWidth(COL_TYPE, FIXED_WIDTH[COL_TYPE])
        self.table.setColumnWidth(COL_REQUIRED, FIXED_WIDTH[COL_REQUIRED])
        self._apply_equal_width()

        self.table.viewport().installEventFilter(self)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.verticalHeader().sectionResized.connect(
            self._on_section_resized)
        # 方向键换选中格时，轮廓要跟着新的选中格走。
        # currentChanged 挂在 selectionModel 上，QTableView 自己没有这个信号
        self.table.selectionModel().currentChanged.connect(
            lambda *_: refresh_outline_for_selection(
                self.table, self._outline, self._is_editable_cell))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.table)

    # ------------------------------------------------------------ 列宽

    def _apply_equal_width(self):
        """Key / Value / 说明 / 示例 四列平分除固定列之外的宽度。"""
        total = self.table.viewport().width()
        if total <= 0:
            total = 600
        # 类型列是 Fixed 模式，不能被重新按内容算回去，
        # 这里每轮都重申一次宽度，防止外部改动后被带偏
        type_w = FIXED_WIDTH[COL_TYPE]
        if self.table.columnWidth(COL_TYPE) != type_w:
            self.table.setColumnWidth(COL_TYPE, type_w)
        fixed = type_w + FIXED_WIDTH[COL_REQUIRED]
        rest = max(160, total - fixed)
        weight_sum = sum(WIDTH_WEIGHTS.values()) or 1
        self._syncing_width = True
        for col, w in WIDTH_WEIGHTS.items():
            self.table.setColumnWidth(col, max(80, rest * w // weight_sum))
        self._syncing_width = False
        recenter_required_checks(self.table, COL_REQUIRED)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_equal_width()

    def showEvent(self, event):
        # 首次显示时布局宽度才定下来，这里再平分一次，避免初次进来是窄列
        super().showEvent(event)
        self._apply_equal_width()

    def eventFilter(self, obj, event):
        vp = self.table.viewport()
        if obj is not vp:
            return super().eventFilter(obj, event)
        etype = event.type()
        if etype == event.Type.Resize:
            # 未激活的页签拿不到最终宽度，盯一层 viewport 的尺寸变化
            if not self._syncing_width:
                self._apply_equal_width()
        elif etype == event.Type.MouseMove:
            update_hover_outline(self.table, event.position().toPoint(),
                                 self._outline, self._is_editable_cell)
        elif etype == event.Type.Leave:
            # 鼠标离开表格不撤轮廓（选中格仍要保留输入框边框），
            # 只把光标恢复成普通箭头
            self.table.viewport().setCursor(Qt.ArrowCursor)
        return super().eventFilter(obj, event)

    def _is_editable_cell(self, row, col):
        """Key / 说明 / 示例 可输入；类型是下拉、必填是勾选，都不给轮廓。

        Value 列要分情况：类型是「文件」时它变成只读的文件名显示，
        点一下是弹文件对话框，套个输入框轮廓反而误导。
        """
        if col == COL_VALUE:
            return self._row_type(row) != TYPE_FILE
        return col in (COL_KEY, COL_DESC, COL_EXAMPLE)

    def _on_section_resized(self, _row, _old, _new):
        """任意一行行高变了，把**整列**的 cellWidget 重新摆正。

        ⚠️ 必须整列：`visualRect` 里含行的 y 偏移，一行的行高变了，
        它下面所有行的 y 都跟着挪。只重排变化的那一行，下面几行的
        类型下拉和必填勾选就会整体错位（实测偏 18px）。
        """
        for row in range(self.table.rowCount()):
            self._place_row_widgets(row)

    def _place_row_widgets(self, row):
        """把该行的类型下拉铺满、必填勾选居中。"""
        for col in (COL_TYPE, COL_REQUIRED):
            box = self.table.cellWidget(row, col)
            if box is None:
                continue
            rect = self.table.visualRect(self.table.model().index(row, col))
            if rect.isEmpty():
                continue
            if col == COL_REQUIRED:
                box.recenter()          # 勾选框要居中，不是拉伸
            else:
                # 下拉框往里收 1px，让它的描边不压在这一行的分隔线上
                box.setGeometry(rect.adjusted(1, 1, -1, -1))

    # ------------------------------------------------------------ 数据

    def set_data(self, rows):
        """rows: [{key, value, type, file, required?, desc?, example?}]"""
        self._loading = True
        self.table.setRowCount(0)
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            self._append_row(
                r.get("key", ""), r.get("value", ""),
                normalize_type(r.get("type")), r.get("file", ""),
                required=bool(r.get("required")),
                desc=r.get("desc", ""), example=r.get("example", ""))
        if self.table.rowCount() == 0:
            self._append_row("", "", TYPE_STRING, "")
        self._loading = False

    def data(self):
        out = []
        for r in range(self.table.rowCount()):
            key = self._text(r, COL_KEY).strip()
            if not key:
                continue
            t = self._row_type(r)
            file_path = self._file_path(r)
            if t == TYPE_FILE:
                value = os.path.basename(file_path) if file_path else ""
            else:
                value = self._text(r, COL_VALUE)
            out.append({"key": key, "value": value, "type": t,
                        "file": file_path if t == TYPE_FILE else "",
                        "required": self._is_required(r),
                        "desc": self._text(r, COL_DESC),
                        "example": self._text(r, COL_EXAMPLE)})
        return out

    def rows_for_send(self):
        """发送用的行：有 key，且不是「选了文件但没真选」的空文件行。"""
        return [r for r in self.data()
                if r["type"] != TYPE_FILE or r["file"]]

    def missing_required(self):
        """返回勾了必填但没内容的参数名列表（文件类型看是否真选了文件）。"""
        missing = []
        for r in self.data():
            if not r["required"]:
                continue
            if r["type"] == TYPE_FILE:
                if not r["file"]:
                    missing.append(r["key"])
            elif not str(r["value"]).strip():
                missing.append(r["key"])
        return missing

    def focus_first_missing(self, keys):
        """把第一个缺值的必填行选中并滚到可见。"""
        if not keys:
            return
        target = keys[0]
        for row in range(self.table.rowCount()):
            if self._text(row, COL_KEY).strip() == target:
                self.table.setCurrentCell(row, COL_VALUE)
                self.table.scrollToItem(self.table.item(row, COL_VALUE))
                return

    # ------------------------------------------------------------ 行操作

    def add_row(self):
        r = self._append_row("", "", TYPE_STRING, "")
        self.table.setCurrentCell(r, COL_KEY)
        self.table.editItem(self.table.item(r, COL_KEY))
        if not self._loading:
            self.changed.emit()

    def remove_current_row(self):
        r = self.table.currentRow()
        if r < 0:
            return
        remove_required_check(self.table, r, COL_REQUIRED)
        self.table.removeRow(r)
        if self.table.rowCount() == 0:
            self._append_row("", "", TYPE_STRING, "")
        # 删行后下面的行整体上移，必填勾选框存的行号全旧了，整列重绑
        recenter_required_checks(self.table, COL_REQUIRED)
        if not self._loading:
            self.changed.emit()

    def clear(self):
        self._loading = True
        for r in range(self.table.rowCount()):
            remove_required_check(self.table, r, COL_REQUIRED)
        self.table.setRowCount(0)
        self._append_row("", "", TYPE_STRING, "")
        self._loading = False
        recenter_required_checks(self.table, COL_REQUIRED)
        self.changed.emit()

    # ------------------------------------------------------------ 内部

    def _append_row(self, key="", value="", vtype=TYPE_STRING, file_path="",
                    required=False, desc="", example=""):
        r = self.table.rowCount()
        self.table.insertRow(r)

        kitem = QTableWidgetItem(key)
        self.table.setItem(r, COL_KEY, kitem)

        if vtype == TYPE_FILE and file_path:
            value = os.path.basename(file_path)
        vitem = QTableWidgetItem(value)
        self.table.setItem(r, COL_VALUE, vitem)

        # hide_arrow=True：整列都是下拉框，箭头是噪声，藏掉更干净
        combo = FastCombo(hide_arrow=True)
        combo.setToolTip("点击选择参数类型")
        items = list(TYPE_ITEMS)
        if self.allow_file:
            items.append((TYPE_FILE, TYPE_FILE))     # "file"，英文
        for val, text in items:
            combo.addItem(text, val)
        combo.setCurrentIndex(max(0, combo.findData(vtype)))
        combo.currentIndexChanged.connect(
            lambda _i, row=r: self._on_type_changed(row))
        self.table.setCellWidget(r, COL_TYPE, combo)

        chk = install_required_check(self.table, r, COL_REQUIRED, required,
                                    on_change=self._on_required_toggled)

        for col, text, tip in ((COL_DESC, desc, "说明：解释这个参数的含义"),
                               (COL_EXAMPLE, example, "示例：给一个具体的值参考")):
            it = QTableWidgetItem(text)
            if not text:
                it.setToolTip(tip)
            self.table.setItem(r, col, it)

        # 文件路径挂在 Key 项的 UserRole 上
        if file_path:
            kitem.setData(Qt.UserRole, file_path)
            vitem.setToolTip(file_path)
        self._sync_value_editability(r)
        return r

    def _on_type_changed(self, row):
        t = self._row_type(row)
        kitem = self.table.item(row, COL_KEY)
        vitem = self.table.item(row, COL_VALUE)

        if t == TYPE_FILE:
            # 切到文件类型：清空原值，立刻弹选择框
            if vitem is not None:
                vitem.setText("")
                vitem.setToolTip("")
            if kitem is not None:
                kitem.setData(Qt.UserRole, None)
            self._sync_value_editability(row)
            if not self._loading:
                self.changed.emit()
                self._pick_file(row)
            return

        # 切回非文件类型：清掉文件记录，Value 恢复可编辑
        if kitem is not None:
            kitem.setData(Qt.UserRole, None)
        if vitem is not None:
            vitem.setToolTip("")
        self._sync_value_editability(row)
        if not self._loading:
            self.changed.emit()

    def _sync_value_editability(self, row):
        """类型是文件时 Value 只读（点一下会弹选择框），其它类型可编辑。"""
        vitem = self.table.item(row, COL_VALUE)
        if vitem is None:
            return
        is_file = self._row_type(row) == TYPE_FILE
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if not is_file:
            flags |= Qt.ItemIsEditable
        vitem.setFlags(flags)

    def _on_cell_clicked(self, row, col):
        """文件类型的 Value 点一下重选文件；其余可编辑格子单击直接进编辑。"""
        if col == COL_VALUE and self._row_type(row) == TYPE_FILE:
            self._pick_file(row)
            return
        if not self._is_editable_cell(row, col):
            return
        item = self.table.item(row, col)
        if item is not None:
            self.table.editItem(item)

    def _pick_file(self, row):
        if not self.allow_file:
            return
        current = self._file_path(row)
        start_dir = os.path.dirname(current) if current else ""
        path, _ = QFileDialog.getOpenFileName(self, "选择上传文件", start_dir)
        if not path:
            return
        vitem = self.table.item(row, COL_VALUE)
        if vitem is not None:
            vitem.setText(os.path.basename(path))
            vitem.setToolTip(path)
        kitem = self.table.item(row, COL_KEY)
        if kitem is not None:
            kitem.setData(Qt.UserRole, path)
        self._sync_value_editability(row)
        if not self._loading:
            self.changed.emit()

    def _file_path(self, row):
        kitem = self.table.item(row, COL_KEY)
        return (kitem.data(Qt.UserRole) or "") if kitem else ""

    def _row_type(self, row):
        combo = self.table.cellWidget(row, COL_TYPE)
        return combo.currentData() if combo else TYPE_STRING

    def _is_required(self, row):
        box = self.table.cellWidget(row, COL_REQUIRED)
        return bool(box and box.isChecked())

    def _on_required_toggled(self, *_):
        if not self._loading:
            self.changed.emit()

    def _text(self, row, col):
        it = self.table.item(row, col)
        return it.text() if it else ""

    def _on_item_changed(self, _item):
        if not self._loading:
            self.changed.emit()

    def _show_menu(self, pos):
        menu = QMenu(self)
        menu.addAction(get_icon("add", 14), "添加一行", self.add_row)
        menu.addAction(get_icon("delete", 14), "删除当前行",
                       self.remove_current_row)
        menu.addSeparator()
        menu.addAction(get_icon("close", 14), "清空", self.clear)
        menu.exec(self.table.viewport().mapToGlobal(pos))
