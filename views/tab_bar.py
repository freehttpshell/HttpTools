#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""请求页标签栏：悬停时显示关闭按钮 + 右键批量关闭。

QTabWidget 自带的标签栏不能直接加右键菜单 —— 它没有暴露
「在第几个标签上右键」这个信息，`tabBar()` 拿到的 QTabBar 只能靠
`mapFromGlobal()` 反推落点。所以干脆自己画一个 QTabBar 子类，
在 `mousePressEvent` 里按 `tabAt()` 定位（Qt 原生就有的方法）。

关闭按钮也自己做：Qt 原生的（`setTabsClosable(True)`）是**常显**的，
标题旁边一直挂着个 ✕ 显得乱。这里给每个标签挂一个 QToolButton，
平时藏着，鼠标停在这个标签上才显示。

⚠️ **隐藏按钮仍然占宽度**（QTabBar 按 sizeHint 算标签宽度，不看
visible）—— 这正是想要的：显示/隐藏时标签宽度不变，鼠标扫过标签栏
文字不会左右跳。别改成「隐藏时把宽度设 0」，那样每换个标签都抖一下。

菜单只有一条路径：`context_requested(int index)` -> 主窗口去问
「能不能关」「关哪些」。这里不碰任何业务逻辑，纯定位 + 发信号，
免得两个地方各写一套规则。
"""

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QTabBar, QToolButton

from utils import theme
from utils.icon_util import get_icon


# 关闭按钮的样式。浅色值，切主题时由 theme 统一换色。
#
# ⚠️ hover 的白字写成 **rgb(255,255,255)** 而不是 #FFFFFF：theme 的换色
# 正则是按 #RRGGBB 找的，#FFFFFF 在深色主题里会被换成深灰（那是背景色），
# 红底上就看不见了。rgb() 写法躲开替换，和发送按钮同一个套路。
CLOSE_BUTTON_QSS = """
QToolButton#tabCloseButton {
    border:none;
    background:transparent;
    color:#8A94A6;
    padding:0px;
    font-size:12px;
    border-radius:3px;
}
QToolButton#tabCloseButton:hover {
    background:#D64545;
    color:rgb(255,255,255);
}
QToolButton#tabCloseButton:pressed {
    background:#C03A3A;
    color:rgb(255,255,255);
}
"""

# 按钮方形边长。12px 的 ✕ 配 16px 刚好，再大就要挤标题
CLOSE_BUTTON_SIZE = 16

# 「+」（新建请求）按钮：挂在标签条右上角的固定角件。
# 颜色只用 theme._PALETTE 里已有的键（#EDF1F8 悬停底 / #E3E8EF 按下底），
# 切主题时会被自动换成深色那套 —— 不要引入新色值。
NEW_BUTTON_QSS = """
QToolButton#tabNewButton {
    border:none;
    background:transparent;
    padding:0px;
    border-radius:3px;
}
QToolButton#tabNewButton:hover {
    background:#EDF1F8;
}
QToolButton#tabNewButton:pressed {
    background:#E3E8EF;
}
"""
NEW_BUTTON_SIZE = 22
# 「+」和相邻标签之间的空隙（也是无标签时距最左边的距离）
NEW_BUTTON_MARGIN = 4
# 标签行的自然高度（实测值，由字体+标签 QSS padding+方法徽标图标决定）。
# 只在「一次标签都没开过、还没量到真实行高」时兜底用
FALLBACK_ROW_HEIGHT = 31


class RequestTabBar(QTabBar):
    """带右键菜单、悬停显示关闭按钮的标签栏。"""

    context_requested = Signal(int, object)   # (标签下标, 控件内坐标)
    close_requested = Signal(int)             # 点关闭按钮 -> 关哪个标签
    new_requested = Signal()                  # 点「+」-> 新建请求

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover_index = -1
        # 有可见标签时的自然行高（见 _min_bar_height）：空态下标签栏会
        # 塌成 0 高，拿它当参照才能让「+」在两种状态下同一条水平线上
        self._row_height_ref = 0
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context)
        self.setMouseTracking(True)
        # 增删/拖动之后下标全变了，按鼠标当前所在位置重算悬停标签
        self.tabMoved.connect(lambda *_: self._refresh_hover())
        # 「+」要跟着最后一个标签挪位置
        self.tabMoved.connect(lambda *_: self._place_new_button())
        self._build_new_button()

    def _build_new_button(self):
        """造「+」（新建请求，同工具栏的「新建请求」）。

        ⚠️ 位置**不是**钉死的：_place_new_button() 把它摆在最后一个
        可见标签的右边（挨着标题）；没有任何可见标签时贴最左边。
        之前试过 QTabWidget.setCornerWidget —— 那只会钉在标签条最
        右端，满足不了「挨着标题」，只能自己摆位置。
        """
        btn = QToolButton(self)
        btn.setObjectName("tabNewButton")
        btn.setIcon(get_icon("link_new", 14))
        btn.setToolTip("新建请求")
        btn.setFixedSize(NEW_BUTTON_SIZE, NEW_BUTTON_SIZE)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # 不抢焦点：点完 + 焦点应该留给新出来的请求页
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # 建的时候就按当前主题刷（和右键菜单/关闭按钮同一个套路：
        # 临时性控件等主题切换那轮扫不到就白底了）
        btn.setStyleSheet(theme.repaint_qss(NEW_BUTTON_QSS))
        btn.clicked.connect(self.new_requested.emit)
        self.new_btn = btn
        self._place_new_button()

    def mount_new_button(self, host):
        """把「+」挂到宿主（QTabWidget）上。MainWindow 在 setTabBar
        之后调一次。

        ⚠️ **不能挂在标签栏自己身上**：QTabBar 的宽度只到标签内容为
        止（实测 = 各标签宽度之和，右边的留白归 QTabWidget 管），
        「+」摆到最后一个标签右边就出了标签栏的边界 —— Qt 里子控件
        超出父控件矩形会被**裁掉**，几何数据全对、isVisible 也是
        True，但就是画不出来（实测踩过）。挂到 QTabWidget 上没这个
        问题。
        """
        self.new_btn.setParent(host)
        self._place_new_button()

    def _new_button_pos(self):
        """「+」应摆的位置（相对它的父控件坐标）。

        从后往前找第一个可见标签：正常情况就是最后一个；
        空态下只剩藏起来的占位页（setTabVisible(0, False)），
        一个可见标签都没有 -> 贴最左边。

        ⚠️ 垂直位置**只依赖 _row_height_ref**（有标签时的自然行高），
        不看当前高度：空态下标签栏会被 QTabWidget 排成 0 高
        （它自己手排标签栏，不理会 minimumSizeHint），按当前高度
        居中会让「+」顶到最上面，和有标签时不在一条水平线上。
        """
        x = NEW_BUTTON_MARGIN
        for i in range(self.count() - 1, -1, -1):
            if self.isTabVisible(i):
                x = self.tabRect(i).right() + 1 + NEW_BUTTON_MARGIN
                break
        h = self._row_height_ref or FALLBACK_ROW_HEIGHT
        y = max(0, (h - NEW_BUTTON_SIZE) // 2)
        pos = QPoint(x, y)
        if self.new_btn.parent() is not self:
            # 父控件是 QTabWidget（见 mount_new_button）：标签栏坐标
            # 换算成宿主坐标。标签栏总是贴在宿主 (0,0)，实际就是原值，
            # 但不能靠猜 —— 用 geometry 换算，布局变了也不怕
            pos += self.geometry().topLeft()
        return pos

    def _place_new_button(self):
        """把「+」摆到最后一个可见标签的右边（挨着标题）。

        ⚠️ 标签增删/拖动/标签栏尺寸变化都会挪位置，这几处
        （tabInserted/tabRemoved/tabMoved/resizeEvent）都要重摆
        （QTabBar/QTabWidget 都不会替我们管这个子控件）。
        """
        # 顺手记下「有标签时的自然行高」，空态垂直居中全靠它。
        # ⚠️ 必须排除「还没有父控件」的阶段：RequestTabBar() 构造完、
        # setTabBar 之前是个临时顶层窗口，默认尺寸 640×480，把 480 记
        # 进参照里「+」就会飞到屏幕中间（实测踩过）
        if not self.isWindow() and self.height() > self._row_height_ref:
            self._row_height_ref = self.height()
        self.new_btn.move(self._new_button_pos())
        self.new_btn.show()
        self.new_btn.raise_()

    # ---- QTabBar 虚函数：标签增删 ----
    #
    # ⚠️ tabInserted / tabRemoved 是**虚函数不是信号**（PySide 里点出来
    # 是 method_descriptor，.connect 会报错），只能重写，不能连接。

    def tabInserted(self, index):
        super().tabInserted(index)
        # 新标签进来就给它配一个关闭按钮
        self._ensure_close_button(index)
        # 「+」挪到新标签右边
        self._place_new_button()

    def tabRemoved(self, index):
        super().tabRemoved(index)
        # ⚠️ 这里**不能**按鼠标位置重算悬停（_refresh_hover）：关掉一个标签
        # 后，后面的标签会左移顶上来，鼠标即使一动没动也会「落」在新标签上，
        # 于是那个标签的 ✕ 凭空亮起来，得晃一下鼠标才消。
        # 一律先全收起，等鼠标下次真的移动再由 mouseMoveEvent 重新判定。
        self._clear_hover()
        # 「+」跟着往左收
        self._place_new_button()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 高度变了「+」要重新垂直居中
        self._place_new_button()

    def _on_context(self, pos):
        """`pos` 是控件内坐标（Qt 传的），先换算成标签下标。

        坐标一起发出去：菜单要在鼠标所在处弹出，光有下标只能贴在
        标签栏左上角，很别扭。
        """
        index = self.tabAt(pos)
        if index < 0:
            return              # 右键点在空白处（标签栏外沿），不弹菜单
        self.context_requested.emit(index, pos)

    def mousePressEvent(self, event):
        # 右键点某个标签时先把它选中，和浏览器一致（不然后面
        # 「关闭左边」这类操作会让人困惑：我点的明明是这一页）
        if event.button() == Qt.RightButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0 and index != self.currentIndex():
                self.setCurrentIndex(index)
        super().mousePressEvent(event)

    # ------------------------------------------------------------ 关闭按钮

    def _ensure_close_button(self, index):
        """给第 index 个标签挂一个关闭按钮（默认藏着）。

        ⚠️ **空标题的标签不给按钮**：首屏的空状态页就是空标题，它本来
        也关不掉（main_window.on_tab_close 里直接 return），挂个 ✕ 只会
        让用户点了个没反应的东西。
        """
        if not (0 <= index < self.count()):
            return
        if not self.tabText(index):
            return
        if self.tabButton(index, QTabBar.ButtonPosition.RightSide) is not None:
            return
        btn = QToolButton(self)
        btn.setObjectName("tabCloseButton")
        btn.setText("✕")
        btn.setToolTip("关闭这个标签页")
        btn.setFixedSize(CLOSE_BUTTON_SIZE, CLOSE_BUTTON_SIZE)
        btn.setCursor(Qt.CursorShape.ArrowCursor)
        # 不要把焦点抢走：点完 ✕ 焦点应该还在页面上
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # 按当前主题刷一遍再挂：深色主题下新建的标签，按钮一出来就是
        # 深色配色（和右键菜单 build_menu 同一个处理）
        btn.setStyleSheet(theme.repaint_qss(CLOSE_BUTTON_QSS))
        # ⚠️ 先 setTabButton 再 hide：setTabButton 内部会把按钮显示出来
        self.setTabButton(index, QTabBar.ButtonPosition.RightSide, btn)
        btn.hide()
        btn.clicked.connect(
            lambda _checked=False, b=btn: self._close_by_button(b))

    def _close_by_button(self, button):
        """按按钮反查它现在属于第几个标签（拖动排序后下标会变）。

        ⚠️ **延后到下一轮事件循环再真正关闭**：槽里会 removeTab，而
        QTabBar::removeTab 是直接 delete 这个按钮的 —— 在按钮自己的
        clicked 处理过程中把它删掉会崩（悬空 sender）。

        延时回调里要发 `close_requested` 信号，**不能再调回本方法**：
        否则定时器每轮都重新调度自己，信号永远发不出去，✕ 点了没反应
        （2026-11-19 踩过）。也不缓存点击那一刻的下标 —— 同一轮连点两个
        ✕ 时第一个标签移除会让第二个的下标前移，缓存值会关错页；延时后
        重新按按钮对象反查才是准的（按钮对象在 removeTab 前一直有效）。
        """
        QTimer.singleShot(0, lambda b=button: self._emit_close_for_button(b))

    def _emit_close_for_button(self, button):
        """延时后按按钮对象反查当前下标，发出关闭信号。"""
        pos = QTabBar.ButtonPosition.RightSide
        for i in range(self.count()):
            if self.tabButton(i, pos) is button:
                self.close_requested.emit(i)
                return

    def _refresh_hover(self):
        """按鼠标当前位置重算悬停标签（拖动排序之后调）。"""
        self._set_hover(self.tabAt(self.mapFromGlobal(QCursor.pos())))

    def _clear_hover(self):
        """无条件收起所有关闭按钮。

        和 `_set_hover(-1)` 的区别：`_set_hover` 有「下标没变就跳过」的
        短路，这里要的是**无论之前记的是什么，都把它当成 -1 并刷新一遍**。
        标签被删掉时下标会整体错位，原来记的那个下标可能已经指向另一个
        标签了，光比下标会漏刷。
        """
        self._hover_index = -1
        self._sync_close_buttons()

    def _set_hover(self, index):
        if index == self._hover_index:
            return
        self._hover_index = index
        self._sync_close_buttons()

    def _sync_close_buttons(self):
        """只让鼠标所在那个标签的 ✕ 露出来，其余全藏。"""
        pos = QTabBar.ButtonPosition.RightSide
        for i in range(self.count()):
            btn = self.tabButton(i, pos)
            if btn is not None:
                btn.setVisible(i == self._hover_index and bool(self.tabText(i)))

    def mouseMoveEvent(self, event):
        self._set_hover(self.tabAt(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        # 鼠标离开整条标签栏（含从标签移到页面区）：所有 ✕ 收起
        self._set_hover(-1)
        super().leaveEvent(event)


# 菜单文案。做成常量是为了测试能直接比对，也省得在逻辑里散着中文。
ACT_COPY_TAB = "复制请求"        # 标签右键顶部：等同侧栏「创建副本」
ACT_CLOSE = "关闭当前"
ACT_CLOSE_OTHERS = "关闭其它"
ACT_CLOSE_LEFT = "关闭左边"
ACT_CLOSE_RIGHT = "关闭右边"
ACT_CLOSE_ALL = "关闭全部"

TAB_ACTIONS = [ACT_CLOSE, ACT_CLOSE_OTHERS, ACT_CLOSE_LEFT,
               ACT_CLOSE_RIGHT, ACT_CLOSE_ALL]


def build_menu(actions, on_trigger):
    """按 [(文案, 是否可用)] 造一个菜单。

    禁用的项照样 addAction，只是不挂回调 —— `setEnabled(False)` 的项
    在 Qt 里 hover 才有反应，看起来像卡住了。

    ⚠️ **样式在建菜单时就按当前主题刷好**：QMenu 是临时创建的顶层窗口，
    主题切换那一次 `apply` 扫不到它，等它下次被换色时用户早就看见白底了。
    """
    from PySide6.QtWidgets import QMenu
    menu = QMenu()
    for text, enabled in actions:
        act = menu.addAction(text)
        act.setEnabled(enabled)
        if enabled:
            act.triggered.connect(
                lambda _checked=False, t=text: on_trigger(t))
    menu.setStyleSheet(theme.repaint_qss(MENU_QSS))
    return menu


# 菜单样式与左侧树的右键菜单一致（浅色值，切主题时由 theme 换色）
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
QMenu::item:hover:!selected {
    background:#EDF1F8;
    color:#1F2430;
}
QMenu::item:selected {
    background:#5B8DEF;
    color:#FFFFFF;
}
QMenu::item:disabled { color:#B4BCC8; }
QMenu::separator { height:1px; background:#EDEFF4; margin:4px 8px; }
"""


def targets_for(action, index, total):
    """按菜单项算出「要关掉哪些标签下标」。

    单独抽成纯函数是为了能脱离 Qt 单测 —— 这几组下标的边界
    （空集 / 全选 / 只剩一个）最容易写错。

    参数 index 是被右键的那个标签，total 是标签总数。
    返回要关闭的下标集合（升序列表）。
    """
    if action == ACT_CLOSE:
        return [index]
    if action == ACT_CLOSE_OTHERS:
        return [i for i in range(total) if i != index]
    if action == ACT_CLOSE_LEFT:
        return list(range(index))
    if action == ACT_CLOSE_RIGHT:
        return list(range(index + 1, total))
    if action == ACT_CLOSE_ALL:
        return list(range(total))
    return []


def availability(index, total):
    """每项在该位置该不该可用。

    「只剩一个标签」时，关闭当前/其它/全部都没意义（全都等于清空）；
    「在最左边」时没有左边可关。禁掉比让用户点了没反应好。
    """
    return [
        (ACT_CLOSE, total > 0),
        (ACT_CLOSE_OTHERS, total > 1),
        (ACT_CLOSE_LEFT, index > 0),
        (ACT_CLOSE_RIGHT, index < total - 1),
        (ACT_CLOSE_ALL, total > 1),
    ]