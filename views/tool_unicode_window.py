#!/usr/bin/env python3
# -*- coding:utf-8 -*-
import re

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel
)
from PySide6.QtGui import QIcon, QGuiApplication


class ToolUnicodeWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("UniCode中文互转")
        self.setGeometry(200, 200, 800, 500)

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

    def _init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setSpacing(15)
        main_layout.setContentsMargins(20, 20, 20, 20)

        # 左边Unicode输入框
        left_group = QWidget()
        left_layout = QVBoxLayout(left_group)
        left_label = QLabel("Unicode")
        self.unicode_input = QTextEdit()
        self.unicode_input.setPlaceholderText("请输入Unicode编码...\n例如: \\u4f60\\u597d")
        self.unicode_input.setMinimumHeight(400)
        left_layout.addWidget(left_label)
        left_layout.addWidget(self.unicode_input)

        # 中间按钮组
        button_group = QWidget()
        button_layout = QVBoxLayout(button_group)
        button_layout.setSpacing(10)

        self.unicode_to_chinese_btn = QPushButton("Unicode → 中文")
        self.unicode_to_chinese_btn.clicked.connect(self._unicode_to_chinese)

        self.chinese_to_unicode_btn = QPushButton("Unicode ← 中文")
        self.chinese_to_unicode_btn.clicked.connect(self._chinese_to_unicode)

        button_layout.addWidget(self.unicode_to_chinese_btn)
        button_layout.addWidget(self.chinese_to_unicode_btn)

        # 右边中文输出框
        right_group = QWidget()
        right_layout = QVBoxLayout(right_group)
        right_label = QLabel("中文")
        self.chinese_output = QTextEdit()
        self.chinese_output.setPlaceholderText("转码结果将显示在这里...")
        self.chinese_output.setMinimumHeight(400)
        right_layout.addWidget(right_label)
        right_layout.addWidget(self.chinese_output)

        main_layout.addWidget(left_group)
        main_layout.addWidget(button_group)
        main_layout.addWidget(right_group)

    def _unicode_to_chinese(self):
        """Unicode转中文"""
        text = self.unicode_input.toPlainText()
        try:
            # 只替换 \uXXXX，别对整串用 unicode_escape：
            # 它会把直接写进来的中文当 latin-1 解成乱码。
            def _unescape(m):
                try:
                    return chr(int(m.group(1), 16))
                except ValueError:
                    return m.group(0)

            result = re.sub(r"\\u([0-9a-fA-F]{4})", _unescape, text)
            self.chinese_output.setPlainText(result)
        except Exception as e:
            self.chinese_output.setPlainText(f"转码错误: {str(e)}")

    def _chinese_to_unicode(self):
        """中文转Unicode"""
        text = self.chinese_output.toPlainText()
        try:
            # 逐字符转 \uXXXX：unicode_escape 会把 é/© 这类 Latin-1 区
            # 字符编成 \xe9，而反向解析只认 \uXXXX，结果没法转回来
            result = "".join(
                ch if ord(ch) <= 127 else "\\u%04x" % ord(ch)
                for ch in text)
            self.unicode_input.setPlainText(result)
        except Exception as e:
            self.unicode_input.setPlainText(f"转码错误: {str(e)}")
