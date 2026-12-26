#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""历史请求对话框。

数据来自 models/repo 的发送历史（http_history 表，只留最近 500 条）：

- 左侧列表：请求名称 + 发送时间，最新在最上面；
- 右侧详情：单击左边某条，显示那次发出去的完整请求内容
  （方法/URL/Query/Header/Cookie/Body/认证/设置/备注）；
- **单击**只看，**双击** = 关掉本页 + 在根目录开一个未保存的新请求
  （内容原样填进去；用户不保存，下次打开就消失，保存了就是根目录
  的一条新请求）。

主题：本对话框是主窗口的子窗口，QSS 从主窗口级联下来，不用自己刷；
主窗口切主题时整棵树重刷，这里也跟着变。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from models import repo
from utils.icon_util import get_logo_icon


def _kv_rows(rows):
    """参数/头/Cookie 的行数据 -> ['key = value', ...]，未启用的带标注。"""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        k = (r.get("key") or "").strip()
        v = r.get("value") or ""
        if not k:
            continue
        if not r.get("enabled", True):
            out.append("%s = %s   （未启用）" % (k, v))
        else:
            out.append("%s = %s" % (k, v))
    return out


def _body_lines(fields):
    """Body 段：表单类把行数据拆成 key = value，其它原样展示。"""
    btype = fields.get("body_type") or "none"
    if btype == "none":
        return []
    content = fields.get("body_content") or ""
    if btype in ("form-data", "urlencode"):
        import json
        try:
            rows = json.loads(content)
        except ValueError:
            rows = None
        if isinstance(rows, list):
            lines = _kv_rows(rows)
            return ["── Body（%s）──" % btype] + (lines or ["（空）"])
    lines = ["── Body（%s）──" % btype]
    lines.extend((content or "（空）").splitlines() or ["（空）"])
    return lines


def format_detail(fields, run_time=""):
    """一条历史 -> 右侧详情的纯文本。独立成函数方便单测。"""
    fields = fields or {}
    lines = [
        "%s  %s" % ((fields.get("method") or "GET").upper(),
                    fields.get("url") or ""),
        "名称：%s" % (fields.get("name") or "未命名请求"),
    ]
    if run_time:
        lines.append("时间：%s" % run_time)

    def section(title, rows):
        body = _kv_rows(rows)
        if body:
            lines.extend(["", "── %s ──" % title] + body)

    section("Query 参数", fields.get("query_params"))
    section("Headers", fields.get("headers"))
    section("Cookie", fields.get("cookies"))
    body = _body_lines(fields)
    if body:
        lines.extend([""] + body)

    auth_type = fields.get("auth_type") or "none"
    if auth_type != "none":
        cfg = fields.get("auth_config") or {}
        kv = ["%s = %s" % (k, v) for k, v in cfg.items() if v]
        lines.extend(["", "── 认证（%s）──" % auth_type] + (kv or ["（未填）"]))

    lines.extend([
        "",
        "── 设置 ──",
        "超时 %ss ｜ 跟随重定向 %s ｜ 校验 SSL %s" % (
            fields.get("timeout", 30),
            "是" if fields.get("follow_redirects") else "否",
            "是" if fields.get("verify_ssl") else "否",
        ),
    ])
    remark = (fields.get("remark") or "").strip()
    if remark:
        lines.extend(["", "── 备注 ──"] + remark.splitlines())
    return "\n".join(lines)


class HistoryDialog(QDialog):
    """历史请求页面（非模态：开着也能继续在主界面发请求）。"""

    #: 双击某条历史：参数是那条历史的字段快照（collect_fields 的结构）。
    #: 主窗口收到后关掉本页、在根目录开一个未保存的新请求。
    open_requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("历史请求")
        self.setWindowIcon(get_logo_icon())
        self.resize(880, 540)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # ---------- 左右分栏
        split = QSplitter(Qt.Orientation.Horizontal, self)
        root.addWidget(split, 1)

        # 左：名称 + 时间
        self.list = QTreeWidget(split)
        self.list.setColumnCount(2)
        self.list.setHeaderLabels(["请求名称", "发送时间"])
        self.list.setRootIsDecorated(False)
        self.list.setAllColumnsShowFocus(True)
        self.list.setUniformRowHeights(True)
        self.list.itemClicked.connect(self._show_detail)
        self.list.itemDoubleClicked.connect(self._open_item)
        split.addWidget(self.list)

        # 右：详情
        detail = QWidget(split)
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(8, 0, 0, 0)
        dl.setSpacing(6)
        self.detail_title = QLabel("单击左侧条目查看请求内容")
        self.detail_title.setStyleSheet("font-weight:600;")
        dl.addWidget(self.detail_title)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFont(QFont("Consolas", 10))
        self.detail.setPlaceholderText("这里显示那次发出去的完整请求内容")
        dl.addWidget(self.detail, 1)
        split.addWidget(detail)
        split.setSizes([300, 560])

        # ---------- 底部：计数 + 清空 / 关闭
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setStyleSheet("color:#7C8DA6;")
        bottom.addWidget(self.count_label)
        self.clear_btn = QPushButton("清空历史")
        self.clear_btn.clicked.connect(self._clear)
        bottom.addWidget(self.clear_btn)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.close)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

        self._load()

    # ------------------------------------------------------------ 数据

    def _load(self):
        """从库里读历史并填列表（最新在最前）。"""
        self.list.clear()
        items = repo.list_history()
        for it in items:
            node = QTreeWidgetItem([it["name"], it["run_time"]])
            # 方法名前缀放名称里没意义（名称就是请求名），方法色留给详情；
            # 条目数据直接挂整份历史，点的时候不用再查库
            node.setData(0, Qt.ItemDataRole.UserRole, it)
            self.list.addTopLevelItem(node)
        self.count_label.setText("共 %d 条（最多保留 %d 条）"
                                 % (len(items), repo.HISTORY_LIMIT))
        if items:
            self.list.setCurrentItem(self.list.topLevelItem(0))
            self._show_detail(self.list.topLevelItem(0), 0)
        else:
            self.detail_title.setText("还没有发送历史")
            self.detail.setPlainText("")

    def refresh(self):
        """重新读库（每次打开对话框都调，保证看到最新）。"""
        self._load()

    # ------------------------------------------------------------ 交互

    def _show_detail(self, item, _col=0):
        it = item.data(0, Qt.ItemDataRole.UserRole) or {}
        self.detail_title.setText("%s　%s" % (it.get("name") or "",
                                              it.get("run_time") or ""))
        self.detail.setPlainText(
            format_detail(it.get("fields"), it.get("run_time")))

    def _open_item(self, item, _col=0):
        """双击：通知主窗口开一个未保存的新请求（由主窗口关掉本页）。"""
        it = item.data(0, Qt.ItemDataRole.UserRole) or {}
        self.open_requested.emit(it.get("fields") or {})

    def _clear(self):
        """清空全部历史（有确认框，防手滑）。"""
        from utils.confirm import ask
        ok, _ = ask(
            self, "清空历史",
            "确定清空全部发送历史吗？此操作不可恢复。",
            ok_text="清空", cancel_text="取消")
        if not ok:
            return
        repo.clear_history()
        self._load()
