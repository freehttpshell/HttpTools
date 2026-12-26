# !/usr/bin/env python3
# -*- coding:utf-8 -*-
import secrets
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QGridLayout,
    QLineEdit, QPushButton, QLabel, QFrame
)
from PySide6.QtGui import QIcon, QGuiApplication, QFontDatabase
from PySide6.QtCore import QTimer

# ===================== 可自行修改的字符集与长度配置 =====================

# 常用特殊字符（需要增删直接改这个字符串即可，不要带引号类字符以免终端里转义麻烦）
SPECIAL_CHARS = "!$%^&*()-_=+[];:,.?~"

# 字母、数字字符集
UPPER_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
LOWER_CHARS = "abcdefghijklmnopqrstuvwxyz"
DIGIT_CHARS = "0123456789"

# 密码长度范围（含边界）：每个长度占一行，即 6、7、8 ... 12 共 7 行
PASSWORD_MIN_LEN = 6
PASSWORD_MAX_LEN = 16

# 复制成功后按钮文字临时改成这个，多少毫秒后恢复
COPY_TIP_TEXT = "已复制"
COPY_TIP_MS = 1200

# 左侧两列的标题
COMPLEX_TITLE = "大小写字母+数字+特殊字符"
SIMPLE_TITLE = "大小写字母+数字"

# ======================================================================


class ToolPasswordWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("生成随机密码")
        self.setGeometry(200, 200, 940, 560)

        # {长度: QLineEdit} / {长度: QPushButton}
        self.complex_edits = {}
        self.simple_edits = {}
        self.complex_copy_btns = {}
        self.simple_copy_btns = {}

        self._init_ui()
        # 打开即先给一组密码，省得用户再点一次
        self._generate_passwords()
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
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setSpacing(16)
        main_layout.setContentsMargins(20, 20, 20, 20)

        # 顶部：生成按钮
        self.generate_btn = QPushButton("生成随机密码")
        self.generate_btn.setMinimumHeight(40)
        self.generate_btn.clicked.connect(self._generate_passwords)
        main_layout.addWidget(self.generate_btn)

        # 分隔线
        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        main_layout.addWidget(separator)

        # 密码区：0=长度 1/2=复杂密码+复制 3/4=字母数字密码+复制
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setContentsMargins(0, 0, 0, 0)

        # 表头
        header_len = QLabel("密码长度")
        header_len.setFixedWidth(72)
        header_complex = QLabel(COMPLEX_TITLE)
        header_simple = QLabel(SIMPLE_TITLE)
        header_copy1 = QLabel("")
        header_copy2 = QLabel("")
        for lb in (header_len, header_complex, header_simple):
            f = lb.font()
            f.setBold(True)
            lb.setFont(f)
        grid.addWidget(header_len, 0, 0)
        grid.addWidget(header_complex, 0, 1)
        grid.addWidget(header_copy1, 0, 2)
        grid.addWidget(header_simple, 0, 3)
        grid.addWidget(header_copy2, 0, 4)

        fixed_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        fixed_font.setPointSize(10)

        # 每个长度一行：6 位、7 位 ... 12 位
        for row, length in enumerate(range(PASSWORD_MIN_LEN, PASSWORD_MAX_LEN + 1), start=1):
            len_label = QLabel("%d位" % length)
            len_label.setFixedWidth(72)

            complex_edit = self._create_password_edit(fixed_font)
            complex_copy_btn = self._create_copy_button("复制%d位密码" % length)
            simple_edit = self._create_password_edit(fixed_font)
            simple_copy_btn = self._create_copy_button("复制%d位密码" % length)

            complex_copy_btn.clicked.connect(
                lambda _=False, n=length: self._copy_to_clipboard(
                    self.complex_edits[n].text(), self.complex_copy_btns[n],
                    "%d位%s密码" % (n, COMPLEX_TITLE)
                )
            )
            simple_copy_btn.clicked.connect(
                lambda _=False, n=length: self._copy_to_clipboard(
                    self.simple_edits[n].text(), self.simple_copy_btns[n],
                    "%d位%s密码" % (n, SIMPLE_TITLE)
                )
            )

            grid.addWidget(len_label, row, 0)
            grid.addWidget(complex_edit, row, 1)
            grid.addWidget(complex_copy_btn, row, 2)
            grid.addWidget(simple_edit, row, 3)
            grid.addWidget(simple_copy_btn, row, 4)

            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(3, 1)

            self.complex_edits[length] = complex_edit
            self.simple_edits[length] = simple_edit
            self.complex_copy_btns[length] = complex_copy_btn
            self.simple_copy_btns[length] = simple_copy_btn

        main_layout.addLayout(grid)
        main_layout.addStretch()

    @staticmethod
    def _create_password_edit(font):
        """只读密码框"""
        edit = QLineEdit()
        edit.setReadOnly(True)
        edit.setMinimumHeight(34)
        edit.setFont(font)
        edit.setCursorPosition(0)
        edit.setPlaceholderText("点击上方按钮生成密码...")
        return edit

    @staticmethod
    def _create_copy_button(label="复制"):
        btn = QPushButton(label)
        # 记住默认文字，复制成功提示"已复制"后要恢复成这个
        btn.setProperty("default_text", label)
        btn.setFixedWidth(112)
        btn.setMinimumHeight(34)
        return btn

    # ===================== 生成逻辑 =====================

    @staticmethod
    def _random_password(pools, length):
        """从多个字符池中各取至少一个，再补足到指定长度，最后打乱顺序"""
        pool_list = [p for p in pools if p]
        if not pool_list:
            return ""

        # 长度不够覆盖所有字符池时，至少保证能放下每个池一个字符
        length = max(length, len(pool_list))

        chars = [secrets.choice(p) for p in pool_list]
        all_chars = "".join(pool_list)
        while len(chars) < length:
            chars.append(secrets.choice(all_chars))

        # 用 secrets 的随机源打乱，保证不出现固定前缀
        secrets.SystemRandom().shuffle(chars)
        return "".join(chars)

    def _generate_passwords(self):
        """按长度逐行生成两种类型的随机密码"""
        for length in range(PASSWORD_MIN_LEN, PASSWORD_MAX_LEN + 1):
            # 大写 + 小写 + 数字 + 特殊字符
            complex_edit = self.complex_edits[length]
            complex_edit.setText(
                self._random_password([UPPER_CHARS, LOWER_CHARS, DIGIT_CHARS, SPECIAL_CHARS], length)
            )
            complex_edit.setCursorPosition(0)

            # 大小写字母 + 数字（三个池各保底至少一个）
            simple_edit = self.simple_edits[length]
            simple_edit.setText(
                self._random_password([UPPER_CHARS, LOWER_CHARS, DIGIT_CHARS], length)
            )
            simple_edit.setCursorPosition(0)

            # 重新生成后把复制按钮文字复位
            self.complex_copy_btns[length].setText(self.complex_copy_btns[length].property("default_text"))
            self.simple_copy_btns[length].setText(self.simple_copy_btns[length].property("default_text"))

    # ===================== 复制逻辑 =====================

    def _copy_to_clipboard(self, text, button, tip_name):
        """复制到系统剪贴板，并给按钮一个短暂的状态反馈"""
        if not text:
            self.statusBar().showMessage("请先点击“生成随机密码”", 3000)
            return

        QGuiApplication.clipboard().setText(text)
        button.setText(COPY_TIP_TEXT)
        QTimer.singleShot(COPY_TIP_MS, lambda: button.setText(button.property("default_text")))
        self.statusBar().showMessage("%s已复制到剪贴板" % tip_name, COPY_TIP_MS)
