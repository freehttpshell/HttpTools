#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""全局 Header / 全局 Cookie 维护窗口。

两个功能长得几乎一样，所以做成一个类，用 `kind` 区分：
- `repo.GLOBAL_HEADER` —— 全局 Header
- `repo.GLOBAL_COOKIE` —— 全局 Cookie

窗口里能做什么：
- 表格增删改查（复用 KeyValueTable，跟请求页的 Headers/Cookie 一样的手感）
- 顶部一个「启用」开关：关掉的话发送时不带这些内容，
  但**已维护的数据保留**（用户只是暂时不想用，不是要删掉）

发送时的优先级由 `utils/http_client._merge_global_headers` 统一处理：
请求 Header > 请求 Cookie > 全局 Header > 全局 Cookie。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMainWindow, QPushButton, QVBoxLayout, QWidget,
)

from models import repo
from utils.config_util import AppConfig
from utils.icon_util import get_icon
from views.key_value_table import KeyValueTable

# 两类配置的界面文案
_KIND_INFO = {
    repo.GLOBAL_HEADER: {
        "title": "全局Header",
        "desc": "发送请求时自动带上这里的 Header。\n"
                "与请求自身的 Header 重名时，以请求里的为准。",
        "icon": "header",
        "key_ph": "Header 名",
        "value_ph": "Header 值",
        "desc_ph": "这条 Header 是做什么的（备注，不发送）",
        "config_key": "global_header_enabled",
    },
    repo.GLOBAL_COOKIE: {
        "title": "全局Cookie",
        "desc": "发送请求时自动带上这里的 Cookie。\n"
                "与请求自身的 Cookie 重名时，以请求里的为准。",
        "icon": "cookie",
        "key_ph": "Cookie 名",
        "value_ph": "Cookie 值",
        "desc_ph": "这条 Cookie 是做什么的（备注，不发送）",
        "config_key": "global_cookie_enabled",
    },
}


class GlobalConfigWindow(QMainWindow):
    """全局 Header / 全局 Cookie 维护窗口。

    `kind` 决定这是哪个功能的窗口（见 `_KIND_INFO`）。
    """

    # 内容有改动（增删改）时发出，让调用方能提示「有未保存的修改」
    content_changed = Signal()

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        info = _KIND_INFO[kind]
        self.kind = kind
        self.info = info
        self._loading = False

        self.setWindowTitle(info["title"])
        self.setWindowIcon(get_icon(info["icon"], 16))
        self.resize(780, 520)
        self.setMinimumSize(560, 380)

        # ⚠️ **QMainWindow 不能直接 setLayout()** —— 它自带 centralWidget
        # 区域，直接设布局不会生效（子控件全是「不可见」，实测整个窗口一片白）。
        # 必须包一层 QWidget 当 centralWidget（跟项目里其它窗口一个做法）。
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------- 顶部：图标 + 标题 + 说明 + 启用开关 ----------
        header = QWidget()
        header.setObjectName("gcHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(10)

        icon = QLabel()
        icon.setPixmap(get_icon(info["icon"], 20).pixmap(20, 20))
        hl.addWidget(icon, 0, Qt.AlignTop)

        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        title = QLabel(info["title"])
        tf = title.font()
        tf.setBold(True)
        tf.setPointSize(11)
        title.setFont(tf)
        title.setObjectName("gcTitle")
        text_box.addWidget(title)

        desc = QLabel(info["desc"])
        desc.setObjectName("gcDesc")
        desc.setWordWrap(True)
        text_box.addWidget(desc)
        hl.addLayout(text_box, 1)

        # 启用开关
        self.enable_btn = QPushButton()
        self.enable_btn.setCheckable(True)
        self.enable_btn.setCursor(Qt.PointingHandCursor)
        self.enable_btn.setMinimumWidth(96)
        self.enable_btn.clicked.connect(self._toggle_enabled)
        hl.addWidget(self.enable_btn, 0, Qt.AlignTop)
        root.addWidget(header)

        # ---------- 中部：表格 ----------
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(8)

        # 带启用开关（和请求页的 Params / Headers / Cookie 一样）：
        # 不勾选的行数据保留、发送时跳过；整表的总开关仍在右上角。
        # 后面那列「说明」是给自己看的备注：只存展示，不参与发送。
        self.table = KeyValueTable(placeholder_key=info["key_ph"],
                                   placeholder_value=info["value_ph"],
                                   with_enable=True,
                                   with_desc=True,
                                   placeholder_desc=info["desc_ph"],
                                   headers=("名称", "值"))
        # 表格一改就写库（增删改查即时生效，不用再点保存）
        self.table.changed.connect(self._save)
        bl.addWidget(self.table, 1)

        # 底部操作条
        tools = QWidget()
        tl = QHBoxLayout(tools)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)

        add_btn = QPushButton("添加一行")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self.table.add_row)
        tl.addWidget(add_btn)

        del_btn = QPushButton("删除选中行")
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.clicked.connect(self.table.remove_current_row)
        tl.addWidget(del_btn)

        clear_btn = QPushButton("清空")
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.clicked.connect(self._clear)
        tl.addWidget(clear_btn)

        tl.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("gcCount")
        tl.addWidget(self.count_label)
        bl.addWidget(tools)

        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self._load()
        self._style_header()

    # ------------------------------------------------------------ 数据

    def _load(self):
        """从库里读出这一类全局配置填进表格。"""
        self._loading = True
        rows = []
        for r in repo.list_global_items(self.kind):
            name = (r.get("Name") or "").strip()
            if not name:
                continue
            rows.append({"key": name, "value": r.get("Value") or "",
                         "desc": r.get("Desc") or "",
                         "enabled": bool(r.get("Enabled", 1))})
        self.table.set_data(rows)
        self._loading = False
        self._update_count()
        self._sync_enable_btn()

    def _save(self):
        """表格变了就整表写库。

        整表覆盖而不是逐条 diff：页面上的增删改最终都要落到
        「这张表现在长这样」，整表写最不容易出现顺序错乱或残留行。
        """
        if self._loading:
            return
        rows = self.table.data()
        try:
            repo.save_global_items(self.kind, rows)
        except Exception as exc:
            self.statusBar().showMessage("保存失败：%s" % exc)
            return
        self._update_count()
        self.content_changed.emit()

    def _clear(self):
        self.table.clear()
        self._save()

    def _update_count(self):
        total = len(self.table.data())
        self.count_label.setText("共 %d 条" % total)

    # ------------------------------------------------------------ 开关

    def _toggle_enabled(self):
        """切换启用状态。

        ⚠️ 开关只控制「发送时带不带」，**不删数据** ——
        用户临时关掉再打开，之前维护的内容还在。
        """
        enabled = self.enable_btn.isChecked()
        if not AppConfig.set(self.info["config_key"], enabled):
            # 写失败就回滚按钮，别让界面显示的和实际生效的不一致
            self.enable_btn.setChecked(not enabled)
            self.statusBar().showMessage("设置保存失败")
            return
        self._sync_enable_btn()

    def _sync_enable_btn(self):
        enabled = bool(AppConfig.get(self.info["config_key"]))
        self.enable_btn.blockSignals(True)
        self.enable_btn.setChecked(enabled)
        self.enable_btn.blockSignals(False)
        self.enable_btn.setText("已启用" if enabled else "未启用")
        # ⚠️ objectName 跟着状态换，开关颜色才能跟着变（见 _style_header）。
        # 用 objectName 而不是 setStyleSheet：后者一设就脱离主题的
        # 统一换色（theme.repaint_qss 换的是「浅色原文」，这里给了具体值
        # 切主题时就对不上了）。
        #
        # ⚠️ **改完 objectName 必须重新应用整份样式表**：
        # QSS 是在控件创建时按 objectName 匹配的，运行时改名字它不认，
        # 颜色会停在旧状态（实测「已启用」仍显示红色）。
        self.enable_btn.setObjectName("gcEnabledOn" if enabled else "gcEnabledOff")
        # 摘掉再挂回去，强制 Qt 重新做一次样式匹配与重绘
        self.enable_btn.setStyleSheet("")
        self._style_header()
        self.enable_btn.setToolTip(
            "点击%s全局%s" % ("停用" if enabled else "启用", self.info["title"])
            + ("（已维护的数据会保留）" if enabled else ""))

    # ------------------------------------------------------------ 样式

    def _style_header(self):
        """顶部条自己上色。

        头部是自绘背景的（WA_StyledBackground），不走 QPalette ——
        深色模式下白底会直接糊在深色背景上。

        开关按钮按状态上色：启用绿 / 未启用红。
        ⚠️ **两套主题的颜色要分别给**：绿色 #1A8754 这类值在深色底上偏暗，
        红色同理 —— 用一套值在两种主题下都会有一边看不清。
        """
        from utils import theme
        dark = theme.is_dark()
        # 绿/红各给一套深浅：浅色主题用深一档的，深色主题用亮一档的
        on_color = "#4ED89D" if dark else "#1A8754"
        off_color = "#F08080" if dark else "#C62828"
        if dark:
            qss = """
            QWidget#gcHeader { background:#232830; }
            QLabel#gcTitle { color:#F2F5FA; background:transparent; }
            QLabel#gcDesc { color:#B6BFCD; background:transparent; }
            QLabel#gcCount { color:#8E99AB; background:transparent; }
            QPushButton#gcEnabledOn {
                background:#243D33; color:%(on)s; border:1px solid #3E6B57;
                border-radius:4px; padding:4px 12px; font-weight:bold;
            }
            QPushButton#gcEnabledOn:hover { background:#2C4C3F; }
            QPushButton#gcEnabledOff {
                background:#3D2A2A; color:%(off)s; border:1px solid #6B3E3E;
                border-radius:4px; padding:4px 12px; font-weight:bold;
            }
            QPushButton#gcEnabledOff:hover { background:#4C3333; }
            """ % {"on": on_color, "off": off_color}
        else:
            qss = """
            QWidget#gcHeader { background:#F7F9FC; }
            QLabel#gcTitle { color:#1F2430; background:transparent; }
            QLabel#gcDesc { color:#5A6478; background:transparent; }
            QLabel#gcCount { color:#7C8DA6; background:transparent; }
            QPushButton#gcEnabledOn {
                background:#E8F6EF; color:%(on)s; border:1px solid #A8D8C0;
                border-radius:4px; padding:4px 12px; font-weight:bold;
            }
            QPushButton#gcEnabledOn:hover { background:#D8F0E4; }
            QPushButton#gcEnabledOff {
                background:#FDECEC; color:%(off)s; border:1px solid #F2B8B8;
                border-radius:4px; padding:4px 12px; font-weight:bold;
            }
            QPushButton#gcEnabledOff:hover { background:#FBE0E0; }
            """ % {"on": on_color, "off": off_color}
        self.setStyleSheet(qss)
