# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""日期时间计算工具窗口：时间戳互转 / 当前时间 / 日期差 / 日期推算 / 日期信息。"""
from datetime import datetime, timedelta

from PySide6.QtCore import QTimer, QDateTime, QDate
from PySide6.QtGui import QIcon, QGuiApplication
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QGridLayout, QHBoxLayout, QScrollArea,
    QLineEdit, QPushButton, QLabel, QFrame, QDateTimeEdit, QDateEdit,
    QSpinBox, QGroupBox
)

# ===================== 可自行修改的配置 =====================

COPY_TIP_TEXT = "已复制"
COPY_TIP_MS = 1200

# 推算天数的上下限
SHIFT_DAYS_MAX = 999999

WEEKDAY_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

# ============================================================


def _weekday_cn(qdate):
    """QDate -> 星期几中文（dayOfWeek: 周一=1 ... 周日=7）"""
    return WEEKDAY_CN[qdate.dayOfWeek() - 1]


class ToolDatetimeWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("日期时间转换")
        self.setGeometry(180, 100, 820, 810)

        self._init_ui()

        # 当前时间每秒刷新
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._refresh_clock)
        self._clock_timer.start(1000)
        self._refresh_clock()

        # 高度按页面内容自适应（宽度仍取初始设定值），留出标题栏/状态栏空间
        self._fit_window_height()
        self._center_on_screen()

    def _center_on_screen(self):
        """打开时居中显示到主屏幕可用区域。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    def _fit_window_height(self):
        """按内容实际高度收紧窗口高度，避免底部大片空白。"""
        need = self._page.sizeHint().height() + 54  # 54 ≈ 标题栏(31) + 状态栏(23)
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry().height() if screen else 900
        self.setGeometry(self.x(), self.y(), self.width(),
                         max(400, min(self.height(), need, avail - 40)))

    # ===================== 界面 =====================

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        page = QWidget()
        scroll.setWidget(page)
        self._page = page  # 保存引用，供按内容自适应窗口高度
        main = QVBoxLayout(page)
        main.setSpacing(12)
        main.setContentsMargins(16, 16, 16, 16)

        main.addWidget(self._build_now_group())
        main.addWidget(self._build_ts_to_date_group())
        main.addWidget(self._build_date_to_ts_group())
        main.addWidget(self._build_diff_group())
        main.addWidget(self._build_shift_group())
        main.addWidget(self._build_info_group())
        main.addStretch()

    @staticmethod
    def _create_readonly_edit(font=None):
        edit = QLineEdit()
        edit.setReadOnly(True)
        edit.setMinimumHeight(32)
        if font:
            edit.setFont(font)
        edit.setCursorPosition(0)
        return edit

    def _create_copy_button(self, label="复制"):
        btn = QPushButton(label)
        btn.setProperty("default_text", label)
        btn.setFixedWidth(88)
        btn.setMinimumHeight(32)
        btn.clicked.connect(
            lambda _=False, b=btn: self._copy_btn_text(b)
        )
        return btn

    def _copy_btn_text(self, btn):
        """按钮式复制：复制 btn 所在行结果框的内容（结果框挂在按钮的 buddy 属性上）。"""
        edit = btn.property("result_edit")
        if edit is None:
            return
        self._copy_to_clipboard(edit.text(), btn, btn.property("tip_name") or "内容")

    def _bind_result(self, edit, btn, tip_name):
        """把结果框、复制按钮、状态栏提示名绑在一起。"""
        btn.setProperty("result_edit", edit)
        btn.setProperty("tip_name", tip_name)

    def _build_now_group(self):
        group = QGroupBox("当前时间（每秒自动刷新）")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.now_dt_edit = self._create_readonly_edit()
        self.now_ms_edit = self._create_readonly_edit()
        self.now_s_edit = self._create_readonly_edit()

        btn_dt = self._create_copy_button()
        btn_ms = self._create_copy_button()
        btn_s = self._create_copy_button()
        self._bind_result(self.now_dt_edit, btn_dt, "当前时间")
        self._bind_result(self.now_ms_edit, btn_ms, "当前毫秒时间戳")
        self._bind_result(self.now_s_edit, btn_s, "当前秒时间戳")

        grid.addWidget(QLabel("本地时间"), 0, 0)
        grid.addWidget(self.now_dt_edit, 0, 1)
        grid.addWidget(btn_dt, 0, 2)
        grid.addWidget(QLabel("毫秒时间戳"), 1, 0)
        grid.addWidget(self.now_ms_edit, 1, 1)
        grid.addWidget(btn_ms, 1, 2)
        grid.addWidget(QLabel("秒时间戳"), 2, 0)
        grid.addWidget(self.now_s_edit, 2, 1)
        grid.addWidget(btn_s, 2, 2)
        grid.setColumnStretch(1, 1)
        return group

    def _build_ts_to_date_group(self):
        """时间戳 → 日期：毫秒、秒各占一行（输入 + 转换 + 结果 + 复制）"""
        group = QGroupBox("时间戳 → 日期")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        # ---- 毫秒时间戳行 ----
        self.ts_input = QLineEdit()
        self.ts_input.setPlaceholderText("输入毫秒时间戳")
        self.ts_input.setMinimumHeight(32)
        ts_go = QPushButton("毫秒 → 日期")
        ts_go.setFixedWidth(110)
        ts_go.setMinimumHeight(32)
        ts_go.clicked.connect(self._ts_to_date)

        self.ts_local_edit = self._create_readonly_edit()
        btn_local = self._create_copy_button()
        self._bind_result(self.ts_local_edit, btn_local, "本地时间")

        grid.addWidget(QLabel("毫秒时间戳"), 0, 0)
        grid.addWidget(self.ts_input, 0, 1)
        grid.addWidget(ts_go, 0, 2)
        grid.addWidget(self.ts_local_edit, 0, 3)
        grid.addWidget(btn_local, 0, 4)

        # ---- 秒时间戳行 ----
        self.ts_s_input = QLineEdit()
        self.ts_s_input.setPlaceholderText("输入秒时间戳")
        self.ts_s_input.setMinimumHeight(32)
        ts_s_go = QPushButton("秒 → 日期")
        ts_s_go.setFixedWidth(110)
        ts_s_go.setMinimumHeight(32)
        ts_s_go.clicked.connect(self._ts_s_to_date)

        self.ts_s_local_edit = self._create_readonly_edit()
        btn_s_local = self._create_copy_button()
        self._bind_result(self.ts_s_local_edit, btn_s_local, "本地时间")

        grid.addWidget(QLabel("秒时间戳"), 1, 0)
        grid.addWidget(self.ts_s_input, 1, 1)
        grid.addWidget(ts_s_go, 1, 2)
        grid.addWidget(self.ts_s_local_edit, 1, 3)
        grid.addWidget(btn_s_local, 1, 4)

        # 回车即转换
        self.ts_input.returnPressed.connect(self._ts_to_date)
        self.ts_s_input.returnPressed.connect(self._ts_s_to_date)

        grid.setColumnStretch(3, 1)     # 结果列撑满剩余宽度
        return group

    def _build_date_to_ts_group(self):
        """日期 → 时间戳：毫秒、秒两行各用自己的日期选择器，互不影响"""
        group = QGroupBox("日期 → 时间戳")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        def make_pick():
            pick = QDateTimeEdit(QDateTime.currentDateTime())
            pick.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            pick.setCalendarPopup(True)
            pick.setMinimumHeight(32)
            return pick

        # ---- 毫秒行 ----
        self.dt_pick = make_pick()
        dt_go = QPushButton("日期 → 时间戳(毫秒)")
        dt_go.setFixedWidth(150)
        dt_go.setMinimumHeight(32)
        dt_go.clicked.connect(self._date_to_ts)

        self.dt_ms_edit = self._create_readonly_edit()
        btn_dtms = self._create_copy_button()
        self._bind_result(self.dt_ms_edit, btn_dtms, "毫秒时间戳")

        grid.addWidget(self.dt_pick, 0, 0)
        grid.addWidget(dt_go, 0, 1)
        grid.addWidget(self.dt_ms_edit, 0, 2)
        grid.addWidget(btn_dtms, 0, 3)

        # ---- 秒行 ----
        self.dt_s_pick = make_pick()
        dt_s_go = QPushButton("日期 → 时间戳(秒)")
        dt_s_go.setFixedWidth(150)
        dt_s_go.setMinimumHeight(32)
        dt_s_go.clicked.connect(self._date_to_ts_s)

        self.dt_s_edit = self._create_readonly_edit()
        btn_dts = self._create_copy_button()
        self._bind_result(self.dt_s_edit, btn_dts, "秒时间戳")

        grid.addWidget(self.dt_s_pick, 1, 0)
        grid.addWidget(dt_s_go, 1, 1)
        grid.addWidget(self.dt_s_edit, 1, 2)
        grid.addWidget(btn_dts, 1, 3)

        grid.setColumnStretch(2, 1)
        return group

    def _build_diff_group(self):
        group = QGroupBox("日期差计算")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.diff_date_a = QDateEdit(QDate.currentDate())
        self.diff_date_b = QDateEdit(QDate.currentDate())
        for pick in (self.diff_date_a, self.diff_date_b):
            pick.setDisplayFormat("yyyy-MM-dd")
            pick.setCalendarPopup(True)
            pick.setMinimumHeight(32)

        diff_go = QPushButton("计算时间差")
        diff_go.setFixedWidth(120)
        diff_go.setMinimumHeight(32)
        diff_go.clicked.connect(self._calc_diff)

        self.diff_result = self._create_readonly_edit()
        btn_diff = self._create_copy_button()
        self._bind_result(self.diff_result, btn_diff, "时间差结果")

        # 第一行：开始 / 结束 / 计算
        row1 = QHBoxLayout()
        row1.setSpacing(10)
        row1.addWidget(QLabel("开始日期"))
        row1.addWidget(self.diff_date_a, 1)
        row1.addWidget(QLabel("结束日期"))
        row1.addWidget(self.diff_date_b, 1)
        row1.addWidget(diff_go)
        grid.addLayout(row1, 0, 0, 1, 2)

        # 第二行：结果 + 复制
        grid.addWidget(self.diff_result, 1, 0)
        grid.addWidget(btn_diff, 1, 1)
        grid.setColumnStretch(0, 1)
        return group

    def _build_shift_group(self):
        group = QGroupBox("日期推算（加 / 减 N 天）")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.shift_date = QDateEdit(QDate.currentDate())
        self.shift_date.setDisplayFormat("yyyy-MM-dd")
        self.shift_date.setCalendarPopup(True)
        self.shift_date.setMinimumHeight(32)

        self.shift_days = QSpinBox()
        self.shift_days.setRange(-SHIFT_DAYS_MAX, SHIFT_DAYS_MAX)
        self.shift_days.setValue(7)
        self.shift_days.setMinimumHeight(32)
        self.shift_days.setSuffix(" 天")

        add_btn = QPushButton("加")
        add_btn.setFixedWidth(64)
        add_btn.setMinimumHeight(32)
        add_btn.clicked.connect(lambda: self._shift_date_by(1))
        sub_btn = QPushButton("减")
        sub_btn.setFixedWidth(64)
        sub_btn.setMinimumHeight(32)
        sub_btn.clicked.connect(lambda: self._shift_date_by(-1))

        self.shift_result = self._create_readonly_edit()
        btn_shift = self._create_copy_button()
        self._bind_result(self.shift_result, btn_shift, "推算结果")

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(QLabel("基准日期"))
        row.addWidget(self.shift_date, 1)
        row.addWidget(QLabel("天数"))
        row.addWidget(self.shift_days)
        row.addWidget(add_btn)
        row.addWidget(sub_btn)

        grid.addLayout(row, 0, 0, 1, 3)
        grid.addWidget(self.shift_result, 1, 0, 1, 2)
        grid.addWidget(btn_shift, 1, 2)
        grid.setColumnStretch(0, 1)
        return group

    def _build_info_group(self):
        group = QGroupBox("日期信息（附带小功能）")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.info_date = QDateEdit(QDate.currentDate())
        self.info_date.setDisplayFormat("yyyy-MM-dd")
        self.info_date.setCalendarPopup(True)
        self.info_date.setMinimumHeight(32)

        info_go = QPushButton("查看信息")
        info_go.setFixedWidth(120)
        info_go.setMinimumHeight(32)
        info_go.clicked.connect(self._show_date_info)

        self.info_result = self._create_readonly_edit()
        btn_info = self._create_copy_button()
        self._bind_result(self.info_result, btn_info, "日期信息")

        grid.addWidget(self.info_date, 0, 0)
        grid.addWidget(info_go, 0, 1)
        grid.addWidget(self.info_result, 1, 0, 1, 2)
        grid.addWidget(btn_info, 1, 2)
        grid.setColumnStretch(0, 1)
        return group

    # ===================== 功能逻辑 =====================

    def _refresh_clock(self):
        now = QDateTime.currentDateTime()
        self.now_dt_edit.setText(now.toString("yyyy-MM-dd HH:mm:ss"))
        self.now_ms_edit.setText(str(now.toMSecsSinceEpoch()))
        self.now_s_edit.setText(str(now.toSecsSinceEpoch()))

    @staticmethod
    def _parse_ts(text):
        """毫秒时间戳（兼容 10 位秒）。返回 int 毫秒，失败返回 None。"""
        # isdigit() 对 ²、③ 等也返回 True，但 int() 解不了它们；
        # isdecimal() 才是「能直接转 int 的十进制数字」
        digits = "".join(ch for ch in text if ch.isdecimal())
        if not digits:
            return None
        try:
            value = int(digits)
        except ValueError:
            return None
        if value < 10 ** 12:  # 10 位左右的按秒处理
            value *= 1000
        try:
            datetime.fromtimestamp(value / 1000)
        except (OverflowError, OSError, ValueError):
            return None
        return value

    @staticmethod
    def _parse_ts_seconds(text):
        """秒时间戳（兼容 13 位毫秒，自动折算成秒）。失败返回 None。"""
        # isdigit() 对 ²、③ 等也返回 True，但 int() 解不了它们；
        # isdecimal() 才是「能直接转 int 的十进制数字」
        digits = "".join(ch for ch in text if ch.isdecimal())
        if not digits:
            return None
        try:
            value = int(digits)
        except ValueError:
            return None
        if value >= 10 ** 12:  # 粘错了 13 位毫秒：折算回秒
            value //= 1000
        try:
            datetime.fromtimestamp(value)
        except (OverflowError, OSError, ValueError):
            return None
        return value

    def _ts_to_date(self):
        ms = self._parse_ts(self.ts_input.text())
        if ms is None:
            self.ts_local_edit.setText("")
            self.statusBar().showMessage("时间戳无效，请输入毫秒(13位)或秒(10位)时间戳", 3000)
            return
        dt = QDateTime.fromMSecsSinceEpoch(ms)
        self.ts_local_edit.setText(dt.toString("yyyy-MM-dd HH:mm:ss"))

    def _ts_s_to_date(self):
        sec = self._parse_ts_seconds(self.ts_s_input.text())
        if sec is None:
            self.ts_s_local_edit.setText("")
            self.statusBar().showMessage("时间戳无效，请输入秒(10位)或毫秒(13位)时间戳", 3000)
            return
        dt = QDateTime.fromSecsSinceEpoch(sec)
        self.ts_s_local_edit.setText(dt.toString("yyyy-MM-dd HH:mm:ss"))

    def _date_to_ts(self):
        self.dt_ms_edit.setText(str(self.dt_pick.dateTime().toMSecsSinceEpoch()))

    def _date_to_ts_s(self):
        self.dt_s_edit.setText(str(self.dt_s_pick.dateTime().toSecsSinceEpoch()))

    def _calc_diff(self):
        a, b = self.diff_date_a.date(), self.diff_date_b.date()
        days = a.daysTo(b)
        if days >= 0:
            text = "%s(%s) → %s(%s)：相差 %d 天" % (
                a.toString("yyyy-MM-dd"), _weekday_cn(a),
                b.toString("yyyy-MM-dd"), _weekday_cn(b), days)
        else:
            text = "%s(%s) → %s(%s)：相差 %d 天（结束日期早于开始日期）" % (
                a.toString("yyyy-MM-dd"), _weekday_cn(a),
                b.toString("yyyy-MM-dd"), _weekday_cn(b), -days)
        self.diff_result.setText(text)

    def _shift_date_by(self, sign):
        base = self.shift_date.date()
        days = self.shift_days.value() * sign
        result = base.addDays(days)
        self.shift_result.setText(
            "%s %s %d 天 = %s（%s）" % (
                base.toString("yyyy-MM-dd"),
                "加" if days >= 0 else "减", abs(days),
                result.toString("yyyy-MM-dd"), _weekday_cn(result))
        )

    def _show_date_info(self):
        d = self.info_date.date()
        py = datetime(d.year(), d.month(), d.day())
        leap = (py.year % 4 == 0 and py.year % 100 != 0) or py.year % 400 == 0
        iso_year, iso_week, _ = py.isocalendar()
        self.info_result.setText(
            "%s（%s）· 一年中第 %d 天 · ISO 第 %d 周（%d 年） · %s" % (
                d.toString("yyyy-MM-dd"), _weekday_cn(d),
                d.dayOfYear(), iso_week, iso_year,
                "闰年" if leap else "平年")
        )

    # ===================== 复制 =====================

    def _copy_to_clipboard(self, text, button, tip_name):
        if not text:
            self.statusBar().showMessage("内容为空，请先执行转换/计算", 3000)
            return
        QGuiApplication.clipboard().setText(text)
        button.setText(COPY_TIP_TEXT)
        QTimer.singleShot(COPY_TIP_MS, lambda: button.setText(button.property("default_text")))
        self.statusBar().showMessage("%s已复制到剪贴板" % tip_name, COPY_TIP_MS)
