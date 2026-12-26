# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""文字加密工具窗口：输入原文，一键按常见算法生成密文，逐项复制；支持一键清理。"""
import base64
import hashlib

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon, QGuiApplication
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QGridLayout, QHBoxLayout,
    QLineEdit, QPlainTextEdit, QPushButton, QLabel, QGroupBox
)

# ===================== 可自行修改的配置 =====================

COPY_TIP_TEXT = "已复制"
COPY_TIP_MS = 1200

# 原文统一按 UTF-8 编码后再做哈希
ENCODE_NAME = "utf-8"

# 加密方式列表：显示名 -> 取值函数（输入原文，返回密文字符串）
ALGORITHMS = [
    ("MD5（32位）", lambda text: hashlib.md5(text.encode(ENCODE_NAME)).hexdigest()),
    ("MD5（16位）", lambda text: hashlib.md5(text.encode(ENCODE_NAME)).hexdigest()[8:24]),
    ("SHA1", lambda text: hashlib.sha1(text.encode(ENCODE_NAME)).hexdigest()),
    ("SHA256", lambda text: hashlib.sha256(text.encode(ENCODE_NAME)).hexdigest()),
    ("SHA512", lambda text: hashlib.sha512(text.encode(ENCODE_NAME)).hexdigest()),
    ("Base64", lambda text: base64.b64encode(text.encode(ENCODE_NAME)).decode("ascii")),
]

# ============================================================


class ToolTextEncryptWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("文本加密")
        self.setGeometry(200, 140, 860, 510)

        self._result_edits = {}
        self._init_ui()
        self._center_on_screen()

    def _center_on_screen(self):
        """打开时居中显示到主屏幕可用区域。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)
    # ===================== 界面 =====================

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setSpacing(12)
        main.setContentsMargins(16, 16, 16, 16)

        # ---- 上：原文输入 + 两个按钮 ----
        input_group = QGroupBox("原始文字")
        input_grid = QGridLayout(input_group)
        input_grid.setHorizontalSpacing(10)
        input_grid.setVerticalSpacing(8)

        self.src_edit = QPlainTextEdit()
        self.src_edit.setPlaceholderText("在此输入要加密的文字...")
        self.src_edit.setFixedHeight(88)

        self.encrypt_btn = QPushButton("加密")
        self.encrypt_btn.setFixedWidth(110)
        self.encrypt_btn.setMinimumHeight(36)
        self.encrypt_btn.clicked.connect(self._do_encrypt)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.setFixedWidth(110)
        self.clear_btn.setMinimumHeight(36)
        self.clear_btn.clicked.connect(self._do_clear)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addWidget(self.encrypt_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()

        input_grid.addWidget(self.src_edit, 0, 0)
        input_grid.addLayout(btn_row, 1, 0)
        main.addWidget(input_group)

        # ---- 下：各加密方式结果 ----
        result_group = QGroupBox("加密结果")
        grid = QGridLayout(result_group)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        for row, (name, _) in enumerate(ALGORITHMS):
            edit = self._create_result_edit()
            btn = self._create_copy_button()
            btn.setProperty("result_edit", edit)
            btn.setProperty("tip_name", name)
            btn.clicked.connect(lambda _=False, b=btn: self._copy_button_clicked(b))
            self._result_edits[name] = edit

            grid.addWidget(QLabel(name), row, 0)
            grid.addWidget(edit, row, 1)
            grid.addWidget(btn, row, 2)

        grid.setColumnStretch(1, 1)
        main.addWidget(result_group)
        main.addStretch()

    @staticmethod
    def _create_result_edit():
        edit = QLineEdit()
        edit.setReadOnly(True)
        edit.setMinimumHeight(32)
        edit.setCursorPosition(0)
        return edit

    @staticmethod
    def _create_copy_button(label="复制"):
        btn = QPushButton(label)
        btn.setProperty("default_text", label)
        btn.setFixedWidth(88)
        btn.setMinimumHeight(32)
        return btn

    def _copy_button_clicked(self, btn):
        edit = btn.property("result_edit")
        if edit is None:
            return
        self._copy_to_clipboard(edit.text(), btn, btn.property("tip_name") or "密文")

    # ===================== 功能逻辑 =====================

    def _do_encrypt(self):
        text = self.src_edit.toPlainText()
        if not text:
            self.statusBar().showMessage("请先输入要加密的文字", 3000)
            return
        for name, fn in ALGORITHMS:
            self._result_edits[name].setText(fn(text))
            self._result_edits[name].setCursorPosition(0)
        self.statusBar().showMessage("已按 %d 种方式加密完成" % len(ALGORITHMS), 3000)

    def _do_clear(self):
        self.src_edit.clear()
        for edit in self._result_edits.values():
            edit.clear()
        self.statusBar().showMessage("已清理原始文字和加密结果", 3000)

    # ===================== 复制 =====================

    def _copy_to_clipboard(self, text, button, tip_name):
        if not text:
            self.statusBar().showMessage("密文为空，请先点“加密”", 3000)
            return
        QGuiApplication.clipboard().setText(text)
        button.setText(COPY_TIP_TEXT)
        QTimer.singleShot(COPY_TIP_MS, lambda: button.setText(button.property("default_text")))
        self.statusBar().showMessage("%s已复制到剪贴板" % tip_name, COPY_TIP_MS)
