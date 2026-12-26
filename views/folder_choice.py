#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""「保存到哪个目录」的选择弹窗。

新建请求有两种入口：

1. **能确定目录的**（左栏右键「新建请求」/「新建请求到同目录」/
   「创建副本」/空白处新建）—— 直接落库到对应目录，不弹这个窗；
2. **没有目录上下文的**（工具栏「新建请求」、标签条「+」、标签页
   右键「复制请求」）—— 只在标签页里开一个**未保存**的请求，保存
   那一刻才弹这个窗让用户挑目录，默认选中根目录。

主题：本对话框是主窗口的子窗口，QSS 从主窗口级联下来，不用自己刷。
"""

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from models import repo
from utils import theme
from utils.icon_util import get_icon

ROOT_LABEL = "根目录（顶级）"

# 弹窗是临时顶层窗口，主窗口那套 QSS 级联下来后「选中」是极浅灰底
# （给左侧树定的 #F5F7FA），在这个小窗里几乎看不出选中了哪一行。
# 用 ID 选择器单独覆盖：明显蓝底 + 加粗、圆角行、悬停反馈。
# 颜色全部取自主题调色板，交给 repaint_qss 换算到深色/夜间档。
CHOICE_TREE_QSS = """
#folderChoiceTree {
    background:#FFFFFF;
    border:1px solid #E3E8EF;
    border-radius:6px;
    padding:6px 4px;
    outline:0;
}
#folderChoiceTree::item {
    padding:7px 8px;
    margin:1px 2px;
    border-radius:5px;
}
#folderChoiceTree::item:hover:!selected { background:#EDF1F8; }
/* 显式列全 selected 组合：悬停/失焦时保持选中色不被覆盖，
   也不能加 :inactive（Qt 6 会让整棵树都染成选中色）。 */
#folderChoiceTree::item:selected,
#folderChoiceTree::item:selected:hover,
#folderChoiceTree::item:selected:active,
#folderChoiceTree::item:selected:!hover {
    background:#D6E4FF;
    color:#1F2430;
    font-weight:bold;
}
#folderChoiceTree::branch { background:#FFFFFF; }
#folderChoiceHint { color:#5A6478; padding:0 2px 2px 2px; }
"""


class FolderChoiceDialog(QDialog):
    """列出全部目录（树形，根目录在顶端），默认选中根目录。"""

    def __init__(self, parent=None, title="选择保存目录", hint=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(400, 460)
        self.setStyleSheet(theme.repaint_qss(CHOICE_TREE_QSS))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(10)

        if hint:
            tip = QLabel(hint)
            tip.setObjectName("folderChoiceHint")
            tip.setWordWrap(True)
            lay.addWidget(tip)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setObjectName("folderChoiceTree")
        lay.addWidget(self.tree, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Cancel)
        # 「新建目录」：和工具栏同名按钮同一套交互（ask_text 输入名字）。
        # ActionRole 按钮点击不会触发 accepted/rejected，只走 clicked，
        # 因此不会误把弹窗确定掉；它排在按钮行左侧。
        self.new_folder_btn = QPushButton("新建目录")
        self.new_folder_btn.setIcon(get_icon("folder_add", 16))
        self.buttons.addButton(
            self.new_folder_btn, QDialogButtonBox.ButtonRole.ActionRole)
        self.new_folder_btn.clicked.connect(self._new_folder)
        # 没加载 Qt 中文翻译，标准按钮默认是英文 OK / Cancel，改成中文
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        self.buttons.button(
            QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self._fill()
        # 双击某个目录 = 直接确定（少点一次「确定」）
        self.tree.itemDoubleClicked.connect(lambda *_: self.accept())

    # ------------------------------------------------------------ 内部

    def _fill(self):
        # 先清空：新建目录后要重填整棵树，不清会重复添加同名节点
        self.tree.clear()
        self._root_item = self._folder_item(ROOT_LABEL, repo.ROOT)
        self.tree.addTopLevelItem(self._root_item)
        self._add_children(self._root_item, repo.ROOT)
        self.tree.expandAll()
        self.tree.setCurrentItem(self._root_item)

    @staticmethod
    def _folder_item(name, folder_id):
        """和左侧列表页一样带目录图标，行高放大一点更好点。"""
        item = QTreeWidgetItem([name])
        item.setIcon(0, get_icon("folder", 16))
        item.setSizeHint(0, QSize(0, 32))
        item.setData(0, Qt.ItemDataRole.UserRole, folder_id)
        return item

    def _add_children(self, parent_item, folder_id):
        sub, _ = repo.folder_children(folder_id)
        for f in sub:
            item = self._folder_item(f["FolderName"], f["PkId"])
            item.setToolTip(0, "目录 · %s" % f["FolderName"])
            parent_item.addChild(item)
            self._add_children(item, f["PkId"])

    def _new_folder(self):
        """在当前选中目录下新建子目录 —— 和工具栏「新建目录」交互一致。

        默认选中根目录时就是建在根下；点确定后请求会存到这个新目录。
        """
        from utils.confirm import ask_text
        parent_id = self.selected_folder_id()
        name, ok = ask_text(self, "新建目录", "目录名称：",
                            text="新建目录", ok_text="创建")
        if not ok or not name.strip():
            return
        fid = repo.add_folder(name.strip(), parent_id)
        # 重填整棵树并选中刚建的目录，省得用户再自己找
        self._fill()
        item = self._find_folder_item(fid)
        if item is not None:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)

    def _find_folder_item(self, folder_id):
        """按目录 id 递归找树节点；找不到返回 None。"""
        if folder_id == repo.ROOT:
            return self._root_item

        def walk(item):
            for i in range(item.childCount()):
                child = item.child(i)
                val = child.data(0, Qt.ItemDataRole.UserRole)
                if val is not None and int(val) == folder_id:
                    return child
                found = walk(child)
                if found is not None:
                    return found
            return None

        return walk(self._root_item)

    # ------------------------------------------------------------ 对外

    def selected_folder_id(self):
        """当前选中的目录 id；没选中（理论上不会）时回落到根目录。"""
        item = self.tree.currentItem()
        if item is None:
            return repo.ROOT
        val = item.data(0, Qt.ItemDataRole.UserRole)
        return repo.ROOT if val is None else int(val)


def choose_folder(parent=None, title="选择保存目录", hint=""):
    """弹目录选择窗。返回目录 id；用户取消返回 None。"""
    dlg = FolderChoiceDialog(parent, title, hint)
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return dlg.selected_folder_id()
    return None
