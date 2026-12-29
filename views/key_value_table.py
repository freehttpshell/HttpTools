#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""键值表格编辑器。

Query 参数、请求头、Cookie 都是 [{key, value}] 结构，共用这一个控件。

设计要点：
- **「启用」开关是可选的**（``with_enable=True``）：只有 Params 用。
  勾选了的行才真正发送；不勾选的行只是暂时不发送，数据原样保留
  （存库、回填都在），随时可以再勾回来。Headers / Cookie / 全局配置
  不带这一列 —— 表里的每一行都生效，删掉行就是不发送；
- **Key / Value 平分宽度**：按可视宽度各占一半，用户可拖动分隔线微调；
- 数据里的 enabled 字段：带启用列的表按勾选状态输出；不带的恒为 True，
  兼容老数据（老库里存过 enabled:false 的行，读取时一律视为启用）。

Params 页额外带三列（``with_meta=True``）：是否必填 / 说明 / 示例，
Headers 和 Cookie 保持两列。带这三列时数据结构多三个键：
``required``(bool) / ``desc``(str) / ``example``(str)。

``with_desc=True`` 是「只加一列说明」的轻量版（全局 Header / 全局 Cookie
用它记这条配置是干什么的）—— 数据结构只多一个 ``desc`` 键，不带必填/示例。
"""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QMenu, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from utils.icon_util import get_icon
from views.table_style import (
    HeaderCheckBox, ParamTable, apply_row_enabled_color, apply_table_qss,
    install_required_check, recenter_required_checks,
    refresh_enabled_row_colors, refresh_outline_for_selection,
    remove_required_check, update_hover_outline,
)

# 无「启用」列时的列布局（Headers / Cookie / 全局配置 / 不带元信息的表）
COL_KEY, COL_VALUE = 0, 1
COL_REQUIRED, COL_DESC, COL_EXAMPLE = 2, 3, 4

META_HEADERS = ("Key", "Value", "必填", "说明", "示例")
DESC_HEADERS = ("Key", "Value", "说明")
PLAIN_HEADERS = ("Key", "Value")

# 必填列固定窄宽，其余列按权重瓜分剩余宽度
META_WEIGHTS = {COL_KEY: 3, COL_VALUE: 3, COL_REQUIRED: 0,
                COL_DESC: 3, COL_EXAMPLE: 3}
DESC_WEIGHTS = {0: 2, 1: 2, 2: 3}    # 0/1=key/value，2=说明（未含启用列时）
PLAIN_WEIGHTS = {COL_KEY: 1, COL_VALUE: 1}

REQUIRED_COL_WIDTH = 52
ENABLE_COL_WIDTH = 40
ACTION_COL_WIDTH = 64
ACTION_BUTTON_TEXT = "删除"
ACTION_BUTTON_SIZE = (48, 22)

ENABLE_TIP = "勾选后发送该参数；不勾选只保留数据，发送时跳过"

# 「删除」按钮的文字链接样式：无边框无底色，看着就是一个文字，
# 鼠标移上去垫一层浅红底突出显示。
# ⚠️ 颜色必须是 theme._PALETTE 里登记过的浅色值（#D64545 / #FBDDDD），
# 深色主题切换时才能被整体换色。
ACTION_QSS = """
QWidget#kvActionCell { background: transparent; }
QPushButton#kvDeleteBtn {
    border: none;
    background: transparent;
    padding: 1px 8px;
    border-radius: 3px;
    color: #D64545;
}
QPushButton#kvDeleteBtn:hover { background: #FBDDDD; }
QPushButton#kvDeleteBtn:pressed { color: #FBDDDD; background: #D64545; }
"""


class KeyValueTable(QWidget):
    """key / value 表格。with_enable=True 时最前面多一列启用勾选框，
    with_meta=True 时多三列元信息（两者可叠加，Params 两个都带），
    with_desc=True 时只多一列「说明」（与 with_meta 互斥，仅取后者），
    with_actions=True 时最后多一列「操作」（每行一个删除按钮），
    auto_extend=True 时在最后一行开始输入就自动补一个新空行。"""

    changed = Signal()

    def __init__(self, parent=None, placeholder_key="Key", placeholder_value="Value",
                 with_meta=False, with_enable=False, with_desc=False,
                 with_actions=False, auto_extend=False,
                 placeholder_desc="说明", placeholder_example="示例",
                 headers=None):
        super().__init__(parent)
        self.placeholder_key = placeholder_key
        self.placeholder_value = placeholder_value
        self.placeholder_desc = placeholder_desc
        self.placeholder_example = placeholder_example
        self.with_meta = with_meta
        self.with_desc = bool(with_desc) and not with_meta   # 带 meta 时说明本就包含
        self.with_enable = with_enable
        self.with_actions = with_actions
        self.auto_extend = auto_extend
        self._loading = False
        self._syncing_width = False
        self._header_box = None   # 带启用列时在下面创建（先占位，等宽重排会用到）

        # 列号做成**实例属性**：带「启用」列的表（Params）整体右移一格。
        # 模块级常量保留的是不带启用列的布局（Headers / Cookie 在用）。
        # ⚠️ 外部代码（含测试）要拿某一列的列号，请用实例属性 self.COL_*，
        # 别用模块常量 —— 用错表就错位了。
        #
        # 不存在的列一律给 -1（例如只有「说明」没有「必填」的表），
        # 这样误用它读出来的是空值而不是隔壁列的内容。
        self.COL_ENABLE = 0 if with_enable else -1
        off = 1 if with_enable else 0
        self.COL_KEY = off
        self.COL_VALUE = off + 1
        self.COL_REQUIRED = off + 2 if with_meta else -1
        if with_meta:
            self.COL_DESC, self.COL_EXAMPLE = off + 3, off + 4
        elif self.with_desc:
            self.COL_DESC, self.COL_EXAMPLE = off + 2, -1
        else:
            self.COL_DESC = self.COL_EXAMPLE = -1

        # 表头默认「Key / Value」，全局配置那种窗口可以传自己的
        # （headers=("Header 名", "Header 值")）。
        # ⚠️ headers 只描述 **key/value 这两列**；带启用列时自动在最前面补
        # 一个空表头（位置让给三态全选框），带说明列时自动在后面补「说明」，
        # 调用方不用自己数。
        if headers:
            base = tuple(headers)
        elif with_meta:
            base = META_HEADERS
        elif self.with_desc:
            base = DESC_HEADERS
        else:
            base = PLAIN_HEADERS
        if self.with_desc and len(base) == 2:
            base = base + ("说明",)
        if with_actions:
            base = base + ("操作",)       # 永远是最右边一列
        self.HEADERS = ("",) + base if with_enable else base
        self._ncols = len(self.HEADERS)
        self.COL_ACTION = self._ncols - 1 if with_actions else -1

        if with_meta:
            base_w = dict(META_WEIGHTS)
        elif self.with_desc:
            base_w = dict(DESC_WEIGHTS)
        else:
            base_w = dict(PLAIN_WEIGHTS)
        self._weights = {k + off: v for k, v in base_w.items()}
        if with_enable:
            self._weights[self.COL_ENABLE] = 0     # 启用列固定窄宽
        if with_actions:
            self._weights[self.COL_ACTION] = 0     # 操作列固定窄宽

        self.table = ParamTable(0, self._ncols, self)
        self.table.setHorizontalHeaderLabels(list(self.HEADERS))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_menu)
        # 只保留「已选中项再次点击」这一种触发器：单击任意格子都进编辑。
        # 别用 AllEditTriggers —— 它含 CurrentChanged，
        # 会让 set_data / 方向键移动选中格时就凭空冒出编辑框。
        self.table.setEditTriggers(QAbstractItemView.SelectedClicked
                                   | QAbstractItemView.DoubleClicked
                                   | QAbstractItemView.EditKeyPressed)
        apply_table_qss(self.table)
        # 悬停时给可输入的格子描一圈输入框轮廓（Auth 页 QLineEdit 的观感）。
        # 轮廓由 ParamTable.paintEvent 自己在控件 painter 之后画，
        # 所以选中行的时候也不会被 Qt 的合成路径盖掉。
        self._outline = self.table.overlay

        hh = self.table.horizontalHeader()
        for col in range(self._ncols):
            hh.setSectionResizeMode(col, QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        if with_enable:
            self.table.setColumnWidth(self.COL_ENABLE, ENABLE_COL_WIDTH)
        if with_meta:
            # 「必填」是勾选框，给窄一点；说明/示例是自由文本
            self.table.setColumnWidth(self.COL_REQUIRED, REQUIRED_COL_WIDTH)
        if with_actions:
            self.table.setColumnWidth(self.COL_ACTION, ACTION_COL_WIDTH)
        self._apply_equal_width()

        self.table.viewport().installEventFilter(self)
        self.table.itemChanged.connect(self._on_item_changed)
        # 单击可编辑的格子直接进编辑（选中态也保留轮廓，所以不撤轮廓）
        self.table.cellClicked.connect(self._on_cell_clicked)
        # 方向键换选中格时，轮廓要跟着新的选中格走。
        # currentChanged 是 QItemSelectionModel 的信号，QTableView 上没有，
        # 必须从 selectionModel() 上连。
        self.table.selectionModel().currentChanged.connect(
            lambda *_: refresh_outline_for_selection(
                self.table, self._outline, self._is_editable_cell))
        # 行高变化（字体变化、内容换行）时也要把勾选框摆正
        self.table.verticalHeader().sectionResized.connect(
            self._on_section_resized)

        # 表头上的「启用」全选勾选框：勾/取消控制下面所有行，
        # 行勾选状态反过来又决定表头是 全选/半选/全不选。
        # 表头不放文字，位置整个让给它；创建后立刻摆正一次
        # （此时列宽已定，不依赖后面才来的 Paint 事件）。
        if with_enable:
            # 行首启用框决定整行字色：未勾选的行变灰，勾选恢复默认。
            # 回调交给 ParamTable，主题切换时也能按当前主题重刷灰字。
            self.table._row_enabled_check = self._is_enabled
            self._header_box = HeaderCheckBox(
                hh, self.COL_ENABLE)
            self._header_box.setToolTip(
                "全选/全不选：勾上发送全部参数，取消则全部跳过")
            self._header_box.toggled.connect(self._on_header_toggled)
            self._header_box.recenter()
            # 列宽变化（拖分隔线、等宽重排）时勾选框跟着挪
            hh.sectionResized.connect(self._recenter_header_box)
        else:
            self._header_box = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.table)

    # ------------------------------------------------------------ 列宽

    def _recenter_header_box(self, *_):
        """列宽/行高变了之后把表头全选框摆回正中间（幂等）。"""
        if self._header_box is not None:
            self._header_box.recenter()

    def _fixed_width(self):
        """固定窄宽列占掉的总宽度（启用/必填/操作），其余列按权重瓜分。"""
        fixed = 0
        if self.with_enable:
            fixed += ENABLE_COL_WIDTH
        if self.with_meta:
            fixed += REQUIRED_COL_WIDTH
        if self.with_actions:
            fixed += ACTION_COL_WIDTH
        return fixed

    def _apply_equal_width(self):
        """按权重瓜分可视宽度；启用/必填列固定窄宽不参与分配。"""
        total = self.table.viewport().width()
        if total <= 0:
            total = 600
        rest = max(120, total - self._fixed_width())
        weight_sum = sum(self._weights[col] for col in range(self._ncols)
                         if self._weights[col] > 0) or 1
        self._syncing_width = True
        for col in range(self._ncols):
            w = self._weights[col]
            if w <= 0:
                continue
            self.table.setColumnWidth(col, max(70, rest * w // weight_sum))
        self._syncing_width = False
        # 单元格里的勾选框要跟着重新摆正，否则会贴到左上角
        self._recenter_checks()
        self._recenter_header_box()

    def _check_columns(self):
        """这张表所有「单元格内勾选框」的列号（启用列 + 必填列）。"""
        cols = []
        if self.with_enable:
            cols.append(self.COL_ENABLE)
        if self.with_meta:
            cols.append(self.COL_REQUIRED)
        return cols

    def _recenter_checks(self):
        for col in self._check_columns():
            recenter_required_checks(self.table, col)

    def _on_section_resized(self, _row, _old, _new):
        """任意一行行高变了，勾选框整列重新摆正。

        ⚠️ 必须整列：`visualRect` 里含行的 y 偏移，一行的行高变了，
        它下面所有行的 y 都跟着挪（实测偏 18px）。
        """
        self._recenter_checks()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_equal_width()

    def showEvent(self, event):
        # 首次显示时布局宽度才定下来，这里再平分一次，避免初次进来是窄列
        super().showEvent(event)
        self._apply_equal_width()
        self._recenter_header_box()

    def _on_viewport_resized(self, *_):
        """表格自己的 viewport 变大变小都重新平分。

        QTabWidget 里未激活的页签不可见，父控件的 resizeEvent 有时早于
        表格拿到最终宽度，光靠父级 resize 会留下 80px 的窄列，
        所以这里再盯一层 viewport 的尺寸变化。
        """
        if self._syncing_width:
            return
        self._apply_equal_width()

    def eventFilter(self, obj, event):
        vp = self.table.viewport()
        if obj is not vp:
            return super().eventFilter(obj, event)
        etype = event.type()
        if etype == event.Type.Resize:
            self._on_viewport_resized()
        elif etype == event.Type.MouseMove:
            update_hover_outline(self.table, event.position().toPoint(),
                                 self._outline, self._is_editable_cell)
        elif etype == event.Type.Leave:
            # 鼠标离开表格不撤轮廓：选中那一格仍要保留输入框边框。
            # 光标恢复箭头，否则指针移到表格外还顶着 I 型。
            self.table.viewport().setCursor(Qt.ArrowCursor)
        return super().eventFilter(obj, event)

    def _on_cell_clicked(self, row, col):
        """单击可编辑的格子直接进入编辑。"""
        if not self._is_editable_cell(row, col):
            return
        item = self.table.item(row, col)
        if item is not None:
            self.table.editItem(item)

    def _is_editable_cell(self, row, col):
        """Key / Value / 说明 / 示例 可以输入；勾选框列和操作列不给轮廓。"""
        if self.with_enable and col == self.COL_ENABLE:
            return False
        if self.with_meta and col == self.COL_REQUIRED:
            return False
        if self.with_actions and col == self.COL_ACTION:
            return False
        return 0 <= col < self._ncols

    # ------------------------------------------------------------ 数据

    def set_data(self, pairs):
        """pairs: [{key, value, enabled?, required?, desc?, example?}]

        enabled 缺省视为 True：老库里的数据没有这个键（或有键但想
        全部启用）时不能莫名消失。
        """
        self._loading = True
        self.table.setRowCount(0)
        for p in pairs or []:
            if not isinstance(p, dict):
                continue
            self._append_row(
                p.get("key", ""), p.get("value", ""),
                enabled=bool(p.get("enabled", True)),
                required=bool(p.get("required")),
                desc=p.get("desc", ""), example=p.get("example", ""))
        if self.table.rowCount() == 0:
            self._append_row()
        # 自增空行的表：载入后末尾常驻一个空行，用户来了就能输入
        if (self.auto_extend and self.table.rowCount()
                and self._row_has_content(self.table.rowCount() - 1)):
            self._append_row()
        self._loading = False
        # 行数变了：勾选框整列重新绑定行号、轮廓按新选中格重算
        self._recenter_checks()
        self._refresh_outline()
        self._refresh_row_colors()
        self._sync_header_state()

    def data(self):
        out = []
        has_desc = self.with_meta or self.with_desc
        for r in range(self.table.rowCount()):
            key = self._text(r, self.COL_KEY)
            val = self._text(r, self.COL_VALUE)
            desc = self._text(r, self.COL_DESC) if has_desc else ""
            example = self._text(r, self.COL_EXAMPLE) if self.with_meta else ""
            required = self._is_required(r) if self.with_meta else False
            enabled = self._is_enabled(r) if self.with_enable else True
            # 整行为空的占位行不产出，省得请求里多一串空参数
            if not key and not val:
                continue
            row = {"key": key, "value": val, "enabled": enabled}
            if has_desc:
                row["desc"] = desc
            if self.with_meta:
                row["required"] = required
                row["example"] = example
            out.append(row)
        return out

    def missing_required(self):
        """返回勾了必填但没填 value 的参数名列表（发送前校验用）。"""
        if not self.with_meta:
            return []
        missing = []
        for r in range(self.table.rowCount()):
            key = self._text(r, self.COL_KEY).strip()
            if not key or not self._is_required(r):
                continue
            if not self._text(r, self.COL_VALUE).strip():
                missing.append(key)
        return missing

    def focus_first_missing(self, keys):
        """把第一个缺值的必填行选中并滚到可见，方便用户直接改。"""
        if not self.with_meta or not keys:
            return
        target = keys[0]
        for r in range(self.table.rowCount()):
            if self._text(r, self.COL_KEY).strip() == target:
                self.table.setCurrentCell(r, self.COL_VALUE)
                self.table.scrollToItem(self.table.item(r, self.COL_VALUE))
                return

    def active_pairs(self):
        """发送用的 (key, value) 列表。

        带启用列的表跳过没勾选的行；不带启用列的表每行都生效，
        只跳过空 key（删掉行就是不发送）。
        """
        return [(d["key"], d["value"]) for d in self.data()
                if d["key"] and d["enabled"]]

    # 老名字，保留以免外部调用点遗漏
    enabled_pairs = active_pairs

    # ------------------------------------------------------------ 行操作

    def _append_row(self, key="", value="", enabled=True, required=False,
                    desc="", example=""):
        r = self.table.rowCount()
        self.table.insertRow(r)
        placeholders = {
            self.COL_KEY: self.placeholder_key,
            self.COL_VALUE: self.placeholder_value,
            self.COL_DESC: self.placeholder_desc,
            self.COL_EXAMPLE: self.placeholder_example,
        }
        for col, text in ((self.COL_KEY, key), (self.COL_VALUE, value),
                          (self.COL_DESC, desc), (self.COL_EXAMPLE, example)):
            if not 0 <= col < self._ncols:
                continue
            it = QTableWidgetItem(text)
            if not text:
                it.setToolTip(placeholders[col])
            self.table.setItem(r, col, it)
        if self.with_enable:
            install_required_check(self.table, r, self.COL_ENABLE, enabled,
                                   on_change=self._on_row_toggled,
                                   tip=ENABLE_TIP)
        if self.with_meta:
            install_required_check(self.table, r, self.COL_REQUIRED, required,
                                   on_change=self._on_row_toggled)
        if self.with_actions:
            self.table.setCellWidget(r, self.COL_ACTION, self._action_cell())
        if self.with_enable:
            apply_row_enabled_color(self.table, r, self._is_enabled(r))
        return r

    def _action_cell(self):
        """「操作」列的单元格：一个居中的文字链接式删除按钮。

        ⚠️ 按钮不记行号：删行之后行号会整体上移，闭包里存的行号就错了。
        点的时候再用 `_row_of_action` 按控件反查当前行。
        """
        holder = QWidget()
        holder.setObjectName("kvActionCell")
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        btn = QPushButton(ACTION_BUTTON_TEXT)
        btn.setObjectName("kvDeleteBtn")
        btn.setFlat(True)                 # 去掉原生底板，只剩文字
        btn.setFixedSize(*ACTION_BUTTON_SIZE)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("删除这一行（最下面那一行是预留的空行，会一直保留）"
                       if self.auto_extend else "删除这一行（只剩一行时清空内容）")
        btn.clicked.connect(lambda _=False, w=holder: self._on_delete_clicked(w))
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignCenter)
        # 样式挂在 holder 上、按 objectName 限定选择器 ——
        # 直接裸写 background 会连子控件一起波及
        holder.setStyleSheet(ACTION_QSS)
        return holder

    def _row_of_action(self, widget):
        """反查「操作」单元格属于第几行（控件被移走/删掉时返回 -1）。"""
        if not self.with_actions:
            return -1
        for r in range(self.table.rowCount()):
            if self.table.cellWidget(r, self.COL_ACTION) is widget:
                return r
        return -1

    def _on_delete_clicked(self, widget):
        r = self._row_of_action(widget)
        if r < 0:
            return
        # ⚠️ 不能在按钮自己的 clicked 槽里同步删行：删行会把按钮一起析构，
        # 等于在自己的事件处理里销毁自己（实测偶发崩溃）。推到下一轮事件循环。
        QTimer.singleShot(0, lambda: self.remove_row_at(r))

    def remove_row_at(self, r):
        """删掉第 r 行；表格**永远保持「末尾有一个空行」**的形态。

        - 自增空行的表（Params / Headers / Cookie）：最下面那行是预留的
          输入位，**删不掉**；只有末尾连着好几个空行时，才能把多余的那
          几个删掉（永远留下最后一个）。
        - 其它表（全局配置）没这规矩：只剩一行时改成「清空内容」。
        """
        n = self.table.rowCount()
        if not 0 <= r < n:
            return
        if self.auto_extend and r == n - 1 and not self._row_has_content(r):
            # 点的是「最下面那一行」，且它本来就是空行 —— 这行是预留输入位。
            # 表里只剩这一行、或它上面一行有数据，都不许删。
            # 只有上面一行也是空行（末尾连着多个空行）时才允许删。
            if n <= 1 or self._row_has_content(r - 1):
                return
        self._loading = True
        try:
            if n <= 1:
                self._clear_row(r)
            else:
                for col in self._check_columns():
                    remove_required_check(self.table, r, col)
                self.table.removeRow(r)
            if self.auto_extend:
                self._ensure_trailing_blank()
            # ⚠️ 删行后下面的行整体上移，勾选框里存的行号全变旧了，
            # 必须整列重新绑定，否则重绘兜底会把它们摆到旧行号的格子里
            #（表现：勾选框错位 / 两框叠一格看着像消失）。
            # 悬停轮廓同理：矩形还挂在删除前的位置，看着像文本框残影。
            self._recenter_checks()
            self._refresh_outline()
            self._refresh_row_colors()
        finally:
            self._loading = False
        self._sync_header_state()
        self.changed.emit()

    def _refresh_outline(self):
        """行结构变化后按当前选中格重算悬停/选中轮廓（可能直接隐藏）。

        轮廓是画在 paintEvent 里的一个矩形，行删掉后它不会自己消失 ——
        不重算的话旧矩形留在原地，看着就像残留了一个文本框。
        """
        refresh_outline_for_selection(self.table, self._outline,
                                      self._is_editable_cell)

    def _refresh_row_colors(self):
        """按每行启用勾选状态刷新字色（未勾选变灰，勾选恢复默认）。"""
        refresh_enabled_row_colors(self.table)

    def _ensure_trailing_blank(self):
        """自增空行的表：保证最后一行是空行（没有就补一个）。

        调用方负责把 _loading 置上，避免补行时又触发 changed / 自增。
        """
        n = self.table.rowCount()
        if n == 0 or self._row_has_content(n - 1):
            self._append_row()

    def _clear_row(self, r):
        """把一行恢复成刚加进来的样子（文本清空、勾选框回默认）。"""
        for col in (self.COL_KEY, self.COL_VALUE, self.COL_DESC,
                    self.COL_EXAMPLE):
            if not 0 <= col < self._ncols:
                continue
            it = self.table.item(r, col)
            if it is None:
                it = QTableWidgetItem("")
                self.table.setItem(r, col, it)
            it.setText("")
            it.setToolTip({self.COL_KEY: self.placeholder_key,
                           self.COL_VALUE: self.placeholder_value,
                           self.COL_DESC: self.placeholder_desc,
                           self.COL_EXAMPLE: self.placeholder_example}[col])
        # 勾选框回默认：启用=勾上、必填=不勾（和 _append_row 一致）
        for col, default in ((self.COL_ENABLE, True),
                             (self.COL_REQUIRED, False)):
            box = self.table.cellWidget(r, col) if col >= 0 else None
            if box is not None:
                box.blockSignals(True)
                box.setChecked(default)
                box.blockSignals(False)
        if self.with_enable:
            apply_row_enabled_color(self.table, r, self._is_enabled(r))

    def add_row(self):
        """加一行并让用户直接输入 Key。

        自增空行的表末尾常驻空行：已经有空行时不再重复加（否则连点
        「添加一行」/按回车会堆出一串空行），直接把光标落到那个空行上。
        """
        r = self.table.rowCount() - 1
        if not (self.auto_extend and r >= 0
                and not self._row_has_content(r)):
            r = self._append_row()
        self.table.setCurrentCell(r, self.COL_KEY)
        self.table.editItem(self.table.item(r, self.COL_KEY))
        if not self._loading:
            self._sync_header_state()
            self.changed.emit()

    def remove_current_row(self):
        """删掉当前行（右键菜单 / Delete 键 / 全局配置的「删除选中行」都走这里）。

        和「操作」列的删除按钮同一套语义：只剩一行时改成清空内容。
        """
        r = self.table.currentRow()
        if r < 0:
            return
        self.remove_row_at(r)

    def clear(self):
        self._loading = True
        for r in range(self.table.rowCount()):
            for col in self._check_columns():
                remove_required_check(self.table, r, col)
        self.table.setRowCount(0)
        self._append_row()
        self._loading = False
        self._recenter_checks()
        self._refresh_outline()
        self._refresh_row_colors()
        self._sync_header_state()
        self.changed.emit()

    # ------------------------------------------------------------ 内部

    def _text(self, row, col):
        it = self.table.item(row, col)
        return it.text() if it else ""

    def _check_state(self, row, col):
        box = self.table.cellWidget(row, col)
        return bool(box and box.isChecked())

    def _is_required(self, row):
        return self.with_meta and self._check_state(row, self.COL_REQUIRED)

    def _is_enabled(self, row):
        return self.with_enable and self._check_state(row, self.COL_ENABLE)

    def _on_row_toggled(self, *_):
        # 不管 _loading 都刷字色：全选、清空、删行时的批量勾选也要同步
        self._refresh_row_colors()
        if not self._loading:
            self._sync_header_state()
            self.changed.emit()

    def _on_header_toggled(self, checked):
        """点表头全选框：勾上 → 所有行全勾；取消 → 所有行全不勾。

        半选状态点击也走这里（nextCheckState 把它当未全选处理 → 全选）。
        批量改行时挡住 changed 只发一次。
        """
        self._loading = True
        try:
            col = self.COL_ENABLE
            for r in range(self.table.rowCount()):
                box = self.table.cellWidget(r, col)
                if box is not None:
                    box.setChecked(checked)
        finally:
            self._loading = False
        self._refresh_row_colors()
        self.changed.emit()

    def _sync_header_state(self):
        """按各行勾选情况更新表头框：全勾=Checked、全不勾=Unchecked、
        部分勾选=PartiallyChecked。空行（占位行）不算数 —— 它本来
        就不发送，别让用户面对一片空白还看到「半选」。"""
        if self._header_box is None:
            return
        total = real = 0
        for r in range(self.table.rowCount()):
            if not self._text(r, self.COL_KEY) and not self._text(r,
                                                                  self.COL_VALUE):
                continue
            total += 1
            if self._is_enabled(r):
                real += 1
        if total == 0 or real == 0:
            state = Qt.CheckState.Unchecked
        elif real == total:
            state = Qt.CheckState.Checked
        else:
            state = Qt.CheckState.PartiallyChecked
        # 程序设置状态不能触发 toggled，否则又回头改行（成环）
        self._header_box.blockSignals(True)
        try:
            self._header_box.setCheckState(state)
        finally:
            self._header_box.blockSignals(False)

    def _on_item_changed(self, item):
        if self._loading:
            return
        # 自增空行：在**最后一行**开始输入就补一行空的，用户不用再去点「新增」。
        # 只认最后一行 —— 往中间的行里改字不该多出一行。
        if (self.auto_extend and item is not None
                and item.row() == self.table.rowCount() - 1
                and self._row_has_content(item.row())):
            self._loading = True
            try:
                self._append_row()
            finally:
                self._loading = False
        self.changed.emit()

    def _row_has_content(self, r):
        """这一行是不是真填了数据（只看 Key / Value）。

        说明/示例单独填了不算 —— 那一行本来就不会发送，不该因此多出空行。
        """
        return bool(self._text(r, self.COL_KEY).strip()
                    or self._text(r, self.COL_VALUE).strip())

    def _show_menu(self, pos):
        menu = QMenu(self)
        menu.addAction(get_icon("add", 14), "添加一行", self.add_row)
        menu.addAction(get_icon("delete", 14), "删除当前行",
                       self.remove_current_row)
        menu.addSeparator()
        menu.addAction(get_icon("close", 14), "清空", self.clear)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.table.currentColumn() == self.COL_VALUE:
                self.add_row()
                return
        elif event.key() == Qt.Key_Insert:
            self.add_row()
            return
        elif event.key() == Qt.Key_Delete:
            self.remove_current_row()
            return
        super().keyPressEvent(event)
