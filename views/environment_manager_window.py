#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""环境管理窗口：维护环境名称、默认请求地址和环境 Header。

一个环境 = 一个默认请求地址 + 一组 Header。切换环境只影响实际发送，
不改写请求标签页里保存的 URL。发送时的优先级是：

    请求 Header(Cookie) > 环境 Header > 全局 Header(Cookie)

环境 Header 全部启用，没有单独的启用开关（与需求一致）。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QPushButton, QVBoxLayout, QWidget,
)

from models import repo
from utils import confirm
from utils.config_util import AppConfig
from utils.icon_util import get_icon
from views.key_value_table import KeyValueTable

_ENV_QSS = """
QWidget#envRoot { background:#FFFFFF; }
QWidget#envHeader { background:#F7F9FC; border-bottom:1px solid #E3E8EF; }
QLabel#envTitle { color:#1F2430; background:transparent; font-size:12pt; font-weight:bold; }
QLabel#envDesc { color:#5A6478; background:transparent; }
QLabel#envSection { color:#3A4557; background:transparent; font-weight:bold; }
QLabel#envNameBadge {
    background:#EAF1FE; color:#2F6FD0;
    border:1px solid #C9D6EA; border-radius:4px; padding:2px 9px;
}
QLabel#envCount { color:#7C8DA6; background:transparent; }
QWidget#envPanel {
    background:#FFFFFF; border:1px solid #E3E8EF; border-radius:6px;
}
QListWidget#envList {
    background:#FFFFFF; color:#1F2430;
    border:1px solid #E3E8EF; border-radius:6px;
    padding:4px; outline:0;
}
QListWidget#envList::item {
    padding:7px 10px; margin:1px 2px; border-radius:4px; color:#1F2430;
}
QListWidget#envList::item:hover { background:#EDF1F8; }
QListWidget#envList::item:selected {
    background:#D6E4FF; color:#1F2430; font-weight:bold;
}
QLineEdit#envBaseUrl {
    background:#FFFFFF; color:#1F2430;
    border:1px solid #D8DEE7; border-radius:5px; padding:6px 9px;
}
QLineEdit#envBaseUrl:hover { border-color:#C3CEDD; }
QLineEdit#envBaseUrl:focus { border-color:#5B8DEF; }
QPushButton {
    background:#FFFFFF; color:#1F2430;
    border:1px solid #D8DEE7; border-radius:5px; padding:5px 12px;
}
QPushButton:hover { background:#EDF1F8; border-color:#C3CEDD; }
QPushButton:pressed { background:#E8EDF5; }
QPushButton:disabled {
    color:#B4BCC8; background:#F5F7FA; border-color:#E3E8EF;
}
QPushButton#envAddBtn {
    background:#5B8DEF; color:white;
    border:1px solid #4A7FE0; border-radius:5px;
    padding:6px 14px; font-weight:bold;
}
QPushButton#envAddBtn:hover { background:#4A7FE0; }
QPushButton#envAddBtn:pressed { background:#2F6FD0; }
QPushButton#envDeleteBtn:hover {
    background:#FBDDDD; color:#D64545; border-color:#D64545;
}
"""


class EnvironmentManagerWindow(QMainWindow):
    """环境增删改查 + 重命名 + 默认地址 / Header 编辑。"""

    environments_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("环境管理")
        self.resize(840, 560)
        self.setMinimumSize(680, 420)
        self._loading = False

        central = QWidget()
        central.setObjectName("envRoot")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------- 顶部标题条 ----------
        header = QWidget()
        header.setObjectName("envHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(10)
        icon = QLabel()
        icon.setPixmap(get_icon("settings", 20).pixmap(20, 20))
        hl.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)

        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        title = QLabel("环境管理")
        title.setObjectName("envTitle")
        text_box.addWidget(title)
        desc = QLabel("为不同环境分别配置默认请求地址和 Header，切换环境后发送请求自动生效。")
        desc.setObjectName("envDesc")
        text_box.addWidget(desc)
        hl.addLayout(text_box, 1)

        self.add_btn = QPushButton("新建环境")
        self.add_btn.setObjectName("envAddBtn")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.clicked.connect(self.add_environment)
        hl.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(header)

        # ---------- 中部：左侧列表 + 右侧详情 ----------
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 12, 14, 12)
        bl.setSpacing(0)
        main_row = QHBoxLayout()
        main_row.setSpacing(12)

        left = QWidget()
        left.setObjectName("envPanel")
        left.setAttribute(Qt.WA_StyledBackground, True)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.setSpacing(8)
        left_head = QHBoxLayout()
        left_title = QLabel("环境列表")
        left_title.setObjectName("envSection")
        left_head.addWidget(left_title)
        left_head.addStretch(1)
        self.env_count_label = QLabel("共 0 个")
        self.env_count_label.setObjectName("envCount")
        left_head.addWidget(self.env_count_label)
        ll.addLayout(left_head)

        self.env_list = QListWidget()
        self.env_list.setObjectName("envList")
        self.env_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.env_list.customContextMenuRequested.connect(self._show_list_menu)
        self.env_list.currentItemChanged.connect(self._on_env_changed)
        ll.addWidget(self.env_list, 1)

        list_btns = QHBoxLayout()
        list_btns.setSpacing(6)
        self.rename_btn = QPushButton("重命名")
        self.delete_btn = QPushButton("删除环境")
        self.delete_btn.setObjectName("envDeleteBtn")
        for btn in (self.rename_btn, self.delete_btn):
            btn.setCursor(Qt.PointingHandCursor)
            list_btns.addWidget(btn)
        self.rename_btn.clicked.connect(self.rename_environment)
        self.delete_btn.clicked.connect(self.delete_environment)
        ll.addLayout(list_btns)
        main_row.addWidget(left, 0)

        right = QWidget()
        right.setObjectName("envPanel")
        right.setAttribute(Qt.WA_StyledBackground, True)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(10)
        right_head = QHBoxLayout()
        right_title = QLabel("环境详情")
        right_title.setObjectName("envSection")
        right_head.addWidget(right_title)
        right_head.addStretch(1)
        self.name_label = QLabel("")
        self.name_label.setObjectName("envNameBadge")
        right_head.addWidget(self.name_label)
        rl.addLayout(right_head)

        form = QFormLayout()
        # macOS 下 QFormLayout 默认 FieldsStayAtSizeHint / WrapLongRows，
        # 输入框只占 sizeHint 宽、标签列被拉宽，看起来就像「默认请求地址」
        # 和输入框都居中且没铺满。显式固定为与 Windows 一致的布局：
        # 同行、标签居左、输入框自动填满整行。
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFormAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        self.base_url_edit = QLineEdit()
        self.base_url_edit.setObjectName("envBaseUrl")
        self.base_url_edit.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.base_url_edit.setPlaceholderText(
            "例如 http://localhost:8080 或 https://api.example.com")
        form.addRow("默认请求地址", self.base_url_edit)
        rl.addLayout(form)
        self.base_url_edit.textChanged.connect(self._save_current)

        header_title = QLabel("环境 Header（全部启用）")
        header_title.setObjectName("envSection")
        rl.addWidget(header_title)
        self.table = KeyValueTable(
            placeholder_key="Header 名",
            placeholder_value="Header 值",
            placeholder_desc="说明（不发送）",
            with_enable=False,
            with_desc=True,
            headers=("Header 名", "Header 值"),
        )
        self.table.changed.connect(self._save_current)
        rl.addWidget(self.table, 1)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        add_row_btn = QPushButton("添加一行")
        del_row_btn = QPushButton("删除选中行")
        clear_btn = QPushButton("清空")
        add_row_btn.clicked.connect(self.table.add_row)
        del_row_btn.clicked.connect(self.table.remove_current_row)
        clear_btn.clicked.connect(self.table.clear)
        for btn in (add_row_btn, del_row_btn, clear_btn):
            btn.setCursor(Qt.PointingHandCursor)
            tools.addWidget(btn)
        tools.addStretch(1)
        self.count_label = QLabel("共 0 条")
        self.count_label.setObjectName("envCount")
        tools.addWidget(self.count_label)
        rl.addLayout(tools)
        main_row.addWidget(right, 1)
        bl.addLayout(main_row)
        root.addWidget(body, 1)

        self.setCentralWidget(central)
        self.setStyleSheet(_ENV_QSS)
        self._set_detail_enabled(False)
        self._load_list()

    # ------------------------------------------------------------ 列表 / 详情

    def _selected_id(self):
        item = self.env_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _set_detail_enabled(self, enabled):
        self.base_url_edit.setEnabled(enabled)
        self.table.setEnabled(enabled)
        self.name_label.setEnabled(enabled)
        self.rename_btn.setEnabled(enabled)
        self.delete_btn.setEnabled(enabled)

    def _load_list(self, select_id=None):
        prev_loading = self._loading
        self._loading = True
        try:
            envs = repo.list_environments()
            self.env_count_label.setText("共 %d 个" % len(envs))
            self.env_list.clear()
            for env in envs:
                item = QListWidgetItem(env["name"])
                item.setData(Qt.ItemDataRole.UserRole, env["pk"])
                self.env_list.addItem(item)
            target = select_id if select_id is not None else self._selected_id()
            if target is None:
                active = AppConfig.get("active_environment_id") or 0
                target = active if any(e["pk"] == active for e in envs) else None
            if target is not None:
                for i in range(self.env_list.count()):
                    if self.env_list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                        self.env_list.setCurrentRow(i)
                        break
            if self.env_list.currentItem() is None and self.env_list.count():
                self.env_list.setCurrentRow(0)
            self._load_detail()
        finally:
            self._loading = prev_loading

    def _load_detail(self):
        prev_loading = self._loading
        self._loading = True
        try:
            pk = self._selected_id()
            if pk is None:
                self._set_detail_enabled(False)
                self.name_label.setText("")
                self.base_url_edit.blockSignals(True)
                self.base_url_edit.clear()
                self.base_url_edit.blockSignals(False)
                self.table.set_data([])
                self.count_label.setText("共 0 条")
                return
            env = repo.get_environment(pk)
            self._set_detail_enabled(True)
            self.name_label.setText(env["name"] if env else "")
            self.base_url_edit.blockSignals(True)
            try:
                self.base_url_edit.setText(env["base_url"] if env else "")
            finally:
                self.base_url_edit.blockSignals(False)
            self.table.set_data(repo.list_environment_headers(pk))
            self._update_count()
        finally:
            self._loading = prev_loading

    def _on_env_changed(self, current, previous):
        if self._loading:
            return
        # currentItemChanged 发出时 currentItem 已经是新环境，
        # 必须按 previous 的 id 把界面上正在编辑的旧环境数据存回旧环境，
        # 否则会把旧环境的 URL / Header 覆盖到新环境上。
        if previous is not None:
            self._save_environment(previous.data(Qt.ItemDataRole.UserRole))
        self._load_detail()

    def _update_count(self):
        self.count_label.setText("共 %d 条" % len(self.table.data()))

    def _save_environment(self, pk):
        if pk is None or self._loading:
            return
        env = repo.get_environment(pk)
        if env is None:
            return
        base_url = self.base_url_edit.text()
        headers = self.table.data()
        same_url = (env["base_url"] or "") == base_url
        same_headers = repo.list_environment_headers(pk) == headers
        if same_url and same_headers:
            self._update_count()
            return
        try:
            changed = False
            if not same_url:
                changed = bool(repo.update_environment(
                    pk, base_url=base_url))
            if not same_headers:
                repo.save_environment_headers(pk, headers)
                changed = True
            self._update_count()
            if changed:
                self.environments_changed.emit()
        except Exception as exc:
            self.statusBar().showMessage("保存失败：%s" % exc)

    def _save_current(self, *_):
        self._save_environment(self._selected_id())

    # ------------------------------------------------------------ 环境操作

    def add_environment(self):
        name, accepted = confirm.ask_text(
            self, "新建环境", "请输入环境名称：", ok_text="创建")
        if not accepted:
            return
        name = name.strip()
        if not name:
            return
        pk = repo.add_environment(name)
        if not pk:
            confirm.notify(self, "无法创建环境",
                           "环境「%s」已存在，请换一个名称。" % name,
                           icon=confirm.QMessageBox.Icon.Warning)
            return
        self._load_list(select_id=pk)
        self.environments_changed.emit()

    def rename_environment(self):
        pk = self._selected_id()
        if pk is None:
            return
        env = repo.get_environment(pk)
        if env is None:
            return
        name, accepted = confirm.ask_text(
            self, "重命名环境", "请输入新的环境名称：", text=env["name"],
            ok_text="重命名")
        if not accepted:
            return
        name = name.strip()
        if not name or name == env["name"]:
            return
        if not repo.update_environment(pk, name=name):
            confirm.notify(self, "无法重命名",
                           "环境「%s」已存在，请换一个名称。" % name,
                           icon=confirm.QMessageBox.Icon.Warning)
            return
        item = self.env_list.currentItem()
        if item is not None:
            item.setText(name)
        self.environments_changed.emit()

    def delete_environment(self):
        pk = self._selected_id()
        if pk is None:
            return
        env = repo.get_environment(pk)
        if env is None:
            return
        ok, _ = confirm.ask(
            self, "删除环境",
            "确定删除环境「%s」吗？\n它的默认地址和 Header 会一并删除。"
            % env["name"], ok_text="删除")
        if not ok:
            return
        self._loading = True
        try:
            repo.delete_environment(pk)
            if (AppConfig.get("active_environment_id") or 0) == pk:
                AppConfig.set("active_environment_id", 0)
            self.env_list.takeItem(self.env_list.currentRow())
            self._load_list()
        finally:
            self._loading = False
        self.environments_changed.emit()

    def _show_list_menu(self, pos):
        if self.env_list.currentItem() is None:
            return
        menu = QMenu(self)
        menu.addAction("新建环境", self.add_environment)
        menu.addAction("重命名", self.rename_environment)
        menu.addSeparator()
        menu.addAction("删除环境", self.delete_environment)
        menu.exec(self.env_list.viewport().mapToGlobal(pos))

    def closeEvent(self, event):
        self._save_current()
        super().closeEvent(event)
