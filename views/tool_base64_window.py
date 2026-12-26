# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""Base64 编码解码工具窗口：字符串 ↔ Base64。"""
import base64
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel
)
from PySide6.QtGui import  QGuiApplication


class ToolBase64Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Base64编码解码")
        self.setGeometry(200, 200, 800, 420)

        self._init_ui()

    def _init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setSpacing(15)
        main_layout.setContentsMargins(20, 20, 20, 20)

        # 左边输入框
        left_group = QWidget()
        left_layout = QVBoxLayout(left_group)
        left_label = QLabel("字符串")
        self.string_input = QTextEdit()
        self.string_input.setPlaceholderText("这里输入字符串...")
        self.string_input.setMinimumHeight(260)
        left_layout.addWidget(left_label)
        left_layout.addWidget(self.string_input)

        # 中间按钮组
        button_group = QWidget()
        button_layout = QVBoxLayout(button_group)
        button_layout.setSpacing(10)

        self.string_encode_btn = QPushButton("编码(字符串 → BASE64)")
        self.string_encode_btn.clicked.connect(self._encode_string)

        self.string_decode_btn = QPushButton("解码(字符串 ← BASE64)")
        self.string_decode_btn.clicked.connect(self._decode_string)

        button_layout.addWidget(self.string_encode_btn)
        button_layout.addWidget(self.string_decode_btn)

        # 右边输出框
        right_group = QWidget()
        right_layout = QVBoxLayout(right_group)
        right_label = QLabel("Base64")
        self.string_output = QTextEdit()
        self.string_output.setPlaceholderText("这里输入Base64编码...")
        self.string_output.setMinimumHeight(260)
        right_layout.addWidget(right_label)
        right_layout.addWidget(self.string_output)

        main_layout.addWidget(left_group)
        main_layout.addWidget(button_group)
        main_layout.addWidget(right_group)

        self._center_on_screen()

    def _center_on_screen(self):
        """打开时居中显示到主屏幕可用区域。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    def _encode_string(self):
        """字符串BASE64编码"""
        text = self.string_input.toPlainText()
        try:
            result = base64.b64encode(text.encode('utf-8')).decode('utf-8')
            self.string_output.setPlainText(result)
        except Exception as e:
            self.string_output.setPlainText(f"编码错误: {str(e)}")

    def _decode_string(self):
        """BASE64解码：把右侧结果框的内容解码回左侧输入框"""
        text = self.string_output.toPlainText()
        try:
            result = base64.b64decode(text).decode('utf-8')
            self.string_input.setPlainText(result)
        except Exception as e:
            self.statusBar().showMessage(f"解码错误: {str(e)}", 5000)
