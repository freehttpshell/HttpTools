#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""「工具」菜单 —— 局域网文件互传窗口。

功能：在本机起一个 HTTP 服务，局域网里的手机/电脑用浏览器就能
互传文件（下载走根目录，上传也落到根目录）。

* 服务本体在 utils/lan_server.py（纯标准库），这里只管界面；
* 上传进度显示在**浏览器**的上传页（XHR onprogress），本窗口的
  「传输动态」里记录每一次上传/下载（服务回调经 Qt 信号转发回
  主线程，绝不跨线程摸控件）；
* 关窗即停服务（closeEvent 里兜底）。
"""

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIntValidator
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPlainTextEdit, QPushButton, QToolButton, QVBoxLayout,
    QWidget,
)

from utils import icon_util, lan_server
from utils import theme

_QSS = """
QMainWindow { background:#F5F7FA; }
QFrame#card { background:#FFFFFF; border:1px solid #E3E8EF;
              border-radius:8px; }
QLabel#cardTitle { color:#1F2430; font-size:15px; font-weight:bold; }
QLabel#desc { color:#5A6478; font-size:12px; }
QLabel#muted { color:#7C8DA6; font-size:12px; }
QLabel#sect { color:#3A4557; font-size:13px; font-weight:bold; }
QLabel#fieldLabel { color:#5A6478; }
QLabel#err { color:#D64545; font-size:12px; }
QPushButton#primary { background:#1A73E8; color:rgb(255,255,255);
    border:none; border-radius:4px; padding:7px 20px;
    font-weight:bold; font-size:13px; }
QPushButton#primary:hover { background:#1667D0; }
QPushButton#primary:pressed { background:#145CB8; }
QPushButton#danger { background:#D64545; color:rgb(255,255,255);
    border:none; border-radius:4px; padding:7px 20px;
    font-weight:bold; font-size:13px; }
QPushButton#danger:hover { background:#C23A3A; }
QPushButton#browse { background:#FFFFFF; color:#5A6478;
    border:1px solid #D8DEE7; border-radius:4px; padding:4px 12px; }
QPushButton#browse:hover { background:#F5F7FA; border-color:#C3CEDD; }
QToolButton#copyBtn { background:#F5F7FA; color:#5A6478;
    border:1px solid #E3E8EF; border-radius:4px; padding:3px 10px;
    font-size:12px; }
QToolButton#copyBtn:hover { background:#EDF1F8; border-color:#C3CEDD; }
QLineEdit#addrEdit { background:#F8FAFE; color:#2F6FD0;
    border:1px solid #D8DEE7; border-radius:4px; padding:4px 8px;
    font-family:'Consolas,Microsoft YaHei'; font-size:12px; }
QPlainTextEdit#logBox { background:#FBFCFE; border:none;
    color:#1F2430; font-family:'Consolas,Microsoft YaHei';
    font-size:12px; }
"""

_DESC = ("&#8226; 启动服务后，同一局域网里的手机 / 电脑用浏览器打开「传输地址」即可互传文件"
         "<br>&#8226; 下载：可逐级浏览共享目录（含子文件夹），网页能显示的类型"
         "(html、js、图片、PDF、视频等)直接在线预览，其余自动下载"
         "<br>&#8226; 上传：页面右上角「上传文件」选择文件（或拖入）即可传到共享根目录，"
         "浏览器里实时显示进度"
         "<br>&#8226; 首次启动若弹出 Windows 防火墙提示，请选择「允许访问」，"
         "否则别的设备连不上"
        "<br>&#8226; 根目录为共享的根目录,任何人都可以访问,不要有敏感信息文件"
         )


class _AddrEdit(QLineEdit):
    """只读地址框：双击直接用浏览器打开。"""

    def mouseDoubleClickEvent(self, event):
        QDesktopServices.openUrl(QUrl(self.text()))
        event.accept()


class _EvBridge(QObject):
    """工作线程 -> 主线程的事件桥（跨线程只走信号）。"""
    got = Signal(str)


class LanShareWindow(QMainWindow):
    """局域网文件互传：端口/根目录配置 + 启停 + 地址列表 + 传输动态。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("局域网文件互传")
        self.setGeometry(200, 140, 760, 640)

        self._server = None
        self._bridge = _EvBridge()
        self._bridge.got.connect(self._on_server_event)
        self._copy_timers = {}

        self._init_ui()
        self._center_on_screen()
        self.statusBar().showMessage("填好端口和根目录，点「启动服务」即可开始共享")

    # ------------------------------------------------------------ 布局

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        self.setStyleSheet(theme.repaint_qss(_QSS))
        root = QVBoxLayout(central)
        root.setSpacing(10)
        root.setContentsMargins(16, 16, 16, 16)

        # ---- 说明卡片 ----
        intro = QFrame()
        intro.setObjectName("card")
        iv = QVBoxLayout(intro)
        iv.setContentsMargins(18, 14, 18, 14)
        iv.setSpacing(6)
        title = QLabel("局域网文件互传(共享文件,不要有敏感信息文件)")
        title.setObjectName("cardTitle")
        iv.addWidget(title)
        desc = QLabel(_DESC)
        desc.setObjectName("desc")
        desc.setTextFormat(Qt.TextFormat.RichText)
        desc.setWordWrap(True)
        iv.addWidget(desc)
        root.addWidget(intro)

        # ---- 配置卡片 ----
        config = QFrame()
        config.setObjectName("card")
        cv = QVBoxLayout(config)
        cv.setContentsMargins(18, 14, 18, 14)
        cv.setSpacing(8)
        line1 = QHBoxLayout()
        line1.setSpacing(8)
        lb_port = QLabel("端口")
        lb_port.setObjectName("fieldLabel")
        self.port_edit = QLineEdit("8000")
        self.port_edit.setFixedWidth(84)
        self.port_edit.setAlignment(Qt.AlignmentFlag.AlignLeft)
        # 只能输数字：整数校验器 + 5 位上限（65535）
        self.port_edit.setValidator(QIntValidator(1, 65535, self.port_edit))
        self.port_edit.setMaxLength(5)
        self.port_edit.setToolTip("HTTP 服务监听端口，1-65535")
        line1.addWidget(lb_port)
        line1.addWidget(self.port_edit)
        line1.addSpacing(18)
        lb_root = QLabel("根目录")
        lb_root.setObjectName("fieldLabel")
        self.root_edit = QLineEdit(str(Path.home()))
        self.root_edit.setToolTip("共享的根目录：下载列出这里面的文件，"
                                  "上传也落到这里")
        self.browse_btn = QPushButton("选择文件夹")
        self.browse_btn.setObjectName("browse")
        self.browse_btn.setIcon(icon_util.get_icon("folder", 16))
        self.browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_btn.clicked.connect(self.on_browse_root)
        line1.addWidget(lb_root)
        line1.addWidget(self.root_edit, 1)
        line1.addWidget(self.browse_btn)
        line1.addSpacing(8)
        self.start_btn = QPushButton(" 启动服务")
        self.start_btn.setObjectName("primary")
        self.start_btn.setIcon(icon_util.get_icon("start", 16))
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self.on_toggle_server)
        line1.addWidget(self.start_btn)
        cv.addLayout(line1)
        self.err_label = QLabel("")
        self.err_label.setObjectName("err")
        self.err_label.setWordWrap(True)
        self.err_label.hide()
        cv.addWidget(self.err_label)
        root.addWidget(config)

        # ---- 地址卡片（启动后显示）----
        self.addr_card = QFrame()
        self.addr_card.setObjectName("card")
        self.av = QVBoxLayout(self.addr_card)
        self.av.setContentsMargins(18, 14, 18, 14)
        self.av.setSpacing(6)
        self.addr_card.hide()
        root.addWidget(self.addr_card)

        # ---- 传输动态卡片 ----
        log_card = QFrame()
        log_card.setObjectName("card")
        lv = QVBoxLayout(log_card)
        lv.setContentsMargins(18, 12, 18, 12)
        lv.setSpacing(6)
        lb_log = QLabel("传输动态")
        lb_log.setObjectName("sect")
        lv.addWidget(lb_log)
        self.log_box = QPlainTextEdit()
        self.log_box.setObjectName("logBox")
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(300)
        self.log_box.setPlaceholderText(
            "启动服务后，这里会实时显示谁上传 / 下载了哪些文件")
        self.log_box.setMinimumHeight(160)
        lv.addWidget(self.log_box)
        root.addWidget(log_card, 1)

    def _center_on_screen(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    # ------------------------------------------------------------ 地址区

    def _addr_row(self, label, url):
        """一行地址：序号标签 + 只读输入框 + 复制按钮。"""
        row = QHBoxLayout()
        row.setSpacing(6)
        tag = QLabel(label)
        tag.setObjectName("fieldLabel")
        tag.setFixedWidth(58)
        edit = _AddrEdit(url)
        edit.setObjectName("addrEdit")
        edit.setReadOnly(True)
        edit.setCursor(Qt.CursorShape.IBeamCursor)
        edit.setToolTip("双击可用浏览器打开；复制给同一局域网的朋友即可")
        row.addWidget(tag)
        row.addWidget(edit, 1)
        cp = QToolButton()
        cp.setObjectName("copyBtn")
        cp.setText("复制")
        cp.setCursor(Qt.CursorShape.PointingHandCursor)
        cp.clicked.connect(lambda _=False, e=edit, b=cp: self._copy_url(e, b))
        row.addWidget(cp)
        self.av.addLayout(row)
        return edit

    def _sect_label(self, text, hint):
        wrap = QLabel("<b style='color:#3A4557'>%s</b>"
                      "&nbsp;<span style='color:#7C8DA6;font-size:12px'>%s"
                      "</span>" % (text, hint))
        wrap.setTextFormat(Qt.TextFormat.RichText)
        return wrap

    def _fill_addresses(self):
        """按本机 IP 列表填传输地址（有几个 IP 就几行）。

        只列**一个入口**：上传页从文件列表页右上角的「上传文件」进，
        不再单独占地址行 —— 腾出的高度留给传输动态。
        """
        self._clear_layout_items()
        ips = lan_server.local_ipv4_list()
        port = self._server.port if self._server else 8000
        if not ips:
            tip = QLabel("没有找到局域网 IP，可能没连网络；"
                         "本机可用 http://127.0.0.1:%d 访问" % port)
            tip.setObjectName("err")
            self.av.addWidget(tip)
            return
        dl = self._sect_label("传输地址", "浏览器打开即可浏览目录、预览/下载文件、上传文件")
        self.av.addWidget(dl)
        for i, ip in enumerate(ips, 1):
            self._addr_row("地址%d" % i, "http://%s:%d/" % (ip, port))
        hint = QLabel("双击地址可用浏览器打开；复制发给同一局域网的朋友即可")
        hint.setObjectName("muted")
        self.av.addWidget(hint)

    def _copy_url(self, edit, btn):
        QGuiApplication.clipboard().setText(edit.text())
        btn.setText("已复制✓")
        old = self._copy_timers.get(btn)
        if old is not None:
            old.stop()
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(lambda b=btn: b.setText("复制"))
        t.start(1500)
        self._copy_timers[btn] = t
        self.statusBar().showMessage("地址已复制：%s" % edit.text())

    def _clear_layout_items(self):
        """把地址卡片里旧行全摘掉（行是 QHBoxLayout，得连里面的控件一起删）。"""
        # 复制地址用的定时器以按钮为键；不清掉会把已删除的按钮一直挂在
        # 字典里，反复启停服务就会累积泄漏
        for t in self._copy_timers.values():
            t.stop()
            t.deleteLater()
        self._copy_timers.clear()
        while self.av.count():
            item = self.av.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
            elif item.layout() is not None:
                sub = item.layout()
                while sub.count():
                    s_item = sub.takeAt(0)
                    if s_item.widget() is not None:
                        s_item.widget().deleteLater()

    # ------------------------------------------------------------ 动作

    def on_browse_root(self):
        start = self.root_edit.text().strip() or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "选择共享根目录", start)
        if d:
            self.root_edit.setText(d)
            self.err_label.hide()

    def on_toggle_server(self):
        if self._server is not None:
            self._stop_server()
        else:
            self._start_server()

    def _show_error(self, text):
        self.err_label.setText(text)
        self.err_label.show()
        self.statusBar().showMessage(text)

    def _port_in_use_hint(self, port):
        """端口被占用时的提示文案：说清原因 + 给一个可用的替代端口。"""
        alt = lan_server.find_free_port(port + 1) or \
            lan_server.find_free_port(8000)
        msg = ("端口 %d 已被其它程序占用，无法启动服务"
               "（也可能是另一个「局域网文件互传」窗口正在运行）。" % port)
        if alt:
            msg += "可以把端口改成 %d 再试（或关闭占用该端口的程序）。" % alt
        else:
            msg += "请换一个端口再试。"
        return msg

    def _focus_port(self, port):
        """把光标放到端口框并全选，用户直接输新端口就行。"""
        self.port_edit.setText(str(port))
        self.port_edit.setFocus()
        self.port_edit.selectAll()

    def _start_server(self):
        port_text = self.port_edit.text().strip()
        if not port_text.isdigit() or not (1 <= int(port_text) <= 65535):
            self._show_error("端口必须是 1-65535 的数字")
            return
        root = self.root_edit.text().strip()
        if not root:
            self._show_error("请填写或选择共享根目录")
            return
        root_path = Path(root)
        if not root_path.is_dir():
            self._show_error("根目录不存在：%s" % root)
            return
        try:
            self._server = lan_server.LanShare(
                root_path, int(port_text),
                on_event=lambda text: self._bridge.got.emit(text))
            # 每次启动都从空开始：传输动态不留历史
            self.log_box.clear()
            self._server.start()
        except lan_server.PortInUseError as e:
            self._server = None
            self._show_error(self._port_in_use_hint(e.port))
            self._focus_port(e.port)
            return
        except OSError as e:
            self._server = None
            self._show_error("启动失败：%s" % e)
            return
        self.err_label.hide()
        # 启动成功：锁配置、换按钮、亮地址
        self.port_edit.setEnabled(False)
        self.root_edit.setEnabled(False)
        self.browse_btn.setEnabled(False)
        self.start_btn.setText(" 停止服务")
        self.start_btn.setObjectName("danger")
        self.start_btn.setIcon(icon_util.get_icon("stop", 16))
        self._restyle_button()
        self._fill_addresses()
        self.addr_card.show()
        self.statusBar().showMessage(
            "服务运行中 —— 把地址发给同一局域网的设备即可互传")

    def _restyle_button(self):
        """objectName 变了必须重刷样式，否则颜色不跟着换。"""
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)

    def _stop_server(self):
        if self._server is None:
            return
        try:
            self._server.stop()
        except Exception as e:                  # 停不干净也不能卡界面
            self.log("停止服务时出错：%s" % e)
        self._server = None
        self.port_edit.setEnabled(True)
        self.root_edit.setEnabled(True)
        self.browse_btn.setEnabled(True)
        self.start_btn.setText(" 启动服务")
        self.start_btn.setObjectName("primary")
        self.start_btn.setIcon(icon_util.get_icon("start", 16))
        self._restyle_button()
        self.addr_card.hide()
        self.statusBar().showMessage("服务已停止")

    # ------------------------------------------------------------ 事件

    def _on_server_event(self, text):
        self.log(text)

    def log(self, text):
        stamp = lan_server.time.strftime("%H:%M:%S")
        self.log_box.appendPlainText("[%s] %s" % (stamp, text))

    def showEvent(self, event):
        """每次打开页面，传输动态从空开始（窗口是复用的）。

        只在服务没在跑时清：最小化/还原也会触发 showEvent，那种情况
        正在记录的内容不能被抹掉。
        """
        super().showEvent(event)
        if self._server is None:
            self.log_box.clear()

    def closeEvent(self, event):
        # 关窗即停：别让服务留在后台占端口
        if self._server is not None:
            self._stop_server()
        super().closeEvent(event)
