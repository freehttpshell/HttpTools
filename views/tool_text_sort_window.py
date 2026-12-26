#!/usr/bin/env python3
# -*- coding:utf-8 -*-
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel
)
from PySide6.QtGui import QIcon, QGuiApplication


class ToolTextSortWindow(QMainWindow):
    """文本排序 / 去重：左边「原始数据」，右边「结果数据」，中间五个按钮。

    排序口径（照用户要求"每行当成一个整体、按内容排"，手感对齐 Excel 里一列数据）：
    * 按行拆分，**每一行算一条数据**，整行参与比较，不是逐字符排；
    * 比较时忽略大小写（`abc` 和 `ABC` 视为同级），大小写完全相同才退回按原文比较，
      结果稳定；**输出仍然是原始整行内容**，一个字符都不改；
    * 降序 = 升序结果整体倒过来（用户明确要求"和升序相反"）；
    * 空行也算一条数据（排在最前），不删不改。

    去重口径（「去重升序 / 去重降序」= 先去重再按上面同一套规则排序）：
    * **按整行做完全相等比较**（大小写敏感、行首行尾空格也算内容的一部分）；
    * 空行同样参与去重：多个重复空行只留一条；
    * 任何操作都只读左侧原文写右侧，左侧永远不动。
    """

    def __init__(self):
        super().__init__()
        self.setWindowTitle("一列数据排序")
        self.setGeometry(200, 200, 800, 500)

        self._init_ui()
        self._center_on_screen()
        self.statusBar().showMessage(
            "请输入原始数据，再点「升序排序」「降序排序」"
            "「去重升序」「去重降序」（按行处理，左侧数据不会被改动）"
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

        # 左边：原始数据
        left_group = QWidget()
        left_layout = QVBoxLayout(left_group)
        left_label = QLabel("原始数据")
        self.sort_input = QTextEdit()
        self.sort_input.setPlaceholderText(
            "每行一条数据，例如：\nbanana\napple\ncherry\nApple"
        )
        self.sort_input.setMinimumHeight(400)
        left_layout.addWidget(left_label)
        left_layout.addWidget(self.sort_input)

        # 中间按钮组
        button_group = QWidget()
        button_layout = QVBoxLayout(button_group)
        button_layout.setSpacing(10)

        self.ascending_btn = QPushButton("升序排序")
        self.ascending_btn.clicked.connect(self._sort_ascending)

        self.descending_btn = QPushButton("降序排序")
        self.descending_btn.clicked.connect(self._sort_descending)

        self.dedupe_asc_btn = QPushButton("去重升序")
        self.dedupe_asc_btn.clicked.connect(self._dedupe_ascending)

        self.dedupe_desc_btn = QPushButton("去重降序")
        self.dedupe_desc_btn.clicked.connect(self._dedupe_descending)

        self.clear_btn = QPushButton("清理内容")
        self.clear_btn.clicked.connect(self._clear_all)

        button_layout.addWidget(self.ascending_btn)
        button_layout.addWidget(self.descending_btn)
        button_layout.addWidget(self.dedupe_asc_btn)
        button_layout.addWidget(self.dedupe_desc_btn)
        button_layout.addWidget(self.clear_btn)

        # 右边：结果数据
        right_group = QWidget()
        right_layout = QVBoxLayout(right_group)
        right_label = QLabel("结果数据")
        self.sort_output = QTextEdit()
        self.sort_output.setPlaceholderText("处理结果将显示在这里...")
        self.sort_output.setReadOnly(True)
        self.sort_output.setMinimumHeight(400)
        right_layout.addWidget(right_label)
        right_layout.addWidget(self.sort_output)

        main_layout.addWidget(left_group)
        main_layout.addWidget(button_group)
        main_layout.addWidget(right_group)

    def _sorted_lines(self, reverse=False):
        """读左侧内容 → 按行排序；返回 (排序后的行列表, 总行数)。

        左侧没内容时返回 (None, 0)，由调用方决定提示什么。
        """
        text = self.sort_input.toPlainText()
        # splitlines() 会吃掉末尾换行带来的那条空行，也不会把最后一行算重，
        # 所以"总行数"就是用户眼里实实在在的数据条数
        lines = text.splitlines()
        if not lines:
            return None, 0
        # 忽略大小写比较（Excel 那种"按内容"排序的手感），同级时按原文再比一次，
        # 保证结果稳定、可复现
        ordered = sorted(lines, key=lambda line: (line.lower(), line))
        if reverse:
            # 降序就是升序的反序（用户要求"和升序相反"）
            ordered.reverse()
        return ordered, len(lines)

    def _apply(self, reverse, label):
        ordered, count = self._sorted_lines(reverse=reverse)
        if ordered is None:
            self.statusBar().showMessage("请先在左边输入需要排序的内容")
            return
        self.sort_output.setPlainText("\n".join(ordered))
        self.statusBar().showMessage("%s排序完成，共 %d 行数据" % (label, count))

    def _sort_ascending(self):
        """升序：每行作为一条数据，按内容从小到大。"""
        self._apply(reverse=False, label="升序")

    def _sort_descending(self):
        """降序：升序结果整体倒过来。"""
        self._apply(reverse=True, label="降序")

    def _dedupe_sorted(self, reverse, label):
        """去重 + 排序：先整行完全相等去重（保留首次出现），再按内容排序。

        去重口径与原来一致（大小写敏感、行首行尾空格也算内容）；
        排序口径与升/降序按钮一致（忽略大小写，同级按原文，稳定）。
        """
        text = self.sort_input.toPlainText()
        lines = text.splitlines()
        if not lines:
            self.statusBar().showMessage("请先在左边输入需要去重的内容")
            return
        seen = set()
        unique = []
        for line in lines:
            if line in seen:
                continue
            seen.add(line)
            unique.append(line)
        removed = len(lines) - len(unique)
        # 去重后重新排序（与升/降序按钮同一比较规则）
        unique.sort(key=lambda line: (line.lower(), line))
        if reverse:
            unique.reverse()
        self.sort_output.setPlainText("\n".join(unique))
        if removed:
            self.statusBar().showMessage(
                "%s完成：共 %d 行 → 去重后 %d 行（删除 %d 行重复）"
                % (label, len(lines), len(unique), removed)
            )
        else:
            self.statusBar().showMessage(
                "%s完成：共 %d 行，没有重复行" % (label, len(lines))
            )

    def _dedupe_ascending(self):
        """去重升序：先去重，再按内容从小到大。"""
        self._dedupe_sorted(reverse=False, label="去重升序")

    def _dedupe_descending(self):
        """去重降序：先去重，再按内容从大到小。"""
        self._dedupe_sorted(reverse=True, label="去重降序")

    def _clear_all(self):
        """清空左侧原文与右侧结果。"""
        self.sort_input.clear()
        self.sort_output.clear()
        self.statusBar().showMessage("已清除所有内容（左右两侧）")
