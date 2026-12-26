#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""左侧导航树：搜索框 + 文件夹/请求列表。

要点：
- 文件夹可嵌套，请求挂在文件夹下；
- 支持拖拽移动（跨目录移动请求、把目录拖进目录、拖到请求上方做排序）；
- 搜索框实时过滤，命中请求时展开其所在目录并只显示匹配项。
"""

from PySide6.QtCore import QMimeData, QPoint, QRect, Qt, Signal
from PySide6.QtGui import (
    QAction, QColor, QDrag, QFont, QFontMetrics, QIcon, QPainter, QPalette,
    QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QLineEdit, QMenu, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from models import repo
from models.repo import NODE_FOLDER, NODE_REQUEST
from utils import theme
from utils.icon_util import get_icon
from utils.method_color import method_color, method_label_text

MIME_TYPE = "application/x-httptools-node"
MIME_TYPE_KEY = "application/x-httptools-type"

# 右键菜单的悬停高亮色。跟树的 hover 底色（#EDF1F8）同一套配色，
# 菜单里选中项仍然是主题蓝 #5B8DEF 白字。
MENU_HOVER_BG = "#EDF1F8"
MENU_SELECTED_BG = "#5B8DEF"

MENU_QSS = """
QMenu {
    background:#FFFFFF;
    border:1px solid #E3E8EF;
    padding:4px;
}
QMenu::item {
    padding:6px 26px 6px 12px;
    border-radius:4px;
    margin:1px 2px;
    color:#1F2430;
}
/* hover 必须是「未选中」限定：不加 :!selected 的话，鼠标停在
   「删除」上时会连分隔线一起染色，看着像整行被选中。
   也不能加 :inactive —— Qt6 会把整条规则降级成全匹配。 */
QMenu::item:hover:!selected {
    background:%(hover)s;
    color:#1F2430;
}
QMenu::item:selected {
    background:%(selected)s;
    color:#FFFFFF;
}
QMenu::separator {
    height:1px;
    background:#EDEFF4;
    margin:4px 8px;
}
""" % {"hover": MENU_HOVER_BG, "selected": MENU_SELECTED_BG}



class MethodTextDelegate(QStyledItemDelegate):
    """请求行左侧的「方法名彩色文字」，替代原来的 16px 小图标。

    为什么不用 setIcon：图标槽是 16px 见方的，`DELETE` 六个字母塞进去
    就是一团糊；而且 iconSize 是**整棵树统一**的，把图标槽拉宽会把
    目录行也一起推右。所以自己画：

    1. 先让样式把背景画好 —— 传空文本进 `drawControl(CE_ItemViewItem)`，
       QSS 的 `:hover` / `:selected` 照样生效，和目录行完全一致；
    2. 再在文字区手写两段：方法名（`method_color` 的颜色 + 粗体）、
       请求名（正常字色，超长按省略号截断）。

    方法名占**固定宽度的一列**（按最宽的 "POST" 算），方法名在里面
    左对齐，请求名从列尾开始 —— 这样 LIST 里每一行的请求名都对齐成
    一列，不会因为 GET 比 POST 短一行就往前挪。

    目录 / 搜索节点没有 method 字段，直接走默认绘制。
    """

    # 方法名相对界面默认字号缩小多少号（想再大/再小改这个数）
    FONT_DELTA = 1
    # 方法名列和方法列后面那句请求名之间留多少像素
    GAP = 6
    # 方法列宽按这几个短名里最宽的算（要和 method_color 的短名对得上）
    COLUMN_BASELINE = ("GET", "POST", "PUT", "DEL")

    @classmethod
    def method_font(cls, base):
        """请求行方法名的字体：默认字体 + 粗体 + 缩小 FONT_DELTA 号。"""
        font = QFont(base)
        font.setBold(True)
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(1.0, font.pointSizeF() - cls.FONT_DELTA))
        elif font.pixelSize() > 0:
            font.setPixelSize(max(1, font.pixelSize() - cls.FONT_DELTA))
        return font

    @classmethod
    def method_column_width(cls, base_font):
        """方法列宽（所有方法共用），不够长的补空白，让请求名左边缘对齐。"""
        fm = QFontMetrics(cls.method_font(base_font))
        return max(fm.horizontalAdvance(m) for m in cls.COLUMN_BASELINE)

    def paint(self, painter, option, index):
        info = index.data(Qt.UserRole) or {}
        method = info.get("method") if isinstance(info, dict) else None
        if not method or info.get("type") != NODE_REQUEST:
            super().paint(painter, option, index)
            return

        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        # 文本和图标都清掉，只让样式画背景（选中/悬停底色 + QSS padding）
        opt.text = ""
        opt.icon = QIcon()
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter,
                          widget)

        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText,
                                    opt, widget)
        if rect.width() <= 0 or rect.height() <= 0:
            return
        # 请求行没有图标，文字区会顶到图标槽左边；补一个图标宽度的缩进，
        # 让请求名和目录名左对齐（视觉上像同一列）。
        icon_w = opt.decorationSize.width() if not opt.decorationSize.isEmpty() else 0
        if icon_w:
            rect.setLeft(rect.left() + icon_w + 2)

        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setClipRect(rect)

        method_font = self.method_font(opt.font)
        method_w = self.method_column_width(opt.font)
        painter.setFont(method_font)
        # 方法色在蓝底/白底上都够醒目，选中态也不换成白色
        painter.setPen(QColor(method_color(method)))
        painter.drawText(QRect(rect.x(), rect.y(), method_w, rect.height()),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         method_label_text(method))

        name_rect = QRect(rect.x() + method_w + self.GAP, rect.y(),
                          max(0, rect.width() - method_w - self.GAP),
                          rect.height())
        nfm = QFontMetrics(opt.font)
        name = nfm.elidedText(text, Qt.ElideRight, name_rect.width())
        painter.setFont(opt.font)
        if selected:
            # 选中底是浅蓝 #D6E4FF（深色档 #2A3648），字色与 QSS 的
            # `color:#1F2430` 同步（theme.item_text_selected）
            painter.setPen(theme.color("item_text_selected"))
        else:
            painter.setPen(opt.palette.color(QPalette.ColorRole.Text))
        painter.drawText(name_rect, Qt.AlignLeft | Qt.AlignVCenter, name)
        painter.restore()


class SidebarTree(QTreeWidget):
    """左侧树。

    拖拽必须在这个 QTreeWidget 子类上重写：Sidebar 是外层 QWidget，
    它上面的 startDrag/dropEvent 永远收不到事件（事件由树自己处理），
    结果就是「界面被拖动了但数据库没写」。

    拖拽过程中的视觉反馈：
    - 悬停的目录行整行高亮（蓝底虚线框），提示「会放到这里」；
    - 状态栏给出「移动到 xxx」的文案；
    - 不允许放置时该行标红，提示不能放。
    """

    # 拖拽落点高亮用的三个角色，配合 paintEvent 自绘，
    # 避免去改全局 QSS（QSS 里没法表达「仅拖拽时」这一状态）
    HILITE_OK = "#D6E4FF"
    HILITE_BAD = "#FBDDDD"

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self._owner = owner
        # 拖拽落点：(item, 是否允许放置, 落点模式)
        # mode: "into"=放进这个节点 / "above"/"below"=插到它前面或后面（排序）
        self._drop_item = None
        self._drop_allowed = True
        self._drop_mode = ""
        # 不要开 mouseTracking：QAbstractItemView 在 mouseTracking 下的
        # 拖拽判定路径与默认不同，会影响拖拽启动。
        # 拖拽过程中的 dragMoveEvent 本来就会持续触发，够用了。

    # ---------------------------------------------------------- 拖出去

    def startDrag(self, actions):
        item = self.currentItem()
        if item is None:
            return
        info = item.data(0, Qt.UserRole) or {}
        if info.get("type") == "root" or info.get("id") is None:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_TYPE, str(info.get("id")).encode())
        mime.setData(MIME_TYPE_KEY, str(info.get("type")).encode())
        drag.setMimeData(mime)

        # 拖拽时跟随鼠标的小标签，写明拖着的是谁。
        # 用 QPixmap 直接绘制，不新建 QLabel 控件（临时控件在拖拽期间的
        # 创建/销毁容易引入焦点与事件问题）。
        text = item.text(0) or " "
        fm = QFontMetrics(self.font())
        w = fm.horizontalAdvance(text) + 18
        h = fm.height() + 10
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(theme.color("drop_ok"))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(0, 0, w, h, 4, 4)
        # 蓝底上的文字必须是亮的，深色模式下反过来
        painter.setPen(QColor("#0F1115") if theme.is_dark()
                       else QColor("#FFFFFF"))
        painter.drawText(pm.rect(), Qt.AlignCenter, text)
        painter.end()
        drag.setPixmap(pm)
        drag.setHotSpot(QPoint(10, h // 2))

        try:
            # 必须显式传 MoveAction：
            # exec() 不传 action 时默认只支持 CopyAction，而树配的是
            # setDefaultDropAction(MoveAction)，两边不一致会让拖拽被判定失败，
            # 表现为「选中请求后拖不动」。
            drag.exec(Qt.MoveAction)
        finally:
            # 拖到窗口外松手（没有 dropEvent）时也要清掉落点提示和状态
            self._end_drag()

    # ---------------------------------------------------------- 拖进来

    def dragEnterEvent(self, event):
        if not event.mimeData().hasFormat(MIME_TYPE):
            event.ignore()
            return
        # 父类负责进入 DraggingState（自动滚动、状态机都靠它）。
        # 我们的 mime 类型不在 Qt 的默认清单里，父类多半会 ignore 而不进
        # DraggingState —— 那样拖到边缘不会自动滚动，所以这里补一手。
        super().dragEnterEvent(event)
        self.setState(QAbstractItemView.State.DraggingState)
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._end_drag()
        super().dragLeaveEvent(event)

    def _end_drag(self):
        """清掉落点提示并把视图状态复位。

        我们自己接管了 dropEvent，没走父类的收尾逻辑，状态机不会自动
        回 NoState —— 不复位的话拖拽结束后树还停在「正在拖」的状态。
        """
        self._clear_hilite()
        self._set_hint("")
        try:
            self.setState(QAbstractItemView.State.NoState)
        except (AttributeError, TypeError):
            pass

    def _indicator_at(self, pos, target):
        """落点相对目标行的位置："above" / "into" / "below"。

        ⚠️ **不能读 `dropIndicatorPosition()`** —— 那是
        QAbstractItemView::dragMoveEvent 内部算出来的，而这里重写了
        那个方法；实测它一直停在 OnItem，于是
        `indicator == AboveItem` 永远不成立，「拖到请求上方排序」全被拒
        （表现就是「不能拖拽排序」）。按行高的上下四分之一自己判最稳。
        """
        if target is None:
            return "into"
        rect = self.visualItemRect(target)
        if rect.height() <= 0:
            return "into"
        edge = max(5, rect.height() // 4)
        y = pos.y()
        if y < rect.top() + edge:
            return "above"
        if y > rect.bottom() - edge:
            return "below"
        return "into"

    def _drag_source(self, event):
        """从 mime 里取 (id, type)；取不到返回 (None, None)。"""
        try:
            node_id = int(bytes(event.mimeData().data(MIME_TYPE)).decode())
            node_type = bytes(event.mimeData().data(MIME_TYPE_KEY)).decode()
        except (ValueError, TypeError):
            return None, None
        return node_id, node_type

    def _is_descendant_target(self, event, info):
        """拖目录时，落点是不是它自己的子孙（含它自己所在的位置）。"""
        node_id, node_type = self._drag_source(event)
        if node_type != NODE_FOLDER or node_id is None:
            return False
        tid = info.get("id")
        if info.get("type") == NODE_FOLDER and tid and \
                repo.is_descendant_folder(node_id, tid):
            return True
        parent = self._owner._parent_for_target(info)
        return repo.is_descendant_folder(node_id, parent)

    def dragMoveEvent(self, event):
        if not event.mimeData().hasFormat(MIME_TYPE):
            event.ignore()
            return
        # 先让父类跑一遍（自动滚动 / 内部状态），落点位置由我们自己算
        super().dragMoveEvent(event)

        pos = event.position().toPoint()
        target = self.itemAt(pos)
        if target is None:
            # 空白处 = 顶级末尾
            self._clear_hilite()
            self._set_hint("松手后移动到顶级末尾")
            event.acceptProposedAction()
            return

        info = target.data(0, Qt.UserRole) or {}
        # 拖到自己身上：不允许。
        # 注意：这里依然 accept，只用 _drop_allowed=False 表示「不可放」。
        # 若用 event.ignore()，Qt 会把整个拖拽当成被拒绝，部分平台会直接
        # 中断拖拽甚至让源视图取消移动 —— 表现就是「拖不动」。
        if self._is_self(event, info):
            self._hilite(target, False, "into")
            self._set_hint("不能放到自己身上")
            event.acceptProposedAction()
            return

        if self._is_descendant_target(event, info):
            self._hilite(target, False, "into")
            self._set_hint("不能把目录放进它自己的子目录里")
            event.acceptProposedAction()
            return

        mode = self._indicator_at(pos, target)
        if info.get("type") == NODE_REQUEST:
            if mode == "into":
                self._hilite(target, False, "into")
                self._set_hint("拖到请求的上方 / 下方可排序，或拖到目录上")
            else:
                self._hilite(target, True, mode)
                self._set_hint("松手后插到「%s」%s" % (
                    target.text(0), "上方" if mode == "above" else "下方"))
            event.acceptProposedAction()
            return

        # 目录：中间 = 放进去；上下 = 和它同级排序
        if mode == "into":
            self._hilite(target, True, "into")
            self._set_hint("松手后移动到目录「%s」" % target.text(0))
        else:
            self._hilite(target, True, mode)
            self._set_hint("松手后插到目录「%s」%s" % (
                target.text(0), "前面" if mode == "above" else "后面"))
        event.acceptProposedAction()

    def dropEvent(self, event):
        if not event.mimeData().hasFormat(MIME_TYPE):
            event.ignore()
            return

        node_id, node_type = self._drag_source(event)
        if node_id is None:
            event.ignore()
            return

        # 落点按鼠标坐标算（拖拽时 currentItem 仍是被拖拽的节点自己）
        pos = event.position().toPoint()
        target = self.itemAt(pos)
        if target is None:
            tinfo = {"type": "root", "id": 0}   # 空白处 = 顶级末尾
            mode = "into"
        else:
            tinfo = target.data(0, Qt.UserRole) or {}
            mode = self._indicator_at(pos, target)

        # 落在自己身上、或把目录拖进自己的子孙：不落库，也不报错
        if ((tinfo.get("id") == node_id and node_type == tinfo.get("type"))
                or self._is_descendant_target(event, tinfo)):
            self._end_drag()
            event.acceptProposedAction()
            return

        try:
            self._owner._apply_drop(node_id, node_type, tinfo, mode)
        except ValueError as e:
            self._owner.status_message.emit(str(e))
            self._end_drag()
            event.acceptProposedAction()
            return

        # 高亮要在重建树之前清掉，否则 _drop_item 指向即将被销毁的节点
        self._end_drag()
        event.acceptProposedAction()
        self._owner.after_drop(node_id, node_type)

    @staticmethod
    def _is_self(event, info):
        try:
            node_id = int(bytes(event.mimeData().data(MIME_TYPE)).decode())
            node_type = bytes(event.mimeData().data(MIME_TYPE_KEY)).decode()
        except (ValueError, TypeError):
            return False
        return info.get("id") == node_id and info.get("type") == node_type

    # ---------------------------------------------------------- 高亮

    def _hilite(self, item, allowed=True, mode="into"):
        if (self._drop_item is item and self._drop_allowed == allowed
                and self._drop_mode == mode):
            return
        old = self._drop_item
        self._drop_item = item
        self._drop_allowed = allowed
        self._drop_mode = mode
        # 只重绘受影响的两行，整棵树重绘在长列表上会闪
        for it in (old, item):
            if it is not None:
                try:
                    self.viewport().update(self.visualItemRect(it))
                except RuntimeError:
                    # 节点可能已被重建销毁
                    pass

    def _clear_hilite(self):
        old = self._drop_item
        self._drop_item = None
        self._drop_mode = ""
        if old is not None:
            try:
                self.viewport().update(self.visualItemRect(old))
            except RuntimeError:
                pass

    def _set_hint(self, text):
        self._owner.status_message.emit(text)

    def paintEvent(self, event):
        """先让 Qt 画正常的树，再补一层落点提示。

        - 放进目录（into）：整行浅蓝底 + 虚线框，表示「放到这一层里」；
        - 排序（above/below）：只画一条插入线 + 端点小圆点，
          表示「插到这两行之间」—— 整行染色会让人误以为是要放进这一行。
        """
        super().paintEvent(event)
        item = self._drop_item
        if item is None:
            return
        try:
            rect = self.visualItemRect(item)
        except RuntimeError:
            self._drop_item = None
            return
        if not rect.isValid():
            return

        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing, True)
        color = theme.color("drop_ok" if self._drop_allowed else "drop_bad")

        if self._drop_mode in ("above", "below"):
            y = rect.top() if self._drop_mode == "above" else rect.bottom()
            left = max(4, rect.left() + 4)
            right = self.viewport().width() - 8
            pen = QPen(color)
            pen.setWidth(2)
            p.setPen(pen)
            p.drawLine(left, y, right, y)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPoint(left, y), 3, 3)
            p.end()
            return

        # 整行铺满（视觉上是「这一目录」被选中），而不是只覆盖文字宽度
        row = QRect(0, rect.top(), self.viewport().width(), rect.height())
        # 底色跟着主题走：深色模式下用深一档的蓝/红，压在深底上才看得见
        fill = QColor(color)
        if theme.is_dark():
            fill.setAlpha(90)
        else:
            fill.setAlpha(210)
        p.fillRect(row, fill)
        pen = QPen(color)
        pen.setWidth(2)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawRect(row.adjusted(1, 1, -2, -2))
        p.end()


class Sidebar(QWidget):
    """左栏整体：搜索框 + 树。"""

    open_request = Signal(int)
    status_message = Signal(str)
    tree_changed = Signal()
    # 请求被删除时发出，参数是被删掉的请求 id（一次可多个，
    # 因为删目录会级联删掉里面的请求）
    requests_deleted = Signal(list)
    # 选中项变化时发出，参数是 {"type": "folder"/"request"/"root", "id": int}，
    # 没选中任何节点时 type 为 None。工具栏「导出」按钮据此决定能不能点。
    selection_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build_ui()
        self._connect()
        self.refresh()

    # ------------------------------------------------------------ UI

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 搜索框
        search_bar = QWidget()
        sbl = QHBoxLayout(search_bar)
        sbl.setContentsMargins(8, 8, 6, 6)
        sbl.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索名称 / URL / Body")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.addAction(
            get_icon("search", 14), QLineEdit.LeadingPosition)
        sbl.addWidget(self.search_edit)
        lay.addWidget(search_bar)

        # 树（拖拽逻辑在 SidebarTree 里，事件由树自己处理）
        self.tree = SidebarTree(self)
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(self.tree.iconSize())
        # 请求行的方法名是自绘的彩色文字（见 MethodTextDelegate），
        # 不再用 http_get.png 那套 16px 小图标
        self.tree.setItemDelegate(MethodTextDelegate(self.tree))
        self.tree.setDragDropMode(QAbstractItemView.DragDrop)
        self.tree.setDefaultDropAction(Qt.MoveAction)
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        # Qt 自带的落点指示线不显示：落点提示由 SidebarTree.paintEvent
        # 自己画（排序画插入线、放进目录画整行底色），两套一起画会重影
        self.tree.setDropIndicatorShown(False)
        # ExtendedSelection：Ctrl+点选多个、Shift+点选一批。
        # 拖拽仍只拖 currentItem（见 SidebarTree.startDrag），不受影响。
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.setUniformRowHeights(True)
        self.tree.setExpandsOnDoubleClick(True)
        lay.addWidget(self.tree, 1)

        self._loading = False

    def _connect(self):
        self.search_edit.textChanged.connect(self._on_search)
        self.tree.itemClicked.connect(self._on_click)
        # 双击时 itemClicked 已经先触发过一次；再接 itemDoubleClicked
        # 会把同一个请求 open_request 两遍（虽被去重但白白刷新状态）
        self.tree.customContextMenuRequested.connect(self._show_menu)
        # currentItemChanged 比 itemClicked 更全：选中态也可以是键盘方向键
        # 造成的，另外 refresh 重建后也会发。工具栏「导出」按钮靠它启用/禁用。
        self.tree.currentItemChanged.connect(self._on_selection_changed)
        # 空白处右键也算「自定义右键」的路径，这里不额外接 contextMenuEvent：
        # customContextMenuRequested 会带上真实坐标，能区分点没点到节点。
        self.tree.setDragDropOverwriteMode(False)
        self._loading_search = False

    # ------------------------------------------------------------ 构建

    def refresh(self, clear_selection=True, collapse_all=True):
        """全量重建树。

        默认同时也是「刷新」的语义：
        - clear_selection：重建后不选中任何节点（currentItem 为 None）；
        - collapse_all：所有目录都处于收缩状态，需要用户自己点开。

        内部调用（新建/删除后）会显式传 clear_selection=False，
        好让调用方紧接着把选中态落到合适的节点上。

        clear_selection=False 时会**尽量保持用户当前的选中与展开状态**：
        重建前记下正在选的节点 id，重建后原样还原。这样即使补偿逻辑没跑
        （或跑得比用户的点击晚），屏幕上高亮的仍然是用户自己点的那一项，
        不会出现「选中跳到别处」。
        """
        self._loading = True
        expanded = set() if collapse_all else self._expanded_ids()
        # 重建前记下当前选中的是谁，用于 clear_selection=False 时原样还原
        keep_id, keep_type = None, None
        if not clear_selection:
            cur = self.tree.currentItem()
            if cur is not None:
                cinfo = cur.data(0, Qt.UserRole) or {}
                keep_id, keep_type = cinfo.get("id"), cinfo.get("type")

        # clear() 之后 QTreeWidget 会自己选上第一个新节点（根），
        # 先关掉自动选中，避免「刷新后根目录莫名其妙高亮」
        self.tree.setCurrentItem(None)
        self.tree.clear()
        # 清掉搜索态的残留：刷新后树里是完整目录，输入框也该是空的
        if self.search_edit.text():
            self._loading_search = True
            self.search_edit.clear()
            self._loading_search = False

        # 顶级节点 = 顶级目录（ParentId=0）+ 顶级请求（FolderId=0）。
        # 早期版本会在这里多出一条自动创建的「全部接口」目录记录，
        # 现已废弃：新库不建，老库由 repo.ensure_schema() 时的
        # _remove_legacy_root_folder() 清掉，所以这里见到的
        # 每一个目录都是用户自己建的，不再有特殊节点。
        folders, reqs = repo.folder_children(repo.ROOT)
        for f in folders:
            self.tree.addTopLevelItem(self._make_folder_item(f, expanded))
        for r in reqs:
            self.tree.addTopLevelItem(self._make_request_item(r))

        if clear_selection:
            self.tree.setCurrentItem(None)
            self.tree.clearSelection()
        elif keep_id is not None and keep_type != "root":
            # 原样还原用户原来的选中（节点若已被删则什么也不做）
            item = self._find(keep_id, keep_type)
            if item is not None:
                self._reveal_ancestors(item)
                self.tree.setCurrentItem(item)
        self._loading = False
        self.tree_changed.emit()

    def _make_folder_item(self, frow, expanded):
        item = QTreeWidgetItem([frow["FolderName"]])
        item.setIcon(0, get_icon("folder", 16))
        item.setData(0, Qt.UserRole, {"type": NODE_FOLDER, "id": frow["PkId"]})
        item.setToolTip(0, "目录 · %s" % frow["FolderName"])

        sub, reqs = repo.folder_children(frow["PkId"])
        for s in sub:
            item.addChild(self._make_folder_item(s, expanded))
        for r in reqs:
            item.addChild(self._make_request_item(r))

        # 只在 expanded 里（refresh 时做过快照 / 全部展开）才展开，
        # 其余一律收缩 —— 不再「根层目录默认展开」，
        # 否则刷新后看上去还是开着的。
        item.setExpanded(frow["PkId"] in expanded)
        return item

    def _make_request_item(self, rrow):
        item = QTreeWidgetItem([rrow["Name"]])
        # 方法不再走图标，而是由 MethodTextDelegate 画成彩色文字，
        # 方法名随节点数据带下去（delegate 里读 UserRole 的 method）。
        method = rrow.get("Method", "GET")
        item.setData(0, Qt.UserRole,
                     {"type": NODE_REQUEST, "id": rrow["PkId"],
                      "method": method})
        tip = "%s\n%s" % (method, rrow.get("Url", ""))
        if rrow.get("LastStatus"):
            tip = "%s\n上次: %s (%s ms)" % (
                tip, rrow["LastStatus"], int(rrow.get("LastDuration") or 0))
        item.setToolTip(0, tip)
        return item

    def _expanded_ids(self):
        ids = set()

        def walk(item):
            for i in range(item.childCount()):
                ch = item.child(i)
                if ch.isExpanded():
                    info = ch.data(0, Qt.UserRole) or {}
                    if info.get("type") == NODE_FOLDER:
                        ids.add(info.get("id"))
                walk(ch)

        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            # ⚠️ walk 只检查子节点，顶级目录自己的展开态也要记进来，
            # 否则局部刷新后所有展开着的顶级目录都会被折叠回去
            if top.isExpanded():
                info = top.data(0, Qt.UserRole) or {}
                if info.get("type") == NODE_FOLDER:
                    ids.add(info.get("id"))
            walk(top)
        return ids

    # ------------------------------------------------------------ 搜索

    def _on_search(self, text):
        if getattr(self, "_loading_search", False):
            return
        keyword = text.strip()
        if not keyword:
            self.refresh()
            return
        self._loading = True
        self.tree.clear()
        hits = repo.search(keyword)
        folders = {f["PkId"]: f for f in repo.list_all_folders()}

        root = QTreeWidgetItem(["搜索结果 (%d)" % len(hits)])
        root.setIcon(0, get_icon("search", 16))
        root.setData(0, Qt.UserRole, {"type": "root", "id": 0})
        self.tree.addTopLevelItem(root)

        # 按所在目录分组，直观看出命中分布
        groups = {}
        for r in hits:
            groups.setdefault(r["FolderId"], []).append(r)

        for fid, rows in groups.items():
            if fid == repo.ROOT:
                gitem = root
            else:
                path = []
                cur = fid
                guard = 0
                while cur and cur in folders and guard < 32:
                    f = folders[cur]
                    path.append(f["FolderName"])
                    cur = f["ParentId"]
                    guard += 1
                label = " / ".join(reversed(path)) or "根目录"
                gitem = QTreeWidgetItem(["%s (%d)" % (label, len(rows))])
                gitem.setIcon(0, get_icon("folder", 16))
                gitem.setData(0, Qt.UserRole, {"type": NODE_FOLDER, "id": fid})
                root.addChild(gitem)
            for r in rows:
                gitem.addChild(self._make_request_item(r))
            gitem.setExpanded(True)
        root.setExpanded(True)
        self._loading = False

    def clear_search(self):
        self.search_edit.clear()
        self.refresh()

    # ------------------------------------------------------------ 交互

    def _on_click(self, item, column):
        info = item.data(0, Qt.UserRole) or {}
        if info.get("type") != NODE_REQUEST:
            return
        # Ctrl/Shift 多选点的是「挑选要删的行」，不能顺手把请求打开，
        # 否则每点一行就弹一个标签页
        mods = QApplication.keyboardModifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier
                   | Qt.KeyboardModifier.ShiftModifier):
            return
        self.open_request.emit(info["id"])

    def _on_double_click(self, item, column):
        self._on_click(item, column)

    def _on_selection_changed(self, item, _prev=None):
        self.selection_changed.emit(self.current_node())

    def current_node(self):
        """当前选中节点的 {type, id}；没选中任何节点时返回 None。

        工具栏「导出」靠它判断能不能点：没选中就返回 None，
        选中请求/目录则给出对应类型和 id。
        """
        item = self.tree.currentItem()
        if item is None:
            return None
        info = item.data(0, Qt.UserRole)
        if not isinstance(info, dict) or info.get("id") is None:
            return None
        return {"type": info.get("type"), "id": info.get("id")}

    def requests_under_node(self, node):
        """节点下要导出的请求 id 列表（按库里 Seq 顺序）。

        - 选中请求：就它自己
        - 选中目录：该目录**及其所有子目录**里的请求（导整棵子树）
        - 其它（root / 搜索结果节点）：返回空，调用方据此禁用按钮
        """
        if not node:
            return []
        ntype, nid = node.get("type"), node.get("id")
        if ntype == NODE_REQUEST:
            return [nid]
        if ntype != NODE_FOLDER:
            return []

        folders = {f["PkId"]: f for f in repo.list_all_folders()}
        requests = repo.list_all_requests()
        # 先按目录归属建索引，递归时就不用反复查库
        by_folder = {}
        for r in requests:
            by_folder.setdefault(r["FolderId"], []).append(r)
        children = {}
        for f in folders.values():
            children.setdefault(f.get("ParentId") or repo.ROOT,
                                []).append(f["PkId"])

        out = []

        def walk(fid):
            out.extend(r["PkId"] for r in by_folder.get(fid, []))
            for child in children.get(fid, []):
                walk(child)

        walk(nid)
        return out

    def _show_menu(self, pos):
        menu = self._build_menu(pos)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _build_menu(self, pos):
        """按右击位置构造菜单。拆出来是为了能单独测试菜单项。"""
        item = self.tree.itemAt(pos)
        info = item.data(0, Qt.UserRole) if item else None
        # 空白处（没点到任何节点）：一律按根处理。
        # 这里必须显式判空 —— 不能退回 currentItem()，否则右击空白处时
        # 会沿用上一次选中的目录，新建就落进那个目录里去了。
        on_blank = info is None
        if on_blank:
            info = {"type": "root", "id": 0}

        menu = QMenu(self)
        # 多选（Ctrl/Shift 选了一批）且右击的是选中项之一：删就走批量入口。
        # ⚠️ 搜索模式下不开放批量删除：分组头节点也挂着 NODE_FOLDER
        # 类型和真实目录 id，多选删除会误把真目录整棵删掉。
        selected = [it for it in self.tree.selectedItems() if it is not None]
        multi_delete = (item is not None and item in selected
                        and len(selected) > 1 and not self._search_active())
        if multi_delete:
            # 多选态只给「删除选中项」一个入口：打开/新建/副本这类操作
            # 都只对「当前项」生效，混在批量菜单里容易让用户误以为
            # 是对整批内容生效，干脆全去掉，不留歧义。
            menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
            menu.addAction(get_icon("link_delete", 14),
                           "删除选中项（%d 项）" % len(selected),
                           self._delete_selected)
            # 选中的全是请求时再给一个「移动到目录」：移动目录会牵连
            # 整棵子树，混着选时批量挪容易出歧义，所以只对纯请求开放。
            if all((it.data(0, Qt.UserRole) or {}).get("type") == NODE_REQUEST
                   for it in selected):
                menu.addAction(get_icon("move", 14),
                               "移动到目录（%d 项）" % len(selected),
                               self._move_selected)
            return menu
        # ⚠️ 建菜单时就按当前主题刷好：QMenu 是临时创建的顶层窗口，
        # 主题切换那一次 apply 扫不到它，等下次被换色用户早看见白底了
        menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
        if info.get("type") == NODE_REQUEST:
            # 请求的操作走 link_* 那组图标，与目录的 folder_* 区分开
            menu.addAction(get_icon("link_go", 14), "打开",
                           lambda: self.open_request.emit(info["id"]))
            menu.addSeparator()
            act_open_new = QAction(get_icon("link_add", 14),
                                   "新建请求到同目录", self)
            act_open_new.triggered.connect(
                # ⚠️ info["id"] 是请求的 PkId，不是目录 id（两张表 id 会重复）；
                # 必须先取回请求所在的 FolderId，否则新请求会被写进不存在的目录
                lambda: self._new_request(self._request_folder_id(info["id"])))
            menu.addAction(act_open_new)
            menu.addSeparator()
            menu.addAction(get_icon("link_copy", 14), "创建副本",
                           lambda: self._duplicate_request(info["id"]))
            # 请求节点不提供「重命名」：改名走请求页的「名称」输入框 + 保存，
            # 在那里改还能顺便改其它字段，不会出现两处入口行为不一致
            menu.addAction(get_icon("link_delete", 14), "删除",
                           lambda: self._delete_request(info["id"], item))
        else:
            # 点在目录节点、根节点或空白处：fid 都是「新建」的目标目录，
            # 根节点 id 为 0 表示新建到根下。
            fid = repo.ROOT if on_blank else info.get("id", repo.ROOT)
            act_new_req = QAction(get_icon("link_add", 14), "新建请求", self)
            act_new_req.triggered.connect(lambda: self._new_request(fid))
            menu.addAction(act_new_req)

            # 根节点/空白处也要能新建目录 —— 原来写成 `or fid` 时根节点
            # 因为 id=0 被判为假，整个菜单项直接消失。
            act_new_dir = QAction(get_icon("folder_add", 14),
                                  "新建目录", self)
            act_new_dir.triggered.connect(lambda: self._new_folder(fid))
            menu.addAction(act_new_dir)

            # 目录节点：重命名 / 删除（不再有「全部接口」这类内置节点，
            # 菜单对用户自己建的所有目录一视同仁）
            if info.get("type") == NODE_FOLDER:
                menu.addSeparator()
                menu.addAction(get_icon("folder_edit", 14), "重命名",
                               lambda: self._rename_folder(fid, item))
                menu.addAction(get_icon("folder_delete", 14), "删除目录",
                               lambda: self._delete_folder(fid, item))
            menu.addSeparator()
            menu.addAction(get_icon("refresh", 14), "刷新", self.on_refresh)
        return menu

    def on_refresh(self):
        """刷新：整棵树按库里的最新数据重建。

        重建后不选中任何节点、所有目录收缩，搜索框也一并清空。
        标签页那边由主窗口的 on_refresh 负责一起刷新。
        """
        self.refresh(clear_selection=True, collapse_all=True)
        self.status_message.emit("已刷新")

    def _target_folder_id(self):
        """工具栏「新建」的目标目录：跟随当前选中项。

        - 选中目录  -> 建到该目录下
        - 选中请求  -> 建到它所在的目录下
        - 未选中/根 -> 建到根目录
        """
        item = self.tree.currentItem()
        if item is None:
            return repo.ROOT
        info = item.data(0, Qt.UserRole) or {}
        ntype, nid = info.get("type"), info.get("id", repo.ROOT)

        if ntype == NODE_FOLDER:
            return nid
        if ntype == NODE_REQUEST:
            return self._request_folder_id(nid)
        return repo.ROOT

    @staticmethod
    def _request_folder_id(request_id):
        """请求 PkId -> 它所在的目录 id（查不到落回根目录）。"""
        row = repo.get_request(request_id)
        return (row or {}).get("FolderId", repo.ROOT) or repo.ROOT

    # ------------------------------------------------------------ 增删改

    def _new_folder(self, parent_id):
        from utils.confirm import ask_text
        name, ok = ask_text(self, "新建目录", "目录名称：",
                            text="新建目录", ok_text="创建")
        if not ok or not name.strip():
            return
        fid = repo.add_folder(name.strip(), parent_id)
        self.refresh(clear_selection=False, collapse_all=False)
        self._select(fid, NODE_FOLDER)
        self.status_message.emit("已新建目录：%s" % name.strip())

    def _new_request(self, folder_id):
        rid = repo.add_request(folder_id)
        self.refresh(clear_selection=False, collapse_all=False)
        self._select(rid, NODE_REQUEST)
        self.open_request.emit(rid)
        self.status_message.emit("已新建请求")

    def _rename_folder(self, pk, item):
        from utils.confirm import ask_text
        row = next((f for f in repo.list_all_folders() if f["PkId"] == pk), None)
        if not row:
            return
        name, ok = ask_text(self, "重命名目录", "目录名称：",
                            text=row["FolderName"], ok_text="重命名")
        if not ok or not name.strip():
            return
        repo.rename_folder(pk, name.strip())
        if item:
            item.setText(0, name.strip())
        self.tree_changed.emit()

    def _collect_request_ids(self, folder_id):
        """递归收集某目录下（含子目录）的所有请求 id。

        删目录是级联的，这些请求对应的标签页也要一起关掉，
        所以删除前先把 id 摸出来。
        """
        found = []
        sub, reqs = repo.folder_children(folder_id)
        found.extend(r["PkId"] for r in reqs)
        for s in sub:
            found.extend(self._collect_request_ids(s["PkId"]))
        return found

    @staticmethod
    def _is_same_or_descendant(item, node):
        """item 是不是 node 本身或 node 的后代（拿不到 item 时返回 False）。"""
        while item is not None:
            if item is node:
                return True
            item = item.parent()
        return False

    def _remove_tree_item(self, item):
        """把一个节点（连同整棵子树）从树上就地摘掉，**不**整树刷新。

        删除只该让被删的那一行消失：其它目录的展开/收起状态、滚动
        位置、当前选中项都不该被牵动 —— 整树 refresh 会把所有目录
        折叠回初始状态再重建，目录一多就像「整个列表跳了一下」。

        返回 True 表示已就地移除；拿不到节点（例如从别的入口删的）
        返回 False，调用方退化成整树刷新兜底。
        """
        if item is None:
            return False
        parent = item.parent() or self.tree.invisibleRootItem()
        parent.removeChild(item)
        return True

    def _delete_folder(self, pk, item):
        from utils.confirm import ask
        folder = next((f for f in repo.list_all_folders() if f["PkId"] == pk), None)
        if not folder:
            return
        sub, reqs = repo.folder_children(pk)
        extra = ""
        if sub or reqs:
            extra = "\n包含 %d 个子目录、%d 个请求，会一并删除。" % (len(sub), len(reqs))
        ok, _ = ask(
            self, "删除目录",
            "确定删除目录「%s」吗？%s" % (folder["FolderName"], extra),
            ok_text="删除", cancel_text="取消")
        if not ok:
            return
        # 先记住会被级联删掉的请求，删完库就查不到了
        affected = self._collect_request_ids(pk)
        # 兼容分支：早期版本有条自动创建的「全部接口」根目录记录。
        # 现在启动时 repo.ensure_schema() 就会把它清掉，新库里
        # get_root_folder_id() 恒为 None，因此这里几乎不会命中；
        # 保留是为了老库万一没走完迁移时也能正常删除。
        is_root_folder = (pk == repo.get_root_folder_id())
        # 父目录必须在删库**之前**取：删完这条记录就查不到了，
        # _parent_of_folder 会一路回落到 ROOT，选中态白白丢掉
        parent_id = None if is_root_folder else self._parent_of_folder(pk)
        # 被删的是不是当前选中项（含「当前项在待删目录里面」的情况）
        had_focus = self._is_same_or_descendant(self.tree.currentItem(), item)
        repo.delete_folder(pk)
        # 命中上面那条根目录记录时它没有父节点，parent_id 会回落到
        # ROOT（=0），那个值不能拿去当树节点选，所以只在非根目录时才落选中。
        if is_root_folder:
            # 记一笔，避免下次启动又自动重建出同名目录。
            repo.mark_root_deleted()
        if self._remove_tree_item(item):
            # 就地移除整棵子树：别的目录的展开状态/滚动位置不受影响。
            # 只有删的正是当前项时才把选中落到父目录，其余情况保持原选中。
            if had_focus:
                self._select(parent_id or repo.ROOT, NODE_FOLDER)
        else:
            # 没有节点可摘（理论上不会走到）：退化成整树刷新兜底
            self.refresh(clear_selection=False, collapse_all=False)
            if parent_id and parent_id != repo.ROOT:
                self._select(parent_id, NODE_FOLDER)
        if affected:
            self.requests_deleted.emit(affected)
        self.tree_changed.emit()
        self.status_message.emit("已删除目录：%s" % folder["FolderName"])
        self._refresh_search_after_delete()

    def _refresh_search_after_delete(self):
        """搜索结果里的分组是快照，删目录后别的分组还挂着已删请求，
        必须按当前关键字重建一次，避免点开报「请求不存在」。"""
        keyword = self.search_edit.text().strip()
        if keyword and not self._loading_search:
            self._on_search(keyword)

    @staticmethod
    def _parent_of_folder(pk):
        for f in repo.list_all_folders():
            if f["PkId"] == pk:
                return f.get("ParentId") or repo.ROOT
        return repo.ROOT

    def _duplicate_request(self, pk):
        """复制一条请求：同目录、内容一致、名称加「(复制)」，直接落库。

        复制完刷新并选中副本 —— 用户接着就能直接改它，
        不用再自己去树上找。

        返回副本的 PkId；原请求不存在/复制失败时返回 None
        （标签页右键「复制请求」要用返回值接着打开副本标签页）。
        """
        row = repo.get_request(pk)
        if not row:
            return None
        new_id = repo.duplicate_request(pk)
        if new_id is None:
            self.status_message.emit("复制失败：原请求已不存在")
            return None
        self.refresh(clear_selection=False, collapse_all=False)
        self._select(new_id, NODE_REQUEST)
        self.tree_changed.emit()
        self.status_message.emit("已创建副本：%s" % repo.get_request(new_id)["Name"])
        return new_id

    def _delete_request(self, pk, item):
        from utils.confirm import ask
        row = repo.get_request(pk)
        if not row:
            return
        ok, _ = ask(
            self, "删除请求",
            "确定删除请求「%s」吗？" % row["Name"],
            ok_text="删除", cancel_text="取消")
        if not ok:
            return
        row = repo.get_request(pk)
        if not row:
            return
        parent_id = row.get("FolderId") or repo.ROOT
        had_focus = self._is_same_or_descendant(self.tree.currentItem(), item)
        repo.delete_request(pk)
        if self._remove_tree_item(item):
            # 就地删掉这一行：其它目录的展开状态、滚动位置原样保留。
            # 删的正是当前项时选中落到它原来的目录（顶级则清空）；
            # 删的是别的行则完全不动当前选中。
            if had_focus:
                self._select(parent_id, NODE_FOLDER)
        else:
            # 拿不到节点（理论上不会走到）：退化成整树刷新兜底
            self.refresh(clear_selection=False, collapse_all=False)
            if parent_id != repo.ROOT:
                self._select(parent_id, NODE_FOLDER)
        self.requests_deleted.emit([pk])
        self.tree_changed.emit()
        self.status_message.emit("已删除请求：%s" % row["Name"])
        self._refresh_search_after_delete()

    def _search_active(self):
        """搜索过滤是否生效（树里是搜索快照，不是完整目录树）。"""
        return bool(self.search_edit.text().strip())

    def _delete_selected(self):
        """批量删除当前多选的节点（Ctrl 点选 / Shift 连选后右键删除）。

        - 选中目录里的请求不再单独删：delete_folder 会级联；
        - 目录套目录时只删最外层：父目录级联把里面的子目录带掉；
        - 一个确认框报清数量，确认后统一落库 + 就地摘行。
        """
        from utils.confirm import ask
        if self._search_active():
            # 搜索快照树：分组节点带真实目录 id，多选删会误删真目录，
            # 退回单个删除（沿用各自的单条确认文案）
            item = self.tree.currentItem()
            if item is None:
                return
            info = item.data(0, Qt.UserRole) or {}
            if info.get("type") == NODE_REQUEST:
                self._delete_request(info["id"], item)
            elif info.get("type") == NODE_FOLDER:
                self._delete_folder(info["id"], item)
            return

        items = list(self.tree.selectedItems())
        if len(items) <= 1:
            item = items[0] if items else self.tree.currentItem()
            if item is None:
                return
            info = item.data(0, Qt.UserRole) or {}
            if info.get("type") == NODE_REQUEST:
                self._delete_request(info["id"], item)
            elif info.get("type") == NODE_FOLDER:
                self._delete_folder(info["id"], item)
            return

        folders, requests = [], []
        for it in items:
            info = it.data(0, Qt.UserRole) or {}
            if info.get("type") == NODE_FOLDER:
                folders.append((info["id"], it))
            elif info.get("type") == NODE_REQUEST:
                requests.append((info["id"], it))
        if not folders and not requests:
            return

        # 目录套目录：父目录级联带走子目录，只删最外层的
        top_folders = [f for f in folders
                       if not any(f[1] is not g[1]
                                  and self._is_same_or_descendant(f[1], g[1])
                                  for g in folders)]
        # 已经在选中目录里的请求随目录级联，不再单独删一遍
        loose = [r for r in requests
                 if not any(self._is_same_or_descendant(r[1], f[1])
                            for f in folders)]
        if not top_folders and not loose:
            return

        cascade = sum(len(self._collect_request_ids(pk))
                      for pk, _item in top_folders)
        n_req = len(loose) + cascade

        parts = []
        if top_folders:
            parts.append("%d 个目录" % len(top_folders))
        if loose:
            parts.append("%d 个请求" % len(loose))
        text = "确定删除选中的 %s 吗？\n目录里的子目录和请求会一并删除（共 %d 个请求）。此操作不可恢复。" % (
            "、".join(parts), n_req)
        ok, _ = ask(self, "批量删除", text,
                    ok_text="全部删除", cancel_text="取消")
        if not ok:
            return

        # 级联受影响的请求要在删库前摸出来：删完就查不到了
        affected = []
        for pk, _item in top_folders:
            affected.extend(self._collect_request_ids(pk))
        affected.extend(pk for pk, _item in loose)

        # 删库**之前**取好父目录（删完记录就查不到了），供选中回落
        current = self.tree.currentItem()
        had_focus = any(self._is_same_or_descendant(current, it)
                        for _pk, it in top_folders + loose)
        if top_folders:
            pk0 = top_folders[0][0]
            first_parent = (None if pk0 == repo.get_root_folder_id()
                            else self._parent_of_folder(pk0))
        elif loose:
            row = repo.get_request(loose[0][0])
            first_parent = (row or {}).get("FolderId") or repo.ROOT

        for pk, _item in top_folders:
            repo.delete_folder(pk)
            if pk == repo.get_root_folder_id():
                # 兼容老库的「全部接口」根目录记录（见 _delete_folder）
                repo.mark_root_deleted()
        for pk, _item in loose:
            repo.delete_request(pk)

        # 全部落库成功后再统一摘行；摘父目录会连带摘掉整棵子树
        for _pk, item in top_folders + loose:
            self._remove_tree_item(item)

        if had_focus:
            self._select(first_parent or repo.ROOT, NODE_FOLDER)
        self.requests_deleted.emit(sorted(set(affected)))
        self.tree_changed.emit()
        msg = "已删除 %s" % "、".join(parts)
        if cascade:
            msg += "（目录内请求一并删除）"
        self.status_message.emit(msg)
        self._refresh_search_after_delete()

    def _move_selected(self):
        """把多选的请求整体挪到另一个目录。

        菜单入口只在「选中的全是请求」时出现（见 _build_menu）。
        弹目录选择窗挑目标目录，落库后整树刷新（移动会跨目录，
        就地摘行的话请求会从旧目录消失却不在新目录出现，不如直接刷）。
        """
        from utils.confirm import notify
        from views.folder_choice import choose_folder

        pks = []
        for it in self.tree.selectedItems():
            info = it.data(0, Qt.UserRole) or {}
            if info.get("type") == NODE_REQUEST:
                pks.append(info["id"])
        if not pks:
            return

        target = choose_folder(
            self, title="移动到目录",
            hint="把选中的 %d 个请求移动到哪个目录？" % len(pks))
        if target is None:          # 取消
            return

        # 已在目标目录里的跳过：move_node 会把它排到目录末尾，
        # 用户没要求重排，跳过才符合「移动」的直觉
        moving = []
        for pk in pks:
            row = repo.get_request(pk)
            if row and row["FolderId"] != target:
                moving.append(pk)
        if not moving:
            notify(self, "无法移动", "所选请求已经在目标目录里了。")
            return

        for pk in moving:
            repo.move_node(NODE_REQUEST, pk, target)

        self.refresh()              # 跨目录移动：整树重建最稳妥
        self.tree_changed.emit()
        folder = repo.get_folder(target)
        where = folder["FolderName"] if folder else "目标目录"
        self.status_message.emit("已移动 %d 个请求到「%s」" % (len(moving), where))

    def _select(self, node_id, node_type=None):
        """把选中态落到 node_id 对应的节点上。

        两个要点：
        1. **必须传 node_type**。目录和请求的 id 会重复（各表独立自增），
           只按 id 找会命中 id 相同的另一个节点 —— 这就是「偶发地突然选中
           别的目录/请求」的根因。
        2. **只展开目标的祖先链**，找不到就什么都不做。旧实现找不到时会
           `_expand_all` 把整棵树摊开再搜，屏幕上大片内容突然跳出来，看着
           也像选中跑掉了。
        """
        # 顶级（id=0）没有对应的树节点了：顶级目录都是真实记录，
        # 「选中顶级」就是清空选中态；工具栏「新建」此时落到顶级，
        # 语义不变。
        if not node_id:
            self.tree.setCurrentItem(None)
            self.tree.clearSelection()
            return
        found = self._find(node_id, node_type)
        if found is None:
            # 目标不在树里（可能刚被删）：保持现状，不猜、不展开
            return
        self._reveal_ancestors(found)
        self.tree.setCurrentItem(found)
        self.tree.scrollToItem(found)

    def _reveal_ancestors(self, item):
        """只展开 item 的祖先，不动兄弟目录。"""
        parent = item.parent()
        while parent is not None:
            if not parent.isExpanded():
                parent.setExpanded(True)
            parent = parent.parent()

    def _expand_all(self, item):
        item.setExpanded(True)
        for i in range(item.childCount()):
            self._expand_all(item.child(i))

    def _collapse_all(self, item):
        """递归折叠：只折顶级的话，子目录的展开标记还在，再展开就全弹回来。"""
        item.setExpanded(False)
        for i in range(item.childCount()):
            self._collapse_all(item.child(i))

    def _find(self, node_id, node_type=None):
        """按 id 在树里找节点（不展开任何目录）。

        **必须传 node_type**：目录和请求分属 http_folder / http_request
        两张表，自增主键各自独立，id 会重复（实测库里 15/18 个请求的 id
        和某个目录撞上了）。只按 id 找会命中「先遍历到的那个」——
        于是选中请求 A 时，选中态却跳到了 id 相同的目录 B 上。
        这正是用户反馈的「偶发地突然选中别的目录/请求」。

        实现上刻意用显式递归，不用 QTreeWidgetItemIterator：后者的 Python
        包装对象在 tree.clear() 时会持有已销毁的 item，实测会段错误。
        """
        return self._find_in(self.tree.invisibleRootItem(), node_id, node_type)

    def _find_in(self, parent, node_id, node_type):
        for i in range(parent.childCount()):
            item = parent.child(i)
            info = item.data(0, Qt.UserRole) or {}
            if (info.get("id") == node_id
                    and info.get("type") != "root"
                    and (node_type is None or info.get("type") == node_type)):
                return item
            found = self._find_in(item, node_id, node_type)
            if found is not None:
                return found
        return None

    # ------------------------------------------------------------ 拖拽落库

    # 兼容老调用点/测试：它们传的是 QAbstractItemView 的枚举
    _MODE_BY_ENUM = {
        QAbstractItemView.AboveItem: "above",
        QAbstractItemView.BelowItem: "below",
        QAbstractItemView.OnItem: "into",
        QAbstractItemView.OnViewport: "into",
    }

    def _parent_for_target(self, tinfo):
        """目标节点所在的目录 id（同级排序时作为新的父目录）。"""
        ttype, tid = tinfo.get("type"), tinfo.get("id")
        if ttype == NODE_FOLDER and tid:
            return self._parent_of_folder(tid)
        if ttype == NODE_REQUEST and tid:
            row = repo.get_request(tid)
            return (row or {}).get("FolderId", repo.ROOT)
        return repo.ROOT

    def _apply_drop(self, node_id, node_type, tinfo, indicator):
        """把一次拖拽落点写进数据库（由 SidebarTree 调用）。

        这里的每一步都是真实写库，不是只改界面：
        刷新树、重启程序后位置都应保持。

        `indicator` 可以是 "above" / "into" / "below"，也接受
        QAbstractItemView.AboveItem 这类枚举（老调用点与测试在用）：

        - 空白处            → 移到顶级末尾
        - 目标的 上/下 1/4   → 同级排序，插到它前面 / 后面（目录和请求都支持）
        - 目录中间          → 放进这个目录
        - 请求中间          → 不允许（请求里装不下别的东西）
        """
        mode = indicator if isinstance(indicator, str) else \
            self._MODE_BY_ENUM.get(indicator, "into")
        tid = tinfo.get("id")
        ttype = tinfo.get("type")

        if ttype == "root" or not tid:
            repo.move_node(node_type, node_id, repo.ROOT, None)
            return

        parent = self._parent_for_target(tinfo)
        if mode == "above":
            repo.move_node(node_type, node_id, parent, before_pk=tid)
            return
        if mode == "below":
            repo.move_node(node_type, node_id, parent, after_pk=tid)
            return

        if ttype == NODE_FOLDER:
            repo.move_node(node_type, node_id, tid, None)
            return
        raise ValueError("请拖到请求的上方或下方排序，或拖到目录上")

    def after_drop(self, node_id, node_type=None):
        """拖拽写库后同步界面：保持展开、选中被移动的节点。"""
        self.refresh(clear_selection=False, collapse_all=False)
        self._select(node_id, node_type)
        self.status_message.emit("已移动")
