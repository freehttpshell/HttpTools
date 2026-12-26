# !/usr/bin/env python3
# -*- coding:utf-8 -*-
import urllib.parse
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel, QFrame
)
from PySide6.QtGui import QIcon, QGuiApplication

# decodeURI 的保留字符：这些 %XX 序列不被还原（JS 的 decodeURI 语义）
_URI_RESERVED = "/;?:@&=+$,#"
_HEX = set("0123456789abcdefABCDEF")


def _decode_uri(text):
    """JS decodeURI：解码 %XX 序列，但解出来是保留字符的原样保留。

    urllib.parse.unquote 没有 safe 参数（那是 quote 的），这里单趟手工解码：
    %XX 按 UTF-8 分组（后随字节 0x80-0xBF 归属前一个首字节），每组解出
    一个字符——是保留字符就保留原 %XX 文本，否则输出解码结果。单趟处理
    不会像「先 unquote 再正则」那样把新拼出来的 %3A 又解一层。
    """
    out = []
    pending = []      # 本组待解码的 [(原文片段, 字节值)]

    def flush():
        if not pending:
            return
        raw = "".join(p[0] for p in pending)
        data = bytes(p[1] for p in pending)
        try:
            char = data.decode("utf-8")
        except UnicodeDecodeError:
            char = data.decode("utf-8", errors="replace")
        if len(char) == 1 and char in _URI_RESERVED:
            out.append(raw)      # 保留字符：不解码，原样输出 %XX
        else:
            out.append(char)
        pending.clear()

    i, n = 0, len(text)
    while i < n:
        if (text[i] == "%" and i + 3 <= n
                and text[i + 1] in _HEX and text[i + 2] in _HEX):
            byte = int(text[i + 1:i + 3], 16)
            if pending and 0x80 <= byte <= 0xBF:
                pending.append((text[i:i + 3], byte))   # UTF-8 后随字节
            else:
                flush()                                  # 新序列开头
                pending.append((text[i:i + 3], byte))
            i += 3
        else:
            flush()
            out.append(text[i])
            i += 1
    flush()
    return "".join(out)


class ToolUriWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("URI编码解码")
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
        main_layout = QVBoxLayout(central_widget)
        main_layout.setSpacing(20)
        main_layout.setContentsMargins(20, 20, 20, 20)

        # 顶部：原始内容输入框 + 按钮组
        top_group = QWidget()
        top_layout = QHBoxLayout(top_group)
        top_layout.setSpacing(15)

        # 原始内容输入框
        input_group = QWidget()
        input_layout = QVBoxLayout(input_group)
        input_label = QLabel("原始内容")
        self.input_text = QTextEdit()
        self.input_text.setPlaceholderText("请输入需要编码或解码的内容...")
        self.input_text.setMinimumHeight(150)
        input_layout.addWidget(input_label)
        input_layout.addWidget(self.input_text)

        # 按钮组（上下排列）
        button_group = QWidget()
        button_layout = QVBoxLayout(button_group)
        button_layout.setSpacing(10)

        self.encode_btn = QPushButton("编码")
        self.encode_btn.clicked.connect(self._encode)

        self.decode_btn = QPushButton("解码")
        self.decode_btn.clicked.connect(self._decode)

        button_layout.addWidget(self.encode_btn)
        button_layout.addWidget(self.decode_btn)

        top_layout.addWidget(input_group)
        top_layout.addWidget(button_group)

        # 底部：两个输出框并排
        bottom_group = QWidget()
        bottom_layout = QHBoxLayout(bottom_group)
        bottom_layout.setSpacing(15)

        # encodeURI 输出框
        encode_uri_group = QWidget()
        encode_uri_layout = QVBoxLayout(encode_uri_group)
        encode_uri_label = QLabel("encodeURI或decodeURI")
        self.encode_uri_output = QTextEdit()
        self.encode_uri_output.setPlaceholderText("encodeURI或decodeURI结果")
        self.encode_uri_output.setReadOnly(True)
        self.encode_uri_output.setMinimumHeight(150)
        encode_uri_layout.addWidget(encode_uri_label)
        encode_uri_layout.addWidget(self.encode_uri_output)

        # encodeURIComponent 输出框
        encode_component_group = QWidget()
        encode_component_layout = QVBoxLayout(encode_component_group)
        encode_component_label = QLabel("encodeURIComponent或decodeURIComponent")
        self.encode_component_output = QTextEdit()
        self.encode_component_output.setPlaceholderText("encodeURIComponent或decodeURIComponent结果")
        self.encode_component_output.setReadOnly(True)
        self.encode_component_output.setMinimumHeight(150)
        encode_component_layout.addWidget(encode_component_label)
        encode_component_layout.addWidget(self.encode_component_output)

        bottom_layout.addWidget(encode_uri_group)
        bottom_layout.addWidget(encode_component_group)

        main_layout.addWidget(top_group)
        main_layout.addWidget(bottom_group)

    def _encode(self):
        """编码：同时对原始内容进行 encodeURI 和 encodeURIComponent 编码"""
        text = self.input_text.toPlainText()
        # encodeURI 编码
        try:
            # encodeURI 保留 JS 的保留字符，不编码它们
            encode_uri_result = urllib.parse.quote(
                text, safe="/;?:@&=+$,#!~'()*")
            self.encode_uri_output.setPlainText(encode_uri_result)
        except Exception as e:
            self.encode_uri_output.setPlainText(f"编码错误: {str(e)}")
        
        # encodeURIComponent 编码
        try:
            encode_component_result = urllib.parse.quote(text)
            self.encode_component_output.setPlainText(encode_component_result)
        except Exception as e:
            self.encode_component_output.setPlainText(f"编码错误: {str(e)}")

    def _decode(self):
        """解码：同时对原始内容进行 decodeURI 和 decodeURIComponent 解码"""
        text = self.input_text.toPlainText()
        # decodeURI 解码
        try:
            self.encode_uri_output.setPlainText(_decode_uri(text))
        except Exception as e:
            self.encode_uri_output.setPlainText(f"解码错误: {str(e)}")

        # decodeURIComponent 解码
        try:
            decode_component_result = urllib.parse.unquote(text)
            self.encode_component_output.setPlainText(decode_component_result)
        except Exception as e:
            self.encode_component_output.setPlainText(f"解码错误: {str(e)}")