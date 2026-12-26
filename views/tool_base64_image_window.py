# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""Base64 图片互转工具窗口：图片 ↔ Base64（选择本地图片或粘贴 Base64 解码预览）。"""
import base64
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel, QFileDialog
)
from PySide6.QtGui import  QPixmap, QGuiApplication
from PySide6.QtCore import Qt


PREVIEW_W, PREVIEW_H = 300, 300
# 中间按钮组固定高度：与窗口刚打开时一致，三个按钮保持上/中/下分散，
# 最大化时不再被拉伸散开（下方留白）
MID_BUTTON_GROUP_H = 388


class ToolBase64ImageWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Base64图片互转")
        self.setGeometry(200, 200, 862, 372)

        self.selected_image_path = ""
        self.decoded_image_pixmap = None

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

        # 左侧图片预览区域
        image_preview_group = QWidget()
        image_preview_layout = QVBoxLayout(image_preview_group)
        image_preview_label = QLabel("图片预览")
        self.image_label = QLabel()
        self.image_label.setFixedSize(PREVIEW_W, PREVIEW_H)
        self.image_label.setStyleSheet("border: 1px solid #ccc;")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.image_label.setText("选择或者预览图片效果")

        self.select_image_btn = QPushButton("选择图片")
        self.select_image_btn.clicked.connect(self._select_image)

        self.save_image_btn = QPushButton("保存图片")
        self.save_image_btn.clicked.connect(self._save_image)
        self.save_image_btn.setEnabled(False)

        image_preview_layout.addWidget(image_preview_label)
        image_preview_layout.addWidget(self.image_label)
        image_preview_layout.addWidget(self.select_image_btn)
        image_preview_layout.addWidget(self.save_image_btn)
        # 最大化时把多余空间压到底部，左侧控件保持顶部对齐，下方留白
        image_preview_layout.addStretch(1)

        # 中间按钮组
        image_button_group = QWidget()
        image_button_group.setFixedHeight(MID_BUTTON_GROUP_H)
        image_button_layout = QVBoxLayout(image_button_group)
        image_button_layout.setSpacing(10)

        self.image_to_base64_btn = QPushButton("图片转BASE64→")
        self.image_to_base64_btn.clicked.connect(self._image_to_base64)

        self.image_to_clear_btn = QPushButton("←清理→")
        self.image_to_clear_btn.clicked.connect(self._image_to_clear)

        self.base64_to_image_btn = QPushButton("BASE64转图片←")
        self.base64_to_image_btn.clicked.connect(self._base64_to_image)

        image_button_layout.addWidget(self.image_to_base64_btn)
        image_button_layout.addWidget(self.image_to_clear_btn)
        image_button_layout.addWidget(self.base64_to_image_btn)

        # 右侧BASE64文本区域
        base64_text_group = QWidget()
        base64_text_layout = QVBoxLayout(base64_text_group)
        base64_text_label = QLabel("BASE64编码")

        self.image_base64_output = QTextEdit()
        self.image_base64_output.setPlaceholderText(
            "图片的BASE64编码将显示在这里，也可粘贴内容后点击解码...")
        self.image_base64_output.setMinimumHeight(260)

        base64_text_layout.addWidget(base64_text_label)
        base64_text_layout.addWidget(self.image_base64_output)

        main_layout.addWidget(image_preview_group)
        # 顶部对齐，避免按钮组在剩余空间里垂直居中/被拉伸
        main_layout.addWidget(image_button_group,
                              alignment=Qt.AlignmentFlag.AlignTop)
        main_layout.addWidget(base64_text_group)

    def _select_image(self):
        """选择图片文件"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.bmp *.gif)"
        )
        if file_path:
            self.selected_image_path = file_path
            pixmap = QPixmap(file_path)
            pixmap = pixmap.scaled(PREVIEW_W, PREVIEW_H,
                                   Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            self.image_label.setPixmap(pixmap)

    def _image_to_base64(self):
        """图片转BASE64"""
        if not self.selected_image_path:
            self.image_base64_output.setPlainText("请先选择图片")
            return

        try:
            with open(self.selected_image_path, 'rb') as f:
                base64_str = base64.b64encode(f.read()).decode('utf-8')
                self.image_base64_output.setPlainText(base64_str)
        except Exception as e:
            self.image_base64_output.setPlainText(f"转换错误: {str(e)}")

    def _image_to_clear(self):
        """清理BASE64编码"""
        self.image_base64_output.setPlainText("")
        self.image_label.setText("选择或者预览图片效果")
        self.save_image_btn.setEnabled(False)

    def _base64_to_image(self):
        """BASE64转图片：把右侧BASE64文本解码显示到左侧图片预览"""
        base64_str = self.image_base64_output.toPlainText().strip()
        if not base64_str:
            self.image_label.setText("请输入BASE64编码")
            return

        try:
            # 移除可能存在的data:image前缀
            if ',' in base64_str:
                base64_str = base64_str.split(',')[1]

            image_data = base64.b64decode(base64_str)
            pixmap = QPixmap()
            pixmap.loadFromData(image_data)

            if pixmap.isNull():
                self.image_label.setText("无效的图片数据")
                self.save_image_btn.setEnabled(False)
                return

            self.decoded_image_pixmap = pixmap
            scaled_pixmap = pixmap.scaled(PREVIEW_W, PREVIEW_H,
                                          Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation)
            self.image_label.setPixmap(scaled_pixmap)
            self.save_image_btn.setEnabled(True)
        except Exception as e:
            self.image_label.setText(f"解码错误: {str(e)}")
            self.save_image_btn.setEnabled(False)

    def _save_image(self):
        """保存解码后的图片"""
        if not self.decoded_image_pixmap:
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "保存图片",
            "",
            "PNG图片 (*.png);;JPG图片 (*.jpg);;BMP图片 (*.bmp)"
        )
        if file_path:
            # 确保文件扩展名正确
            if not file_path.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp')):
                file_path += '.png'

            self.decoded_image_pixmap.save(file_path)
