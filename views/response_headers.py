#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""响应区「响应头」页。

原来是一整块 `QPlainTextEdit` 贴文本，长 cookie 一折行就串味儿，也没法
一眼看出哪些头是关键信息。这里改成：

* 顶部一条信息栏 —— 状态码（按 2xx/3xx/4xx/5xx 上色）+ Content-Type + 条数；
* 中间两列表格 —— Key 定宽灰蓝、Value 撑满并自动折行，斑马纹 + hover；
* 右上角过滤框和「复制全部」——头多的时候（set-cookie 一大把）能快速定位；
* 双击任意一行复制该行 `Key: Value`，不用手动框选。

为什么用 QTableWidget 而不是像「请求信息」那样堆卡片：响应头是同一类
数据的高密度列表，表格能对齐、能整行选中、能过滤，比卡片更省眼睛。
"""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from utils import theme
from utils.icon_util import get_icon
from utils.status_color import status_color as _status_color
# _fmt_elapsed 原来定义在这里，Body 顶部信息条也要显示耗时后挪到
# response_body 共用（反方向 import 会循环）
from views.response_body import _mono, _fmt_elapsed


def _shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


class ResponseHeadersView(QWidget):
    """响应概览：状态 / 耗时 / 大小 + 可过滤的响应头表格。

    原来「状态」是独立一页，只有一个状态码和几行元信息，翻来翻去很冗余。
    现在把那些信息压到页面顶部的一条信息栏里，底下就是响应头本身。
    """

    KEY_WIDTH = 210

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []          # [(key, value), ...]，保持服务器返回顺序
        self._tip_timer = None
        self._elapsed_ms = 0.0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------------------------------------------------------- 信息栏
        bar = QWidget()
        bar.setObjectName("respHeadBar")
        bar.setStyleSheet(
            "QWidget#respHeadBar{background:#FFFFFF;"
            "border-bottom:1px solid #E3E8EF;}")
        bar_lay = QVBoxLayout(bar)
        bar_lay.setContentsMargins(0, 0, 0, 0)
        bar_lay.setSpacing(0)

        row = QWidget()
        row.setStyleSheet("background:transparent;")
        bl = QHBoxLayout(row)
        bl.setContentsMargins(10, 5, 10, 5)
        bl.setSpacing(8)

        self.dot_label = QLabel("●")
        df = self.dot_label.font()
        df.setPointSize(11)
        self.dot_label.setFont(df)
        self.dot_label.setStyleSheet("color:#B4BCC8;background:transparent;")
        bl.addWidget(self.dot_label)

        self.status_label = QLabel("尚未发送请求")
        sf = self.status_label.font()
        sf.setBold(True)
        sf.setPointSize(10)
        self.status_label.setFont(sf)
        self.status_label.setStyleSheet("color:#3A4557;background:transparent;")
        bl.addWidget(self.status_label)

        # 耗时：最重要的性能指标，单独用等宽字重体，一眼能扫到
        self.time_label = QLabel("")
        self.time_label.setFont(_mono(10))
        self.time_label.setStyleSheet(
            "color:#3A4557;background:transparent;font-weight:bold;")
        bl.addWidget(self.time_label)

        self.size_label = QLabel("")
        self.size_label.setStyleSheet(
            "color:#7C8DA6;background:transparent;font-size:12px;")
        bl.addWidget(self.size_label)

        self.meta_label = QLabel("")      # Content-Type
        self.meta_label.setStyleSheet(
            "color:#7C8DA6;background:transparent;font-size:12px;")
        bl.addWidget(self.meta_label)

        self.final_label = QLabel("")     # 重定向后的最终地址
        self.final_label.setStyleSheet(
            "color:#98A2B3;background:transparent;font-size:12px;")
        self.final_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        bl.addWidget(self.final_label, 1)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("过滤响应头…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(170)
        self.filter_edit.setStyleSheet(
            "QLineEdit{border:1px solid #D8DEE7;border-radius:4px;"
            "padding:3px 8px;background:#FFFFFF;color:#1F2430;font-size:12px;}"
            "QLineEdit:focus{border-color:#5B8DEF;}")
        self.filter_edit.textChanged.connect(self._apply_filter)
        bl.addWidget(self.filter_edit)

        self.copy_btn = QPushButton("复制全部")
        self.copy_btn.setIcon(get_icon("copy", 13))
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setStyleSheet(
            "QPushButton{border:1px solid #D8DEE7;border-radius:4px;"
            "padding:3px 10px;background:#FFFFFF;color:#3A4557;font-size:12px;}"
            "QPushButton:hover{background:#F3F6FB;border-color:#5B8DEF;}"
            "QPushButton:disabled{color:#B4BCC8;border-color:#E7EBF1;}")
        self.copy_btn.clicked.connect(self._copy_all)
        self.copy_btn.setEnabled(False)
        bl.addWidget(self.copy_btn)

        bar_lay.addWidget(row)

        # 耗时条：2px 细线正好当个不抢眼的可视化计时器（1s 满分）
        self.time_track = QFrame()
        self.time_track.setFixedHeight(2)
        self.time_track.setStyleSheet(
            "QFrame{background:#EDF1F6;border:none;}")
        self.time_fill = QFrame(self.time_track)
        self.time_fill.setStyleSheet(
            "QFrame{background:#8FB9A0;border:none;}")
        self.time_fill.setGeometry(0, 0, 0, 2)
        bar_lay.addWidget(self.time_track)

        root.addWidget(bar)

        # ---------------------------------------------------------- 表格
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Key", "Value"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setFont(_mono(9))
        self.table.setStyleSheet(
            "QTableWidget{background:#FFFFFF;alternate-background-color:#FAFBFE;"
            "border:none;gridline-color:transparent;"
            "selection-background-color:#EAF1FE;selection-color:#1F2430;}"
            "QTableWidget::item{padding:5px 8px;border:none;}"
            "QTableWidget::item:hover{background:#F5F8FE;}"
            "QTableWidget::item:selected{background:#EAF1FE;color:#1F2430;}"
            "QHeaderView::section{background:#F5F7FB;color:#6B7C93;"
            "border:none;border-bottom:1px solid #E3E8EF;"
            "border-right:1px solid #EEF2F7;padding:5px 8px;"
            "font-weight:bold;font-size:12px;}")

        head = self.table.horizontalHeader()
        head.setHighlightSections(False)
        head.setFixedHeight(30)
        head.setSectionResizeMode(0, QHeaderView.Interactive)
        head.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, self.KEY_WIDTH)
        self.table.cellDoubleClicked.connect(self._copy_row)

        self.empty_label = QLabel("尚未发送请求")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setContentsMargins(24, 0, 24, 0)
        self.empty_label.setStyleSheet("color:#98A2B3;background:#FFFFFF;")

        root.addWidget(self.table, 1)
        root.addWidget(self.empty_label, 1)
        self.table.setVisible(False)

    # ------------------------------------------------------------ 状态

    def _set_status(self, text, color):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(
            "color:%s;background:transparent;" % color)
        self.dot_label.setStyleSheet(
            "color:%s;background:transparent;" % color)

    def _reset_detail(self):
        """把耗时 / 大小 / Content-Type / 最终地址清空。"""
        self._elapsed_ms = 0.0
        self.time_label.setText("")
        self.time_label.setVisible(False)
        self.size_label.setText("")
        self.size_label.setVisible(False)
        self.meta_label.setText("")
        self.meta_label.setVisible(False)
        self.final_label.setText("")
        self.final_label.setVisible(False)
        QTimer.singleShot(0, self._update_time_bar)

    def _show_only_empty(self, text):
        """只显示一块提示文案，表格收起来。"""
        self._rows = []
        self.table.setRowCount(0)
        self.table.setVisible(False)
        self.empty_label.setText(text)
        self.empty_label.setVisible(True)
        self.filter_edit.setText("")
        self.copy_btn.setEnabled(False)

    def show_pending(self, method, url):
        self._set_status("请求中…", "#5B8DEF")
        self._reset_detail()
        self._show_only_empty("正在发送 %s %s\n\n等待响应…"
                              % (method, _shorten(url, 120)))

    def show_cancelled(self):
        self._set_status("已停止", "#98A2B3")
        self._reset_detail()
        self._show_only_empty("请求已被手动停止。")

    def show_error(self, message):
        self._set_status("请求失败", "#D64545")
        self._reset_detail()
        self._show_only_empty(message or "请求失败")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_time_bar()

    def _update_time_bar(self):
        width = max(0, self.time_track.width())
        ratio = min(self._elapsed_ms / 1000.0, 1.0)
        self.time_fill.resize(int(width * ratio), 2)

    # ------------------------------------------------------------ 填充

    def show_result(self, result):
        headers = [(k, v) for k, v in (result.headers or [])
                   if not str(k).startswith("__")]
        self._rows = headers

        code = result.status
        color = _status_color(code)
        if code:
            self._set_status("%d %s" % (code, result.reason or ""), color)
        else:
            self._set_status("无响应内容", "#7C8DA6")

        # 耗时 / 大小 / 类型：原来在「状态」页的三行，现在挤进一条信息栏
        self._elapsed_ms = float(result.elapsed or 0)
        self.time_label.setText("耗时 %s" % _fmt_elapsed(self._elapsed_ms))
        self.time_label.setVisible(True)
        self.size_label.setText("· %s" % result.size_text())
        self.size_label.setVisible(True)

        ctype = result.raw_content_type()
        self.meta_label.setText("· %s" % ctype if ctype else "")
        self.meta_label.setVisible(bool(ctype))

        # 有重定向时最终地址和请求地址不同，值得单独标一下
        final = result.final_url or ""
        if final and final != (result.request_url or ""):
            self.final_label.setText("→ %s" % _shorten(final, 70))
            self.final_label.setToolTip(final)
            self.final_label.setVisible(True)
        else:
            self.final_label.setText("")
            self.final_label.setVisible(False)

        self.filter_edit.setText("")
        self._fill_table(headers)
        self.empty_label.setVisible(not headers)
        if not headers:
            self.empty_label.setText("该响应没有响应头。")
        self.table.setVisible(bool(headers))
        self.copy_btn.setEnabled(bool(headers))
        QTimer.singleShot(0, self._update_time_bar)

    def _fill_table(self, headers):
        self.table.setRowCount(0)
        self.table.setRowCount(len(headers))
        key_color = theme.color("key_text")
        val_color = theme.color("val_text")
        for r, (k, v) in enumerate(headers):
            ik = QTableWidgetItem(k)
            ik.setForeground(key_color)
            ik.setToolTip(k)
            ik.setFlags(ik.flags() & ~Qt.ItemIsEditable)
            iv = QTableWidgetItem(v)
            iv.setForeground(val_color)
            iv.setToolTip(v)
            iv.setFlags(iv.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 0, ik)
            self.table.setItem(r, 1, iv)
        # 等列宽定下来再算行高，否则折行行高会按旧宽度算
        QTimer.singleShot(0, self._fit_rows)

    def _fit_rows(self):
        self.table.resizeRowsToContents()

    def clear(self):
        self._set_status("尚未发送请求", "#3A4557")
        self._reset_detail()
        self._show_only_empty("尚未发送请求")

    # ------------------------------------------------------------ 过滤

    def _apply_filter(self, text):
        needle = (text or "").strip().lower()
        for r in range(self.table.rowCount()):
            if not needle:
                self.table.setRowHidden(r, False)
                continue
            k = self.table.item(r, 0)
            v = self.table.item(r, 1)
            hay = ((k.text() if k else "") + " " +
                   (v.text() if v else "")).lower()
            self.table.setRowHidden(r, needle not in hay)
        self._fit_rows()

    def visible_rows(self):
        """过滤后仍在显示的行，复制只用这些。"""
        out = []
        for r in range(self.table.rowCount()):
            if self.table.isRowHidden(r):
                continue
            k = self.table.item(r, 0)
            v = self.table.item(r, 1)
            out.append((k.text() if k else "", v.text() if v else ""))
        return out

    # ------------------------------------------------------------ 复制

    def _flash(self, text):
        self.copy_btn.setText(text)
        if self._tip_timer is not None:
            # 复用同一个定时器；旧的只 stop 不 deleteLater 会随点击
            # 次数累积（lan_share 那边踩过同样的坑）
            self._tip_timer.stop()
        else:
            self._tip_timer = QTimer(self)
            self._tip_timer.setSingleShot(True)
            self._tip_timer.timeout.connect(
                lambda: self.copy_btn.setText("复制全部"))
        self._tip_timer.start(1200)

    def _copy_all(self):
        rows = self.visible_rows()
        if not rows:
            return
        QGuiApplication.clipboard().setText(
            "\n".join("%s: %s" % (k, v) for k, v in rows))
        self._flash("已复制")

    def _copy_row(self, row, _column):
        k = self.table.item(row, 0)
        v = self.table.item(row, 1)
        if k is None:
            return
        QGuiApplication.clipboard().setText(
            "%s: %s" % (k.text(), v.text() if v else ""))
        self._flash("已复制该行")
