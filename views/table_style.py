#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""参数表格（Params / Headers / Cookie / form-data / urlencode）的显示增强。

两件事：

1. **去掉选中时那条蓝色竖线**
   Windows 原生样式会在选中单元格文字前画一个 focus 竖条，
   和输入框轮廓叠在一起很扎眼。QSS 里唯一能去掉它的写法是
   `outline:0`（要写在 QTableWidget 本身和 `::item:focus` 两处）。

2. **鼠标移入显示「这里可以输入」的轮廓**
   和 Auth 页的 QLineEdit 一个观感：悬停时是白底 + 灰边框，
   轮廓不是画在单元格里，而是用 Paint 事件在表格画完之后补一笔 ——
   QSS 的 `::item:hover` 会把整行所有列（包括类型下拉、必填勾选）
   都描一遍，而只有真正可输入的列才该有输入框轮廓。
   哪一列可编辑由各表格自己回答（`_is_editable_cell(row, col)`），
   文件类型的 Value 是只读的，不给轮廓。
   选中的那一格同样保留轮廓（用户要求），鼠标移开也不消失。

3. **每行之间一条横线**
   表格关了网格线（竖线在参数表里太吵），改成只在行与行之间画一条
   浅横线。一起在同一个 Paint 里画，不额外加控件。

4. **单击即输入 + 输入态鼠标**
   可输入的格子上鼠标变成 I 型光标（Qt.IBeamCursor），
   单击直接进编辑，不用等双击。

5. **类型下拉框**
   form-data / urlencode 的「类型」列是一排单元格内嵌的下拉框。
   这里给出统一的 `FastCombo`（无特效弹出），并用 `CELL_COMBO_QSS`
   把原生箭头藏掉 —— 一整列都是下拉框，箭头纯属噪声。
   ⚠️ **方法下拉不能藏箭头**：URL 行上就那一个下拉，箭头是唯一的
   「这里可以点开」提示，所以它用默认箭头（`FastCombo(hide_arrow=False)`）。
"""

import weakref

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QListView, QTableWidget,
)

from utils import theme
from utils.icon_util import tick_path


# 下拉框的共用外观：描边 + 焦点蓝 + 弹出列表跟随表格观感
_COMBO_BASE_QSS = """
QComboBox {
    border:1px solid #C3CEDD;
    border-radius:3px;
    padding:1px 5px;
    background:#FFFFFF;
    color:#1F2430;
}
QComboBox:hover { border-color:#9FB6D9; }
QComboBox:focus,
QComboBox:on    { border-color:#5B8DEF; }
/* 弹出的列表。
   ⚠️ **别给 ::item 加上下 padding** —— 实测 Windows11 原生行高 29px，
   写了 `padding:3px 8px` 直接被撑到 35px，四个选项撑出一大块白色，
   看着像列表里塞了空行。行距靠 view 自己的 padding（上下各 3px）给，
   ::item 只留左右内边距。
   选中项必须显式写 ::item:selected —— QSS 一旦接管了弹层的绘制，
   selection-background-color 就不管用了（会被画成一大块白底）。
   hover 同理：不写 ::item:hover，鼠标移上去完全没反馈。 */
QComboBox QAbstractItemView {
    border:1px solid #C3CEDD;
    border-radius:3px;
    background:#FFFFFF;
    color:#1F2430;
    outline:0;
    padding:3px;               /* 列表四周留白 = 行间距 */
}
QComboBox QAbstractItemView::item {
    padding:0px 6px;
    border:none;
    background:#FFFFFF;
}
QComboBox QAbstractItemView::item:hover {
    background:#EDF1F8;
    color:#1F2430;
}
QComboBox QAbstractItemView::item:selected {
    background:#5B8DEF;
    color:#FFFFFF;
}
/* 选中项上再悬停：保持蓝色系，只是加深，别闪回浅底白字 */
QComboBox QAbstractItemView::item:selected:hover,
QComboBox QAbstractItemView::item:selected:active {
    background:#4B7BE0;
    color:#FFFFFF;
}
"""

# 参数表格单元格里的下拉：把原生箭头整个藏掉。
# `::drop-down` / `::down-arrow` 都置零宽，右侧只留一点空白。
_HIDE_ARROW_QSS = """
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width:0px;
    border:none;
    background:transparent;
}
QComboBox::down-arrow { image:none; width:0px; height:0px; }
"""

COMBO_QSS = _COMBO_BASE_QSS
CELL_COMBO_QSS = _COMBO_BASE_QSS + _HIDE_ARROW_QSS


class FastCombo(QComboBox):
    """无特效下拉框：点开立刻显示选项，没有淡入淡出和阴影。

    Windows 11 风格会给下拉容器加淡入动画和投影；换掉默认的 view、
    去掉 DropShadow 窗口提示后，弹出就是瞬时的。

    hide_arrow=True 用于参数表里那种「整列都是下拉框」的场景；
    单独一个的下拉（方法、认证类型）保持原生箭头。

    弹出列表的高度/选中/悬停全由 QSS 控制，见 `_COMBO_BASE_QSS` 的注释。
    """

    def __init__(self, parent=None, hide_arrow=False):
        super().__init__(parent)
        self.setView(QListView())
        self.view().setWindowFlags(
            self.view().windowFlags() | Qt.NoDropShadowWindowHint)
        self.setStyleSheet(CELL_COMBO_QSS if hide_arrow else COMBO_QSS)
        self.setCursor(Qt.PointingHandCursor)


# 参数表格的局部样式表。挂在 table 自身上，只影响参数表格，
# 不会波及响应头 / 请求信息里那些只读的表。
TABLE_QSS = """
QTableWidget {
    background:#FFFFFF;
    border:none;
    outline:0;                 /* 去掉 Windows 原生的选中竖线 */
    selection-background-color:#EAF1FE;
    selection-color:#1F2430;
}
QTableWidget::item { padding:3px 6px; border:none; }
QTableWidget::item:focus { border:none; outline:0; }
QTableWidget::item:selected,
QTableWidget::item:selected:hover { background:#EAF1FE; color:#1F2430; }
/* 进入编辑后盖在单元格里的是个 QLineEdit，描蓝边表示「正在输入」 */
QTableWidget QLineEdit {
    border:1px solid #5B8DEF; border-radius:3px;
    padding:1px 4px; background:#FFFFFF;
    selection-background-color:#5B8DEF; selection-color:#FFFFFF;
}
QHeaderView::section {
    background:#F5F7FA; color:#5A6478; padding:5px;
    border:none; border-bottom:1px solid #E3E8EF;
}
"""

# 悬停/选中轮廓框的配色，跟 QLineEdit 的常态描边一致。
# ⚠️ 这里是**函数**而不是常量：常量在 import 时就固化了，
# 切主题时不会跟着变（深色模式下会变成深底上的深描边，等于看不见）。
# 绘制时现取，才能跟上主题切换。
def hover_border():
    """悬停/选中轮廓的颜色。"""
    return theme.color("hover_border")


def row_line():
    """行与行之间那条浅横线的颜色。"""
    return theme.color("row_line")


class HoverOutline(object):
    """记录「当前该描轮廓的单元格矩形」，由表格在 Paint 之后画出来。

    ⚠️ 这里原本是个盖在 viewport 上的 QFrame 覆盖控件，实测行不通：
    grab 出来的边框像素全是白色 —— 覆盖控件和表格内部 viewport 的
    绘制顺序/裁剪不好控，等于白搭一层控件，还多一层事件拦截的风险。

    改成纯数据 + 在表格 Paint 事件末尾自绘，反而更简单可靠：
    一个矩形、一条 1px 描边，没有 z-order 问题；
    它根本不是控件，鼠标事件完全不受影响。
    """

    def __init__(self):
        self._rect = None

    def show_at(self, rect):
        self._rect = rect

    def hide(self):
        self._rect = None

    def isVisible(self):
        return self._rect is not None

    def geometry(self):
        return self._rect if self._rect is not None else QRect()

    def paint(self, painter):
        """在单元格位置画一圈圆角灰边（与 QLineEdit 常态描边同色）。"""
        if self._rect is None or self._rect.isEmpty():
            return
        pen = QPen(hover_border())
        pen.setWidth(1)
        painter.save()
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        # 往内收半个像素，1px 描边正好落在单元格内，不会糊到邻居
        r = QRectF(self._rect.adjusted(0, 0, -1, -1))
        painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
        painter.restore()


def paint_row_lines(table, painter):
    """在每一行的下沿画一条浅横线，用来区分「一行是一条参数」。

    表格的网格线是纵横都画的，参数表里竖线太吵（一个空行配上五道
    竖线，看起来像被切成格子），所以 `setShowGrid(False)` 关掉网格，
    只在这里补横线。行高由 horizontalHeader 决定，所以取 horizontal
    HeaderItem 的 bottom，也就是所有可见数据行的分隔位置。
    """
    header = table.horizontalHeader()
    painter.save()
    pen = QPen(row_line())
    pen.setWidth(1)
    painter.setPen(pen)
    for row in range(table.rowCount()):
        item = table.verticalHeaderItem(row)
        if item is not None and item.isHidden():
            continue          # 隐藏行不画线
        rect = table.visualRect(table.model().index(row, 0))
        if rect.isEmpty():
            continue
        y = rect.bottom()
        # 画在两行之间的那条线上：横线要盖满整个 viewport 宽度，
        # 不然只有第一列底下有线，看起来是断的
        painter.drawLine(0, y, table.viewport().width(), y)
    painter.restore()


def disabled_text_color():
    """未勾选（停用）行的文字色，随主题变化。"""
    return theme.color("disabled_text")


def apply_row_enabled_color(table, row, enabled):
    """按启用状态设置/恢复一行的文字颜色。

    勾选时**清除** ForegroundRole（而不是写死黑色），让默认配色/QSS
    继续生效，浅色下是黑字、深色下是浅字；取消勾选时整行文字变灰，
    一眼就能区分哪些行不发送。
    """
    for col in range(table.columnCount()):
        item = table.item(row, col)
        if item is None:
            continue
        if enabled:
            item.setData(Qt.ForegroundRole, None)
        else:
            item.setForeground(disabled_text_color())


def refresh_enabled_row_colors(table):
    """整表重刷启用/停用行的字色（勾选状态由宿主表格提供）。"""
    check = getattr(table, "_row_enabled_check", None)
    if check is None:
        return
    for row in range(table.rowCount()):
        apply_row_enabled_color(table, row, bool(check(row)))


class ParamTable(QTableWidget):
    """会自绘行分隔线和悬停轮廓的表格。

    ⚠️ 轮廓必须画在 `paintEvent` 里，**不能**用 viewport 的 Paint 事件
    过滤器里另起一个 QPainter —— 那样只在没有选中时生效：一旦某行被
    选中，Qt 走另一条合成路径，把外部 painter 画的东西整块盖掉，
    表现就是「选中某行后悬停不再显示输入框轮廓」。
    在 `paintEvent` 里接着控件自己的 painter 画，选中与否都稳。
    """

    # 弱引用登记所有实例：主题切换时刷新未勾选行的灰字（QSS 管不到 item 的
    # ForegroundRole），窗口销毁后自动清掉。
    _instances = weakref.WeakSet()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.overlay = HoverOutline()
        self._row_enabled_check = None
        ParamTable._instances.add(self)

    def refresh_row_colors(self):
        """按宿主提供的启用判断重刷整表字色（主题切换时也会调用）。"""
        try:
            refresh_enabled_row_colors(self)
        except RuntimeError:
            pass

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        try:
            paint_row_lines(self, painter)
            self.overlay.paint(painter)
        finally:
            painter.end()

    def refresh_overlay(self):
        """轮廓位置变了，让表格重画一次。"""
        self.viewport().update()


def make_hover_outline(parent=None):
    """建一个悬停轮廓记录器（不是控件，parent 参数只为兼容调用习惯）。"""
    return HoverOutline()


def apply_table_qss(table):
    """给参数表格挂上局部样式表。"""
    table.setStyleSheet(TABLE_QSS)
    table.setShowGrid(False)


class CenteredCheckBox(QCheckBox):
    """在单元格里水平垂直居中的勾选框。

    ⚠️ 光在外面算好 geometry 再 setGeometry 是不够的：QTableView 每次
    布局（滚动、resize、repaint 触发的 updateGeometry）都会把 cellWidget
    的 geometry 重设成**整个单元格**，把居中的结果又推回左上角。
    实测外面设成 565,6,18,18（正中），一 grab 就变回 554,3,40,24。

    稳妥做法是记下自己属于哪张表的哪一格，在 resizeEvent 里
    （被表格改大小时必然触发）重新居中。
    """

    def __init__(self, table=None, row=-1, col=-1, parent=None):
        super().__init__(parent if parent is not None else
                         (table.viewport() if table is not None else None))
        self.setFocusPolicy(Qt.NoFocus)
        self._table = table
        self._row = row
        self._col = col
        self._centering = False

    def bind(self, table, row, col):
        self._table, self._row, self._col = table, row, col
        self.recenter()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._centering:
            self.recenter()

    def eventFilter(self, obj, watched):
        """表格重绘时兜底纠正一次。

        ⚠️ `resizeEvent` 不是万能的。QTableView 只在**自己认为 cellWidget
        需要改尺寸**时才发 resize，插行、删行、行位置平移这类只改 y 不改
        尺寸的情况它不发 —— 勾选框就会停在旧位置（整格宽的「大方块」），
        看着就是「错位」。这里借表格的 Paint 事件（每次重绘必然触发）
        做一次幂等纠正：位置对了就立刻返回，几乎没有开销。
        """
        if watched is self._table and obj is self._table.viewport():
            self.recenter()
        return super().eventFilter(obj, watched)

    def recenter(self):
        """按所属单元格的矩形把自己摆到正中。"""
        if self._table is None or self._row < 0 or self._col < 0:
            return
        # 行被删了/还没插进来时 index 会失效，这时没有可对的矩形
        if self._row >= self._table.rowCount():
            return
        # ⚠️ 属主校验：删行后 QTableWidget 会把下面的行整体上移，但控件
        # 里存的 _row 还是旧的 —— 不校验的话，旧控件会按旧行号摆过去，
        # 和该行现在真正的主人叠在一起（表现就是「勾选框消失/错位」）。
        # 位置对不上时宁可不挪，等调用方 rebind 整列再摆正。
        if self._table.cellWidget(self._row, self._col) is not self:
            return
        rect = self._table.visualRect(self._table.model().index(self._row,
                                                               self._col))
        if rect.isEmpty():
            return
        hint = self.sizeHint()
        w = max(hint.width(), 18)
        h = max(hint.height(), 18)
        x = rect.x() + (rect.width() - w) // 2
        y = rect.y() + (rect.height() - h) // 2
        if self.geometry() == QRect(x, y, w, h):
            return
        # 置位守卫：下面的 setGeometry 会再次触发 resizeEvent / eventFilter，
        # 不挡一下就是无限递归
        self._centering = True
        try:
            self.setGeometry(x, y, w, h)
        finally:
            self._centering = False


class HeaderCheckBox(QCheckBox):
    """贴在水平表头某个分节上的「全选」勾选框（三态）。

    行业通用写法：
    - 勾表头 → 下面全部勾上；取消表头 → 下面全部取消；
    - 下面部分勾选时表头显示**半选**（PartiallyChecked）状态。

    实现和 CenteredCheckBox 同一思路：控件挂表头自己的 viewport 上，
    位置靠 Paint 事件兜底纠正（表头分节移动/变宽不单独发信号给控件，
    借每次重绘做一次幂等 recenter，几何没变就立刻返回）。

    ⚠️ **不要 setTristate(True)**：那会让用户点击时在
    未选 → 半选 → 全选之间循环。三态只用来「显示」半选，
    程序里直接 setCheckState(PartiallyChecked) 就能画出来；
    用户点击的行为由 nextCheckState 自己定：
    全选状态点击 → 全部取消；其余状态（含半选）点击 → 全部勾上。
    """

    def __init__(self, header=None, col=0, parent=None):
        super().__init__(parent if parent is not None else
                         (header.viewport() if header is not None else None))
        self._header = header
        self._col = col
        self._centering = False
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(cell_check_qss())
        if header is not None:
            header.viewport().installEventFilter(self)

    def nextCheckState(self):
        """点击表头勾选框的状态走向（行业通用：半选点击 = 全选）。"""
        self.setCheckState(Qt.Unchecked
                           if self.checkState() == Qt.Checked
                           else Qt.Checked)

    def recenter(self):
        """把自己摆到所属分节的正中间。

        ⚠️ 尺寸公式必须和 CenteredCheckBox（数据行的勾选框）一致：
        max(sizeHint, 18)。表头框若是另一种尺寸（比如只取指示器的
        16px），样式画 ✓ 时的内偏移不同，表头的勾会比行里的偏右一点，
        上下对比看着别扭（实测踩过）。同尺寸 => 同偏移 => 上下对齐。
        """
        hh = self._header
        if hh is None or self._col >= hh.count():
            return
        x0 = hh.sectionViewportPosition(self._col)
        w = hh.sectionSize(self._col)
        h = hh.height()
        if w <= 0 or h <= 0:
            return
        hint = self.sizeHint()
        bw = max(hint.width(), 18)
        bh = max(hint.height(), 18)
        geo = QRect(x0 + (w - bw) // 2, (h - bh) // 2, bw, bh)
        if self.geometry() == geo:
            return
        self._centering = True
        try:
            self.setGeometry(geo)
        finally:
            self._centering = False

    def eventFilter(self, obj, watched):
        """表头每次重绘都兜底纠正一次位置（幂等，几何没变就跳过）。"""
        try:
            if self._header is not None and watched is self._header.viewport():
                self.recenter()
        except RuntimeError:
            # 程序退出阶段 Python 对象还在、C++ 的 QHeaderView 已析构，
            # 此时 viewport() 会抛 RuntimeError —— 直接放行别拦事件
            return False
        return super().eventFilter(obj, watched)


# 表格单元格里勾选框的局部样式。
#
# 全局 QSS 给 `QWidget` 设了白底、又给 `QCheckBox::indicator` 设了白底
# —— 勾选框放在参数表里，选中行的浅蓝高亮会被它自带的那块白色切断，
# 一行里颜色不齐。这里把**控件本体**和**未勾选的指示器**全改成透明，
# 让行的背景色透上来；勾选态保留蓝底白勾（在哪行上都看得清）。
#
# ⚠️ 控件级样式表的优先级高于全局样式表：这里只要写了 `::indicator`
# 的 background，全局里 checked 的蓝底就不参与合并了 —— 所以各个
# 状态必须在这份里写全，不能只写透明那一条。
_CELL_CHECK_QSS = [None]


def cell_check_qss():
    """表格勾选框共用的局部样式表（带运行时画的对勾图，只建一次）。"""
    if _CELL_CHECK_QSS[0] is None:
        tick = tick_path(16)
        img = (" image:url(%s);" % tick.replace("\\", "/")) if tick else ""
        _CELL_CHECK_QSS[0] = """
QCheckBox { background: transparent; }
QCheckBox::indicator {
    width:14px; height:14px; border-radius:3px;
    border:1px solid #C9D2E0; background: transparent;
}
QCheckBox::indicator:hover { border-color:#5B8DEF; }
QCheckBox::indicator:checked {
    background:#5B8DEF; border-color:#5B8DEF;%(img)s
}
""" % {"img": img}
    return _CELL_CHECK_QSS[0]


def install_required_check(table, row, col, required, on_change=None, tip=None):
    """在 (row, col) 放一个居中的勾选框，返回该控件。

    tip 不传时用「必填」的默认提示；启用列那种不是必填语义的
    勾选框传自己的文案。
    """
    box = CenteredCheckBox(table)
    box.setStyleSheet(cell_check_qss())
    box.setChecked(bool(required))
    box.setToolTip(tip or "勾选后该参数为必填，发送时不能为空")
    if on_change is not None:
        box.toggled.connect(on_change)
    table.setCellWidget(row, col, box)
    box.bind(table, row, col)
    # 勾选框自己当事件过滤器，盯表格的 Paint 事件做兜底纠正（见 eventFilter）
    table.viewport().installEventFilter(box)
    return box


def remove_required_check(table, row, col):
    """删行前把该行的勾选框从事件过滤器里摘掉。

    `setCellWidget` 换了控件不会自动摘掉旧控件装的事件过滤器，
    留着就是悬垂引用 —— 行删掉后旧勾选框仍会在每次重绘时被拉去
    对一个已不存在的行算 geometry。
    """
    box = table.cellWidget(row, col)
    if box is not None:
        table.viewport().removeEventFilter(box)
        table.removeCellWidget(row, col)


def recenter_required_checks(table, col):
    """列宽/行高变化后把该列**所有行**的勾选框重新摆正。

    ⚠️ 必须重排整列，不能只排变化的那一行。
    勾选框的 y 是按 `visualRect()` 算的，而 `visualRect` 里含行的 y 偏移 ——
    任何一行的行高变了，它下面所有行的 y 都跟着挪。
    实测：把第 0 行行高从 30 改成 48，第 1、2 行的勾选框原地不动，
    整体偏上 18px，就是这里漏了。
    （`verticalHeader().sectionResized` 只对行高变化的那一行发信号。）
    """
    for row in range(table.rowCount()):
        box = table.cellWidget(row, col)
        if box is not None:
            box.bind(table, row, col)


def update_hover_outline(table, pos, outline, is_editable):
    """按鼠标位置更新轮廓和鼠标样式。

    - 指针在可输入的格子上：描轮廓 + 换成 I 型光标（提示可输入）；
    - 指针在不可输入的格子（类型下拉 / 必填勾选 / 只读的文件名）上：
      撤掉轮廓，光标恢复普通箭头；
    - 鼠标完全离开表格时：**不清轮廓** —— 选中那一格的轮廓要留着
      （用户要求：选中某行时也要有修改 2 的效果）。

    is_editable(row, col) 由各表格实现。
    """
    idx = table.indexAt(pos)
    viewport = table.viewport()
    if idx.isValid() and is_editable(idx.row(), idx.column()):
        rect = table.visualRect(idx).adjusted(1, 1, -1, -1)
        if not rect.isEmpty():
            outline.show_at(rect)
            viewport.setCursor(Qt.IBeamCursor)   # I 型：这里能输入
            viewport.update()
            return
    viewport.setCursor(Qt.ArrowCursor)
    if outline.isVisible():
        viewport.update()

def refresh_outline_for_selection(table, outline, is_editable):
    """选中格变化后刷新轮廓。

    选中态也保留输入框轮廓（用户要求：选中某行时也要有悬停那套效果），
    所以选中一个可编辑的格子时把轮廓挂到它身上；选中不可编辑的格子
    （类型下拉 / 必填勾选）时撤掉轮廓。

    光标不在这里动 —— I 型光标只跟随鼠标实际所在的格子，
    用键盘方向键换选中格时鼠标可能停在别处，这时显示 I 型会骗人。
    """
    idx = table.currentIndex()
    if not idx.isValid() or not is_editable(idx.row(), idx.column()):
        outline.hide()
        table.viewport().update()
        return
    rect = table.visualRect(idx).adjusted(1, 1, -1, -1)
    if rect.isEmpty():
        outline.hide()
    else:
        outline.show_at(rect)
    table.viewport().update()


def _refresh_all_row_colors():
    """主题切换后，把所有登记表格里的停用行灰字换成当前主题色。"""
    for table in list(ParamTable._instances):
        table.refresh_row_colors()


theme.add_reapply_hook(_refresh_all_row_colors)
