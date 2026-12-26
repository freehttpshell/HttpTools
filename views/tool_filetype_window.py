# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""文件信息检测工具窗口：看看一个文件"到底是什么"。

为什么会有这个工具：文件的扩展名是能被随便改的 —— 下载下来的东西、别人改
过名的文件、伪装成 txt 的可执行文件，光看后缀根本判断不出来。这里直接读
文件头（魔数 / 容器结构），给出**真实格式**，并顺手核对扩展名对不对。

界面：
    左上 —— 文件信息（文件名 / 大小 / 修改时间 / 扩展名）
    右上 —— 操作：选择文件 / 检测文件 / 清理
    下方 —— 检测结果（真实格式 + MIME + 扩展名核对 + 判定依据 + 文件头 hex）
    最下 —— 文件校验值（MD5 / SHA1 / SHA256 / SHA512 / CRC32 / SM3 + 复制）

格式检测不放后台线程也不自动触发：读 8KB 头部 + 少量结构校验是毫秒级的事，
点一下「检测文件」即可（也避免选完文件就"自己动起来"）。

校验值则必须放后台：那是**整个文件**一遍读盘，几百 MB 的包要读几秒，放主
线程界面就僵住了。所以检测完顺手启一个 QThread 去算，算完发信号回来填表。
"""
import datetime
import os

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFontDatabase, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QVBoxLayout, QWidget
)

from utils.digest_util import ALGOS, compute_digests, supported
from utils.filetype_util import check_extension, detect_file, hex_dump
from utils.image_util import human_size

# ===================== 可自行修改的配置 =====================

FILE_FILTER = ("所有文件 (*);;"
               "图片 (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff *.ico *.svg);;"
               "文档 (*.pdf *.docx *.xlsx *.pptx *.txt *.md *.rtf);;"
               "压缩包 (*.zip *.7z *.rar *.gz *.tar *.xz *.bz2)")

# 界面尺寸（与其它工具保持一致的观感）
GROUP_MARGIN_LEFT = 12
GROUP_MARGIN_TOP = 14
GROUP_MARGIN_BOTTOM = 12
BUTTON_WIDTH = 130
BUTTON_HEIGHT = 36
INFO_WIDTH = 300                 # 左上"文件信息"一列的宽度

INFO_PLACEHOLDER = "选择文件后这里显示文件名、大小与修改时间"
RESULT_PLACEHOLDER = "选择文件后点「检测文件」，这里会显示它的真实格式"
HEAD_PLACEHOLDER = "文件头（前 32 字节）会显示在这里"

# 真实格式前面那行小字（类别 -> 展示色）
CATEGORY_COLORS = {
    "图片": "#1E88A8", "视频": "#7B5EA7", "音频": "#B4610A",
    "文档": "#2E7D32", "压缩包": "#8A6D1A", "可执行文件": "#C0392B",
    "字体": "#5D6D7E", "数据": "#2C6E9B", "文本": "#4A5568",
    "磁盘镜像": "#6D4C41", "证书": "#00695C", "3D 模型": "#8E44AD",
    "未知": "#888888",
}

# 校验值区域
DIGEST_PENDING = "请点击 检测文件 按钮"
DIGEST_UNSUPPORTED = "（当前环境不支持该算法）"
DIGEST_NAME_WIDTH = 68            # 左边算法名列宽
COPY_BUTTON_WIDTH = 60
DIGEST_LABELS = {
    "MD5": "MD5", "SHA1": "SHA1", "SHA256": "SHA256",
    "SHA512": "SHA512", "CRC32": "CRC32", "SM3": "SM3",
}


class _DigestTask(QThread):
    """后台算校验值：整文件读一遍，同时喂给所有算法。

    结果用 (token, dict) 发回 GUI 线程；token 用来丢弃"过期"结果 —— 用户
    算到一半又选了别的文件、或点了清理，旧结果不能覆盖新界面。

    约定：线程里只读文件、只算值，任何界面更新都回主线程做。
    """

    done = Signal(int, dict)

    def __init__(self, token, path, parent=None):
        super().__init__(parent)
        self._token = token
        self._path = path
        self._cancelled = False

    def cancel(self):
        """请求提前收工（下一块读完就退），不等整文件读完。"""
        self._cancelled = True

    def run(self):
        try:
            values = compute_digests(self._path,
                                     should_stop=lambda: self._cancelled)
        except Exception as exc:            # noqa: BLE001
            # 后台线程抛出去没人接，会连带把进程带崩，必须自己兜住
            values = {"__error__": "%s: %s" % (type(exc).__name__, exc)}
        self.done.emit(self._token, values)


class ToolFileTypeWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("文件信息检测")
        self.setGeometry(260, 130, 900, 760)

        self.file_path = ""            # 当前选中的文件
        self.result = None             # 最近一次检测结果（detect_file 返回的 dict）
        self._digest_task = None       # 正在算校验值的后台线程
        self._digest_token = 0         # 只认最近一次任务的结果
        self.digest_edits = {}         # 算法名 -> QLineEdit
        self.digest_buttons = {}       # 算法名 -> 复制按钮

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

        # ---- 上：左边文件信息 + 右边操作 ----
        top = QHBoxLayout()
        top.setSpacing(12)

        info_group = QGroupBox("文件信息")
        info_layout = QVBoxLayout(info_group)
        info_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                       GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        info_layout.setSpacing(8)
        self.info_label = QLabel(INFO_PLACEHOLDER)
        self.info_label.setWordWrap(True)
        self.info_label.setFixedWidth(INFO_WIDTH)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        info_layout.addWidget(self.info_label)
        info_layout.addStretch()
        top.addWidget(info_group)

        action_group = QGroupBox("操作")
        action_layout = QVBoxLayout(action_group)
        action_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                         GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        action_layout.setSpacing(12)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(10)
        self.pick_btn = QPushButton("选择文件")
        self.pick_btn.clicked.connect(self._select_file)
        self.detect_btn = QPushButton("检测文件")
        self.detect_btn.setEnabled(False)
        self.detect_btn.clicked.connect(self._do_detect)
        self.clear_btn = QPushButton("清理")
        self.clear_btn.clicked.connect(self._do_clear)
        for btn in (self.pick_btn, self.detect_btn, self.clear_btn):
            btn.setFixedWidth(BUTTON_WIDTH)
            btn.setMinimumHeight(BUTTON_HEIGHT)
            btn_col.addWidget(btn)
        btn_col.addStretch()

        hint = QLabel("提示：判定只认文件内容（文件头魔数 / 容器结构），\n"
                      "所以后缀写错、被人改过名的文件也认得出来。")
        hint.setStyleSheet("QLabel { color: #888888; }")
        hint.setWordWrap(True)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(16)
        btn_row.addLayout(btn_col)
        btn_row.addWidget(hint, 1)
        action_layout.addLayout(btn_row)
        action_layout.addStretch()
        top.addWidget(action_group, 1)
        main.addLayout(top)

        # ---- 下：检测结果 ----
        result_group = QGroupBox("检测结果")
        result_layout = QVBoxLayout(result_group)
        result_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                         GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        result_layout.setSpacing(8)

        self.format_label = QLabel(RESULT_PLACEHOLDER)
        self.format_label.setWordWrap(True)
        self.format_label.setStyleSheet("QLabel { font-size: 20px; font-weight: bold; }")

        self.detail_label = QLabel("")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)   # 判定依据方便复制

        head_title = QLabel("文件头（前 32 字节）：")
        head_title.setStyleSheet("QLabel { color: #888888; }")
        self.head_label = QLabel(HEAD_PLACEHOLDER)
        self.head_label.setFont(QFontDatabase.systemFont(
            QFontDatabase.SystemFont.FixedFont))            # 等宽字体，对齐才好看
        self.head_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)

        result_layout.addWidget(self.format_label)
        result_layout.addWidget(self.detail_label)
        result_layout.addSpacing(4)
        result_layout.addWidget(head_title)
        result_layout.addWidget(self.head_label)
        result_layout.addStretch()
        main.addWidget(result_group, 1)

        # ---- 最下：文件校验值 ----
        main.addWidget(self._build_digest_group())

    def _build_digest_group(self):
        """校验值区域：一行一个算法（名称 + 只读文本框 + 复制按钮）。"""
        group = QGroupBox("文件校验值")
        grid = QGridLayout(group)
        grid.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)      # 文本框吃掉多余的宽度

        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        for row, name in enumerate(ALGOS):
            tag = QLabel(DIGEST_LABELS.get(name, name))
            tag.setFixedWidth(DIGEST_NAME_WIDTH)
            tag.setStyleSheet("QLabel { color: #888888; }")

            edit = QLineEdit()
            edit.setReadOnly(True)       # 只读但仍可选中复制，长度再长也不跑版
            edit.setFont(mono)
            edit.setPlaceholderText(DIGEST_PENDING)
            edit.setClearButtonEnabled(False)

            btn = QPushButton("复制")
            btn.setFixedWidth(COPY_BUTTON_WIDTH)
            btn.setEnabled(False)        # 没值之前不给点
            btn.clicked.connect(lambda _=False, n=name: self._copy_digest(n))

            grid.addWidget(tag, row, 0)
            grid.addWidget(edit, row, 1)
            grid.addWidget(btn, row, 2)
            self.digest_edits[name] = edit
            self.digest_buttons[name] = btn
        return group

    # ===================== 选择 / 检测 =====================

    def _select_file(self):
        path, _filter = QFileDialog.getOpenFileName(self, "选择要检测的文件", "", FILE_FILTER)
        if not path:
            return
        self.load_source(path)

    def load_source(self, path):
        """记下要检测的文件并刷新"文件信息"（供选择对话框与自动化测试共用）。

        只记状态、不做检测 —— 检测要用户点「检测文件」。
        校验值也一起清空：换了文件，上一份的摘要绝不能再留在界面上。
        """
        self.file_path = path
        self.result = None
        self._cancel_digests()
        self.detect_btn.setEnabled(True)
        self.format_label.setText(RESULT_PLACEHOLDER)
        self.format_label.setStyleSheet("QLabel { font-size: 20px; font-weight: bold; }")
        self.detail_label.setText("")
        self.head_label.setText(HEAD_PLACEHOLDER)
        self._clear_digests(DIGEST_PENDING)
        self.info_label.setText(self._describe(path))
        self.statusBar().showMessage("已选择：%s" % os.path.basename(path), 4000)
        return True

    @staticmethod
    def _describe(path):
        """文件信息那几行（读不到也不抛，尽量给出能给的）。"""
        lines = ["文件：%s" % os.path.basename(path)]
        try:
            size = os.path.getsize(path)
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(path))
            lines.append("大小：%s（%d 字节）" % (human_size(size), size))
            lines.append("修改时间：%s" % mtime.strftime("%Y-%m-%d %H:%M:%S"))
        except OSError as exc:
            lines.append("读取文件属性失败：%s" % exc)
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        lines.append("扩展名：%s" % (("." + ext) if ext else "（无）"))
        return "\n".join(lines)

    def _do_detect(self):
        if not self.file_path:
            self.statusBar().showMessage("请先选择文件", 3000)
            return
        result = detect_file(self.file_path)
        self.result = result
        self._apply_result(result)
        # 格式认完了接着算校验值（整文件读盘，扔后台，界面照常能点）
        self._start_digests()
        if result.get("ok"):
            self.statusBar().showMessage(
                "真实格式：%s" % result["name"], 5000)
        else:
            self.statusBar().showMessage(result.get("name") or "检测失败", 5000)

    def _apply_result(self, result):
        """把检测结果刷到界面。"""
        if not result.get("ok"):
            self.format_label.setText("检测失败")
            self.format_label.setStyleSheet(
                "QLabel { font-size: 20px; font-weight: bold; color: #C0392B; }")
            self.detail_label.setText(result.get("name") or "无法读取该文件")
            self.head_label.setText(HEAD_PLACEHOLDER)
            return

        color = CATEGORY_COLORS.get(result.get("category"), "#333333")
        self.format_label.setText(result["name"])
        self.format_label.setStyleSheet(
            "QLabel { font-size: 20px; font-weight: bold; color: %s; }" % color)

        ext_state, _match = check_extension(result)
        lines = ["类别：%s" % (result.get("category") or "未知")]
        if result.get("mime"):
            lines.append("MIME 类型：%s" % result["mime"])
        lines.append("扩展名核对：%s" % ext_state)
        lines.append("判定依据：%s" % result.get("evidence", ""))
        lines.extend(result.get("extra") or [])
        lines.append("文件大小：%s（%d 字节）"
                     % (human_size(result["size"]), result["size"]))
        self.detail_label.setText("\n".join(lines))

        head = result.get("head") or b""
        self.head_label.setText(hex_dump(head) if head else HEAD_PLACEHOLDER)

    # ===================== 校验值 =====================

    def _start_digests(self):
        """起后台线程算校验值（同一时间只留一个任务，旧任务先取消）。"""
        self._cancel_digests()
        if not self.file_path:
            return
        self._digest_token += 1
        self._clear_digests(DIGEST_PENDING)
        task = _DigestTask(self._digest_token, self.file_path, self)
        task.done.connect(self._on_digests_done)
        self._digest_task = task
        task.start()

    def _cancel_digests(self):
        """让正在跑的任务作废（它的结果会被 token 挡掉），并请求提前收工。"""
        self._digest_token += 1           # 旧任务的 token 立刻过期
        task = self._digest_task
        self._digest_task = None
        if task is not None:
            task.cancel()
            task.wait(3000)               # 正常一块读完就退，不会真等 3 秒

    def _on_digests_done(self, token, values):
        """后台算完回填（只认最近一次任务的结果）。"""
        if token != self._digest_token:
            return
        self._digest_task = None
        if "__error__" in values:
            self._clear_digests("")
            for edit in self.digest_edits.values():
                edit.setPlaceholderText("读取文件失败")
            self.statusBar().showMessage(
                "校验值计算失败：%s" % values["__error__"], 6000)
            return
        unsupported = set(ALGOS) - set(supported())
        for name, edit in self.digest_edits.items():
            value = values.get(name) or ""
            if value:
                edit.setText(value)
                edit.setPlaceholderText(DIGEST_PENDING)
                self.digest_buttons[name].setEnabled(True)
            elif name in unsupported:
                edit.setText("")
                edit.setPlaceholderText(DIGEST_UNSUPPORTED)
                self.digest_buttons[name].setEnabled(False)
            else:                          # 被取消 / 算到一半中断
                edit.setText("")
                edit.setPlaceholderText(DIGEST_PENDING)
                self.digest_buttons[name].setEnabled(False)
        self.statusBar().showMessage("校验值已计算完成", 4000)

    def _clear_digests(self, placeholder=DIGEST_PENDING):
        """把所有校验值清空、复制按钮禁用。"""
        for name, edit in self.digest_edits.items():
            edit.clear()
            edit.setPlaceholderText(placeholder)
            self.digest_buttons[name].setEnabled(False)

    def _copy_digest(self, name):
        """复制某一项校验值到剪贴板。"""
        edit = self.digest_edits.get(name)
        text = edit.text().strip() if edit is not None else ""
        if not text:
            self.statusBar().showMessage("%s 还没有值可复制" % name, 3000)
            return
        QGuiApplication.clipboard().setText(text)
        self.statusBar().showMessage("已复制 %s：%s" % (name, text), 4000)

    def _do_clear(self):
        self._cancel_digests()
        self.file_path = ""
        self.result = None
        self.info_label.setText(INFO_PLACEHOLDER)
        self.format_label.setText(RESULT_PLACEHOLDER)
        self.format_label.setStyleSheet("QLabel { font-size: 20px; font-weight: bold; }")
        self.detail_label.setText("")
        self.head_label.setText(HEAD_PLACEHOLDER)
        self._clear_digests("")
        self.detect_btn.setEnabled(False)
        self.statusBar().showMessage("已清理", 3000)

    def closeEvent(self, event):
        """关窗口前等校验值线程收尾。

        QThread 还在跑就被析构，Qt 会打 "Destroyed while thread is still
        running" 并可能直接 abort；这里先请求收工再等它退出。
        """
        task = self._digest_task
        self._digest_task = None
        self._digest_token += 1
        if task is not None:
            task.cancel()
            task.wait(5000)
        super().closeEvent(event)
