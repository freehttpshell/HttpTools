#!/usr/bin/env python3
# -*- coding:utf-8 -*-
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel
)
from PySide6.QtGui import QIcon, QGuiApplication


class ToolTextCompareWindow(QMainWindow):
    """数据对比：数据1 / 数据2 各贴一组数据，结果写进结果集。

    三种集合运算（一行算一条数据，**整行完全相等**判定）：
    * 「相同数据」= 两个框里**都有**的行（交集）；
    * 「不同数据」= 只出现在其中一个框里的行（对称差：数据1 独有在前、数据2 独有在后）；
    * 「合并去重」= 两个框的数据**取并集**。
    三种结果**一律保序去重**（数据1 / 数据2 自身的重复行不会让结果出现多份）。

    判定口径：**大小写敏感、行首行尾空格算内容的一部分、空行也算一条数据** ——
    对比是"判等"不是"换位置"，字面口径最稳，不会把看着不一样的两行判成同一条。
    前两个框永远不被改动，可以反复点，每次都从两框原文重算不叠加。

    「结果升序 / 结果降序」是针对**结果集自身**的排序，和上面三个按钮互不影响：
    直接读结果集 → 按行排序 → 写回结果集，反复点也不会叠加（排序是幂等的）。
    排序口径与「文本排序」工具保持一致：忽略大小写比较（`abc` 与 `ABC` 同级，
    完全同级时才按原文再比一次以保证结果稳定），输出仍是原始整行内容、一个字符都不改；
    降序 = 升序结果整体倒过来。
    """

    def __init__(self):
        super().__init__()
        self.setWindowTitle("二列数据对比")
        self.setGeometry(200, 200, 1000, 620)

        self._init_ui()
        self._center_on_screen()
        self.statusBar().showMessage(
            "请在「数据1」「数据2」里各贴一组数据，再点「相同数据」「不同数据」或「合并去重」"
            "（按行处理，大小写敏感，结果自动去重；结果集可再点升序/降序排序）"
        )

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

        # 数据1（第一组数据）
        group_a = QWidget()
        layout_a = QVBoxLayout(group_a)
        label_a = QLabel("数据1")
        self.compare_input_a = QTextEdit()
        self.compare_input_a.setPlaceholderText(
            "第一组数据，每行一条，例如：\nbanana\napple\ncherry"
        )
        self.compare_input_a.setMinimumHeight(400)
        layout_a.addWidget(label_a)
        layout_a.addWidget(self.compare_input_a)

        # 数据2（第二组数据）
        group_b = QWidget()
        layout_b = QVBoxLayout(group_b)
        label_b = QLabel("数据2")
        self.compare_input_b = QTextEdit()
        self.compare_input_b.setPlaceholderText(
            "第二组数据，每行一条，例如：\napple\ncherry\ndurian"
        )
        self.compare_input_b.setMinimumHeight(400)
        layout_b.addWidget(label_b)
        layout_b.addWidget(self.compare_input_b)

        # 中间按钮组
        button_group = QWidget()
        button_layout = QVBoxLayout(button_group)
        button_layout.setSpacing(10)

        self.same_btn = QPushButton("相同数据")
        self.same_btn.clicked.connect(self._compare_same)

        self.diff_btn = QPushButton("不同数据")
        self.diff_btn.clicked.connect(self._compare_diff)

        self.merge_btn = QPushButton("合并去重")
        self.merge_btn.clicked.connect(self._merge)

        self.ascending_btn = QPushButton("结果升序")
        self.ascending_btn.clicked.connect(self._sort_ascending)

        self.descending_btn = QPushButton("结果降序")
        self.descending_btn.clicked.connect(self._sort_descending)

        self.clear_btn = QPushButton("清理数据")
        self.clear_btn.clicked.connect(self._clear_all)

        button_layout.addWidget(self.same_btn)
        button_layout.addWidget(self.diff_btn)
        button_layout.addWidget(self.merge_btn)
        button_layout.addWidget(self.ascending_btn)
        button_layout.addWidget(self.descending_btn)
        button_layout.addWidget(self.clear_btn)

        # 结果集
        group_out = QWidget()
        layout_out = QVBoxLayout(group_out)
        label_out = QLabel("结果集")
        self.compare_output = QTextEdit()
        self.compare_output.setPlaceholderText("对比结果将显示在这里...")
        self.compare_output.setReadOnly(True)
        self.compare_output.setMinimumHeight(400)
        layout_out.addWidget(label_out)
        layout_out.addWidget(self.compare_output)

        main_layout.addWidget(group_a)
        main_layout.addWidget(group_b)
        main_layout.addWidget(button_group)
        main_layout.addWidget(group_out)

    # ------------------------------------------------------------------ 集合运算

    def _pick_lines(self, need_both=True):
        """读前两个框 → 返回 (数据1 的行列表, 数据2 的行列表, 提示文案)。

        need_both=True：两个框都必须有内容（对比 / 求交集、求差集）；
        need_both=False：只要有一个框有内容就行（求并集）。
        返回的提示文案为 None 表示可以继续。
        """
        lines_a = self.compare_input_a.toPlainText().splitlines()
        lines_b = self.compare_input_b.toPlainText().splitlines()
        if need_both:
            if not lines_a and not lines_b:
                return None, None, "请先在「数据1」「数据2」中输入需要对比的内容"
            if not lines_a:
                return None, None, "请先在「数据1」中输入需要对比的内容"
            if not lines_b:
                return None, None, "请先在「数据2」中输入需要对比的内容"
        elif not lines_a and not lines_b:
            return None, None, "请先在「数据1」或「数据2」中输入需要合并的内容"
        return lines_a, lines_b, None

    @staticmethod
    def _dedupe_keep_order(lines):
        """保序去重：同一条数据只留第一次出现的那份。"""
        seen = set()
        unique = []
        for line in lines:
            if line in seen:
                continue
            seen.add(line)
            unique.append(line)
        return unique

    def _write_result(self, picked, label, lines_a, lines_b):
        """结果保序去重后写结果集，并在状态栏回显行数。"""
        result = self._dedupe_keep_order(picked)
        self.compare_output.setPlainText("\n".join(result))
        self.statusBar().showMessage(
            "%s完成：数据1 共 %d 行、数据2 共 %d 行 → 结果集 %d 行（已去重）"
            % (label, len(lines_a), len(lines_b), len(result))
        )

    def _run_compare(self, same):
        """same=True 取相同数据（交集），False 取不同数据（对称差）。"""
        lines_a, lines_b, hint = self._pick_lines(need_both=True)
        if hint:
            self.statusBar().showMessage(hint)
            return
        set_a = set(lines_a)
        set_b = set(lines_b)
        if same:
            # 两个框都有的行，按数据1 的出现顺序排
            picked = [line for line in lines_a if line in set_b]
            label = "相同数据对比"
        else:
            # 只在一侧出现的行：先列数据1 独有（按 1 的顺序），再接数据2 独有（按 2 的顺序）
            picked = ([line for line in lines_a if line not in set_b]
                      + [line for line in lines_b if line not in set_a])
            label = "不同数据对比"
        self._write_result(picked, label, lines_a, lines_b)

    def _compare_same(self):
        """相同数据：两个框里都有的内容（交集，去重）。"""
        self._run_compare(same=True)

    def _compare_diff(self):
        """不同数据：只出现在其中一个框里的内容（去重）。"""
        self._run_compare(same=False)

    def _merge(self):
        """合并去重：两个框取并集，保序去重（数据1 原有内容在前，数据2 新增的接在后）。"""
        lines_a, lines_b, hint = self._pick_lines(need_both=False)
        if hint:
            self.statusBar().showMessage(hint)
            return
        self._write_result(list(lines_a) + list(lines_b), "合并去重", lines_a, lines_b)

    # ------------------------------------------------------------------ 结果集排序

    def _result_lines(self):
        """读结果集当前内容（按行）；空的时候返回 None。"""
        lines = self.compare_output.toPlainText().splitlines()
        return lines or None

    def _sort_result(self, reverse, label):
        """对结果集自身按行排序，写回结果集。

        排序口径与「文本排序」工具一致：忽略大小写比较（同级时按原文再比一次保证稳定），
        输出仍是原始整行；降序 = 升序结果整体倒过来。
        """
        lines = self._result_lines()
        if lines is None:
            self.statusBar().showMessage(
                "结果集里还没有数据，请先点「相同数据」「不同数据」或「合并去重」"
            )
            return
        ordered = sorted(lines, key=lambda line: (line.lower(), line))
        if reverse:
            ordered.reverse()
        self.compare_output.setPlainText("\n".join(ordered))
        self.statusBar().showMessage(
            "结果集%s排序完成，共 %d 行数据" % (label, len(ordered))
        )

    def _sort_ascending(self):
        """结果升序：对结果集当前内容按行升序。"""
        self._sort_result(reverse=False, label="升序")

    def _sort_descending(self):
        """结果降序：对结果集当前内容按行降序。"""
        self._sort_result(reverse=True, label="降序")

    def _clear_all(self):
        """清空三个文本框。"""
        self.compare_input_a.clear()
        self.compare_input_b.clear()
        self.compare_output.clear()
        self.statusBar().showMessage("已清除所有内容（数据1、数据2、结果集）")
