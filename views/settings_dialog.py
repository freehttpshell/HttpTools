#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设置对话框。

三个分组：
- 「关闭窗口时」：直接退出 / 最小化到托盘，二选一。整块卡片可点，
  选中的卡片高亮（圆圈单选钮去掉——卡片本身就是选中态，圆圈多余）。
- 「关闭前确认」：直接退出前是否弹确认框，开关式卡片，点了立即生效。
- 「主题设置」：跟随系统 / 深色模式 / 夜间模式，三选一。
  **主题放在最后** —— 它一改整个对话框外观就变了，卡片本身高亮
  也得跟着换色（见 `_CardBase._apply_style`）。

所有选项都是选中即写配置（不需要再点保存），主窗口收到信号后立刻应用。

后续要加新配置，往 `_build_*` 里追加分组即可，不用动主窗口。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from utils import theme
from utils.config_util import AppConfig
from utils.icon_util import get_icon

# 配置键取值
CLOSE_EXIT = "exit"
CLOSE_TRAY = "tray"

_STYLE_ON = (
    "QWidget#{name}{{background:#F2F7FF;"
    "border:1px solid #5B8DEF;border-radius:6px;}}")
_STYLE_OFF = (
    "QWidget#{name}{{background:#FFFFFF;"
    "border:1px solid #E3E8EF;border-radius:6px;}}"
    "QWidget#{name}:hover{{background:#F8FAFE;"
    "border-color:#C9D6EA;}}")

# 深色模式下卡片自己也要改色 —— 卡片是自绘背景的（WA_StyledBackground），
# 不走 QPalette，白底会直接糊在深色背景上。
_STYLE_ON_DARK = (
    "QWidget#{name}{{background:#24334A;"
    "border:1px solid #6FA0F5;border-radius:6px;}}")
_STYLE_OFF_DARK = (
    "QWidget#{name}{{background:#1E2229;"
    "border:1px solid #3A414D;border-radius:6px;}}"
    "QWidget#{name}:hover{{background:#262B33;"
    "border-color:#4A5464;}}")

# 卡片里那两行文字（标题/说明）的颜色，同样要跟主题。
_TEXT_ON = "#1F2430"
_TEXT_OFF = "#1F2430"
_TEXT_DESC = "#7C8DA6"
_TEXT_ON_DARK = "#E6E9EF"
_TEXT_OFF_DARK = "#E6E9EF"
_TEXT_DESC_DARK = "#8E99AB"


class _CardBase(QWidget):
    """卡片公共骨架：标题 + 说明，整块可点，选中态高亮。

    普通 QWidget 默认不画样式表的背景/边框，必须显式打开
    WA_StyledBackground。样式用 objectName 限定，别写成 QWidget ——
    那会把 QLabel 这些子类一起染上边框，卡片里会出现一圈圈小框。
    """

    def __init__(self, title, desc, checked=False, parent=None):
        super().__init__(parent)
        self.setObjectName("optionCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self._checked = checked

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.title_label = QLabel(title)
        f = self.title_label.font()
        f.setBold(True)
        self.title_label.setFont(f)
        title_row.addWidget(self.title_label)
        title_row.addStretch(1)
        self._extra = self._build_title_extra()
        if self._extra is not None:
            title_row.addWidget(self._extra)
        lay.addLayout(title_row)

        self.desc_label = QLabel(desc)
        self.desc_label.setWordWrap(True)
        lay.addWidget(self.desc_label)

        self._apply_style()

    def _build_title_extra(self):
        """子类可在标题行右侧加点东西（比如开关状态），默认没有。"""
        return None

    def _apply_style(self):
        dark = theme.is_dark()
        tpl = (_STYLE_ON_DARK if self._checked else _STYLE_OFF_DARK) if dark \
            else (_STYLE_ON if self._checked else _STYLE_OFF)
        self.setStyleSheet(tpl.format(name="optionCard"))
        # 文字颜色单独设：卡片 QSS 里写 QLabel 会连带染色到别的控件，
        # 这里只管自己那两个 label。
        text = ((_TEXT_ON_DARK if self._checked else _TEXT_OFF_DARK) if dark
                else (_TEXT_ON if self._checked else _TEXT_OFF))
        self.title_label.setStyleSheet(
            "color:%s;background:transparent;" % text)
        self.desc_label.setStyleSheet(
            "color:%s;font-size:12px;background:transparent;"
            % (_TEXT_DESC_DARK if dark else _TEXT_DESC))

    # 子类决定点击行为（选中 / 切换），这里只负责高亮
    def is_checked(self):
        return self._checked

    def _set_checked(self, on):
        """只更新视觉状态，不发信号（信号由子类的交互逻辑发）。"""
        if on != self._checked:
            self._checked = on
            self._apply_style()


class _RadioCard(_CardBase):
    """「二选一」卡片：点击选中自己，互斥由 SettingsDialog 统一管。"""

    selected = Signal()

    def select(self, silent=False):
        """选中这张卡。silent=True 只刷外观不广播（程序内部回滚用）。"""
        was = self._checked
        self._set_checked(True)
        if not silent and not was:
            self.selected.emit()

    def mousePressEvent(self, event):
        if not self._checked:
            self.select()
        super().mousePressEvent(event)


class _CheckCard(_CardBase):
    """「开/关」卡片：点击切换，标题右侧显示当前状态。"""

    toggled = Signal(bool)

    def _build_title_extra(self):
        self.state_label = QLabel()
        self.state_label.setObjectName("cardState")
        self.state_label.setStyleSheet(
            "color:%s;font-size:12px;background:transparent;"
            "padding-right:2px;"
            % ("#8A94A6" if theme.is_dark() else "#8A97AB"))
        return self.state_label

    def refresh_text_colors(self):
        """切主题后重刷这张卡上的文字颜色。"""
        self._refresh_state_text()
        self.desc_label.setStyleSheet(
            "color:%s;font-size:12px;background:transparent;"
            % (_TEXT_DESC_DARK if theme.is_dark() else _TEXT_DESC))

    def _refresh_state_text(self):
        self.state_label.setText("已开启" if self._checked else "已关闭")

    def _set_checked(self, on):
        super()._set_checked(on)
        self._refresh_state_text()

    def set_checked(self, on, silent=False):
        was = self._checked
        self._set_checked(on)
        if not silent and was != on:
            self.toggled.emit(on)

    def toggle(self, silent=False):
        self.set_checked(not self._checked, silent=silent)

    def mousePressEvent(self, event):
        self.toggle()
        super().mousePressEvent(event)


class SettingsDialog(QDialog):
    """设置页。

    changed(close_action) 和 confirm_changed(confirm_exit) 都在配置
    真正变化后发出，主窗口据此应用。
    """

    changed = Signal(str)             # 关闭方式："exit" / "tray"
    confirm_changed = Signal(bool)    # 退出前确认开关
    theme_changed = Signal(str)       # 主题："system" / "dark" / "night"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setModal(True)
        # 默认 490×600：三个分组 + 六张卡片正好一屏放下，不用先滚动
        # 才能看全；宽度也容得下「跟随系统」那张卡的说明文字不折行。
        self.resize(490, 600)
        self.setMinimumWidth(460)

        self._current = AppConfig.get("close_action", CLOSE_EXIT)
        if self._current not in (CLOSE_EXIT, CLOSE_TRAY):
            self._current = CLOSE_EXIT
        self._confirm = bool(AppConfig.get("confirm_exit", True))
        self._theme = AppConfig.get("theme_mode", theme.THEME_SYSTEM)
        if self._theme not in dict(theme.THEME_ITEMS):
            self._theme = theme.THEME_SYSTEM

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setObjectName("setHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(18, 14, 18, 14)
        hl.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(get_icon("settings", 18).pixmap(18, 18))
        hl.addWidget(icon)
        self._header_title = QLabel("设置")
        tf = self._header_title.font()
        tf.setBold(True)
        tf.setPointSize(11)
        self._header_title.setFont(tf)
        hl.addWidget(self._header_title)
        hl.addStretch(1)
        root.addWidget(header)
        self._header = header

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(18, 16, 18, 8)
        bl.setSpacing(8)

        # 分组变多后内容可能超过窗口高度（小屏/低分辨率），
        # 套一层滚动区，窗口再小也能把三张主题卡片看到。
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(body)
        root.addWidget(self._scroll, 1)

        # ---- 关闭窗口时 --------------------------------------------
        self._sec_close = self._section_label("关闭窗口时")
        bl.addWidget(self._sec_close)

        self.exit_card = _RadioCard(
            "直接退出",
            "关闭主窗口即结束程序",
            checked=self._current == CLOSE_EXIT)
        bl.addWidget(self.exit_card)

        self.tray_card = _RadioCard(
            "最小化到托盘",
            "关闭主窗口时收到系统托盘，程序继续在后台运行",
            checked=self._current == CLOSE_TRAY)
        bl.addWidget(self.tray_card)

        # ---- 关闭前确认 --------------------------------------------
        bl.addSpacing(10)
        self._sec_confirm = self._section_label("关闭前确认")
        bl.addWidget(self._sec_confirm)

        self.confirm_card = _CheckCard(
            "退出前提示确认",
            "点击主窗口的关闭按钮时先询问，防止误关。",
            checked=self._confirm)
        self.confirm_card._refresh_state_text()
        bl.addWidget(self.confirm_card)

        # ---- 主题设置 ------------------------------------------------
        bl.addSpacing(10)
        self._sec_theme = self._section_label("主题设置")
        bl.addWidget(self._sec_theme)

        self.theme_cards = {}
        theme_desc = {
            theme.THEME_SYSTEM: "系统是浅色就用浅色，是深色就用深色；"
                                "改系统设置时下次打开会自动跟上。",
            theme.THEME_LIGHT: "始终用浅色界面，不受系统设置影响。",
            theme.THEME_NIGHT: "深色的底，晚上看更舒服，OLED 屏也更省电。",
        }
        for value, title in theme.THEME_ITEMS:
            card = _RadioCard(title, theme_desc[value],
                              checked=self._theme == value)
            bl.addWidget(card)
            card.selected.connect(lambda v=value: self._choose_theme(v))
            self.theme_cards[value] = card

        bl.addStretch(1)

        footer = QWidget()
        footer.setObjectName("setFooter")
        footer.setAttribute(Qt.WA_StyledBackground, True)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(18, 12, 18, 12)
        fl.addStretch(1)
        self.close_btn = QPushButton("完成")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setDefault(True)
        self.close_btn.clicked.connect(self.accept)
        fl.addWidget(self.close_btn)
        root.addWidget(footer)
        self._footer = footer

        self.exit_card.selected.connect(lambda: self._choose(CLOSE_EXIT))
        self.tray_card.selected.connect(lambda: self._choose(CLOSE_TRAY))
        self.confirm_card.toggled.connect(self._toggle_confirm)

        # 控件都建好了，这时才有东西可以上色
        self._style_header_footer()

    # ------------------------------------------------------------ 内部

    @staticmethod
    def _section_label(text):
        section = QLabel(text)
        f = section.font()
        f.setBold(True)
        section.setFont(f)
        section.setStyleSheet("color:#3A4557;background:transparent;")
        return section

    def _choose(self, value):
        """选中某个关闭方式：写库成功后通知主窗口。

        写失败就回滚到原选项，避免界面显示的和库里不一致。
        """
        if value == self._current:
            return
        if not AppConfig.set("close_action", value):
            self._rollback()
            return
        self._current = value
        self._sync_cards()
        self.changed.emit(value)

    def _sync_cards(self):
        """把两张方式卡片刷成 _current 的状态（不触发写库/信号）。"""
        self.exit_card._set_checked(self._current == CLOSE_EXIT)
        self.tray_card._set_checked(self._current == CLOSE_TRAY)

    def _rollback(self):
        self._sync_cards()

    def _toggle_confirm(self, on):
        if on == self._confirm:
            return
        if not AppConfig.set("confirm_exit", on):
            self.confirm_card.set_checked(self._confirm, silent=True)
            return
        self._confirm = on
        self.confirm_changed.emit(on)

    def _choose_theme(self, value):
        """切换主题：先写库，写成功才广播。

        顺序有讲究：
        1. 先发信号，主窗口那边会把 `theme._resolved` 更新掉；
        2. 再刷自己的卡片外观 —— 卡片是自绘背景，判断深浅靠
           `theme.is_dark()`，状态没更新就刷等于按旧主题上色。

        主窗口没连信号时（比如单独用这个对话框）就自己兜底应用一次，
        否则点了主题界面纹丝不动。
        """
        if value == self._theme:
            return
        if not AppConfig.set("theme_mode", value):
            self._sync_theme_cards()
            return
        self._theme = value
        self.theme_changed.emit(value)
        if not self._receiver_connected():
            # 没有主窗口接信号（单独用这个对话框时）：只刷自己，
            # 不走 theme.apply(不传 targets) 那条路 —— 那会遍历所有
            # 顶层窗口，多余的开销全花在看不见的窗口上。
            theme.apply(QApplication.instance(), value, [self])
        self._sync_theme_cards()
        self.refresh_theme()

    def _receiver_connected(self):
        """主题信号有没有人接。

        没有接收方时主窗口不会来刷，卡片和对话框底色就没人改 ——
        这种情况下自己顶上。
        """
        try:
            return bool(self.receivers(self.theme_changed))
        except (RuntimeError, TypeError):
            return False

    def _sync_theme_cards(self):
        for value, card in self.theme_cards.items():
            card._set_checked(self._theme == value)

    def refresh_theme(self):
        """主窗口换完色后回调：把对话框自己重刷一遍。"""
        self._style_header_footer()
        for card in list(self.theme_cards.values()) + [
                self.exit_card, self.tray_card, self.confirm_card]:
            card._apply_style()
        self.confirm_card.refresh_text_colors()
        color = "#C6CDD9" if theme.is_dark() else "#3A4557"
        for label in (self._sec_close, self._sec_confirm, self._sec_theme):
            label.setStyleSheet("color:%s;background:transparent;" % color)

    def _style_header_footer(self):
        """对话框自己的头/尾/底色。QPalette 管不到它们（自绘背景）。"""
        dark = theme.is_dark()
        panel = "#171A21" if theme.resolved_mode() == theme.THEME_NIGHT \
            else ("#22262E" if dark else "#F7F9FC")
        line = "#1F242C" if theme.resolved_mode() == theme.THEME_NIGHT \
            else ("#333944" if dark else "#E3E8EF")
        bg = "#0F1115" if theme.resolved_mode() == theme.THEME_NIGHT \
            else ("#1E2229" if dark else "#FFFFFF")
        text = "#E6E9EF" if dark else "#1F2430"
        self.setStyleSheet("QDialog{background:%s;}" % bg)
        self._header.setStyleSheet(
            "QWidget#setHeader{background:%s;border-bottom:1px solid %s;}"
            % (panel, line))
        self._footer.setStyleSheet(
            "QWidget#setFooter{background:%s;border-top:1px solid %s;}"
            % (panel, line))
        self._header_title.setStyleSheet(
            "color:%s;background:transparent;" % text)

    # ------------------------------------------------------------ 对外

    def current_value(self):
        return self._current

    def current_theme(self):
        return self._theme
