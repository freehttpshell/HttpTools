# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""二维码生成工具窗口：输入文字 -> 生成标准二维码 -> 预览 / 保存 / 清理。"""
import io

import qrcode
from qrcode.constants import ERROR_CORRECT_M

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap, QImage
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QGridLayout, QHBoxLayout,
    QPlainTextEdit, QPushButton, QLabel, QGroupBox, QFileDialog
)
from PySide6.QtGui import QGuiApplication

# ===================== 可自行修改的配置 =====================

# 纠错级别：L 7% / M 15% / Q 25% / H 30%，M 是常见默认
QR_ERROR_CORRECTION = ERROR_CORRECT_M
# 每个黑白格子的像素数，越大生成的图越大
QR_BOX_SIZE = 10
# 四周留白格数（标准建议 ≥ 4）
QR_BORDER = 4

# 内容字节数上限（UTF-8，1 个汉字占 3 字节，约 333 个汉字）。
# 依据：微信支付官方规范——内容 200 字符已"较难识别"、1000 字符"无法识别"；
# QR 码理论容量为二进制 2953 字节（中文 UTF-8 约 984 字）。
MAX_QR_BYTES = 1000

# 保存对话框的格式过滤器（扩展名 -> PIL 保存格式）
SAVE_FORMATS = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "bmp": "BMP",
}

# ============================================================


class ToolQrcodeWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("生成二维码")
        self.setGeometry(220, 140, 560, 790)

        self._qr_image = None  # 当前生成的 PIL 图片，保存时用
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

        # ---- 上：文字输入 + 三个按钮 ----
        input_group = QGroupBox("二维码内容")
        input_grid = QGridLayout(input_group)
        input_grid.setHorizontalSpacing(10)
        input_grid.setVerticalSpacing(8)

        self.src_edit = QPlainTextEdit()
        self.src_edit.setPlaceholderText("在此输入要生成二维码的文字或链接...")
        self.src_edit.setFixedHeight(80)
        # 输入即实时提示字数（二维码容量按 UTF-8 字节算，1 个汉字占 3 字节）
        self.src_edit.textChanged.connect(self._update_byte_hint)

        self.byte_hint = QLabel("0 / %d 字节（1 个汉字占 3 字节，约可输入 %d 个汉字）"
                                % (MAX_QR_BYTES, MAX_QR_BYTES // 3))

        self.gen_btn = QPushButton("生成二维码")
        self.gen_btn.setFixedWidth(120)
        self.gen_btn.setMinimumHeight(36)
        self.gen_btn.clicked.connect(self._do_generate)

        self.save_btn = QPushButton("保存二维码")
        self.save_btn.setFixedWidth(120)
        self.save_btn.setMinimumHeight(36)
        self.save_btn.clicked.connect(self._do_save)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.setFixedWidth(110)
        self.clear_btn.setMinimumHeight(36)
        self.clear_btn.clicked.connect(self._do_clear)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addWidget(self.gen_btn)
        btn_row.addWidget(self.save_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()

        input_grid.addWidget(self.src_edit, 0, 0)
        input_grid.addWidget(self.byte_hint, 1, 0)
        input_grid.addLayout(btn_row, 2, 0)
        main.addWidget(input_group)

        # ---- 下：二维码预览 ----
        preview_group = QGroupBox("二维码预览")
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = QLabel("点击上方“生成二维码”...")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setFixedWidth(500)
        self.preview_label.setFixedHeight(500)
        self.preview_label.setStyleSheet(
            "QLabel { background-color: #FFFFFF; border: 1px solid #D0D0D0; }")
        preview_layout.addWidget(self.preview_label)
        main.addWidget(preview_group)
        main.addStretch()

    # ===================== 功能逻辑 =====================

    @staticmethod
    def _byte_len(text):
        """内容按 UTF-8 编码后的字节数（二维码容量按字节计）。"""
        return len(text.encode("utf-8"))

    def _update_byte_hint(self):
        used = self._byte_len(self.src_edit.toPlainText())
        self.byte_hint.setText("%d / %d 字节（1 个汉字占 3 字节，约可输入 %d 个汉字）"
                               % (used, MAX_QR_BYTES, MAX_QR_BYTES // 3))
        over = used > MAX_QR_BYTES
        self.byte_hint.setStyleSheet(
            "QLabel { color: #E24B4A; }" if over else "")
        if over:
            self.byte_hint.setText(self.byte_hint.text() + "，已超限，微信可能扫不出来")

    def _do_generate(self):
        text = self.src_edit.toPlainText()
        if not text:
            self.statusBar().showMessage("请先输入要生成二维码的内容", 3000)
            return
        used = self._byte_len(text)
        if used > MAX_QR_BYTES:
            # 内容超限时不能生成，同时清掉旧二维码，避免误用扫不出内容的码
            self._qr_image = None
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText("内容超出上限，无法生成")
            self.statusBar().showMessage(
                "内容超出上限（%d / %d 字节）：内容越多二维码越密，微信扫一扫将无法识别，请精简内容"
                % (used, MAX_QR_BYTES), 5000)
            return
        qr = qrcode.QRCode(
            error_correction=QR_ERROR_CORRECTION,
            box_size=QR_BOX_SIZE,
            border=QR_BORDER,
        )
        qr.add_data(text)
        qr.make(fit=True)
        self._qr_image = qr.make_image(fill_color="black", back_color="white")

        png = io.BytesIO()
        self._qr_image.save(png, format="PNG")
        pix = QPixmap()
        pix.loadFromData(png.getvalue(), "PNG")
        self.preview_label.setPixmap(pix)
        self.statusBar().showMessage("二维码已生成（%dx%d 像素），可点击“保存二维码”保存"
                                     % (pix.width(), pix.height()), 4000)

    def _do_save(self):
        if self._qr_image is None:
            self.statusBar().showMessage("还没有二维码，请先点“生成二维码”", 3000)
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, "保存二维码", "二维码.png",
            "PNG 图片 (*.png);;JPEG 图片 (*.jpg);;BMP 图片 (*.bmp)")
        if not path:
            return
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else "png"
        fmt = SAVE_FORMATS.get(ext)
        if fmt is None:
            self.statusBar().showMessage("不支持的保存格式，请选 png / jpg / bmp", 3000)
            return
        try:
            # JPEG 不支持 RGBA，先转 RGB
            if fmt == "JPEG" and self._qr_image.mode != "RGB":
                self._qr_image.convert("RGB").save(path, format=fmt)
            else:
                self._qr_image.save(path, format=fmt)
        except (OSError, ValueError) as exc:
            self.statusBar().showMessage("保存失败：%s" % exc, 4000)
            return
        self.statusBar().showMessage("二维码已保存到：%s" % path, 4000)

    def _do_clear(self):
        self.src_edit.clear()
        self._qr_image = None
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText("点击上方“生成二维码”...")
        self.statusBar().showMessage("已清理文字和二维码", 3000)
        self._update_byte_hint()
