# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""图片压缩工具窗口：把大图变小，看得见"省了多少"。

压缩靠三件事，界面上都能调：
  1. **缩放**（最长边限制）—— 照片动辄 4000+ 像素，缩到 1920 通常就省掉一大半；
  2. **质量**（JPEG / WEBP 有损质量 1~100）—— 80 左右肉眼几乎无感；
  3. **PNG 减色**（可选，有损）—— PNG 是无损格式，不减色的话光靠 optimize
     几乎压不动；减到 256 色以内体积能掉很多（截图、图标类图尤其明显）。

为什么是"改完参数点按钮"而不是"改一下就重压"：大图重压一次要几百毫秒到
几秒（PNG 减色最慢），以前挂在参数信号上，换个输出格式、勾一下减色都会当场
把界面卡住。现在改参数只标"参数已改"，点「开始压缩」才真正干活；而且干的活
丢在后台线程里（见 _CompressTask），界面全程不冻 —— 压缩期间还能继续改参数。
"""
import io
import os

from PIL import Image

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QMainWindow, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget
)

from utils.image_util import downscale_to_fit, human_size, load_image

# ===================== 可自行修改的配置 =====================

# 输出格式下拉框：(显示名, 内部 key)
# "keep" = 跟随原图格式（PNG/JPEG/WEBP 各按各的编码；其它格式统一输出 PNG，
# 因为 BMP / TIFF / GIF 这些本来就不是为"体积小"设计的，压了也没意义）
OUTPUT_FORMATS = [
    ("保持原格式", "keep"),
    ("JPEG（.jpg，有损，不支持透明）", "jpeg"),
    ("PNG（.png，无损，可选减色）", "png"),
    ("WEBP（.webp，有损/无损皆可，体积最小）", "webp"),
]

# 内部 key -> 文件后缀
FORMAT_EXT = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}

DEFAULT_QUALITY = 80
DEFAULT_MAX_EDGE = 1920          # 0 = 不限制
DEFAULT_PNG_COLORS = 128

# 最长边下拉预设之外的自定义上限（QSpinBox 范围）
MAX_EDGE_LIMIT = 20000

# 界面尺寸（与其它工具保持一致的观感）
PREVIEW_BOX = 224                # 左上角原图预览框
RESULT_BOX_W, RESULT_BOX_H = 340, 240
GROUP_MARGIN_LEFT = 12
GROUP_MARGIN_TOP = 14
GROUP_MARGIN_BOTTOM = 12
BUTTON_WIDTH = 130
BUTTON_HEIGHT = 36

INFO_PLACEHOLDER = "未选择图片（选择图片后这里显示文件名与原始尺寸）"
RESULT_PLACEHOLDER = "选择图片后，这里会显示压缩后的效果和体积对比"
STALE_PLACEHOLDER = "参数已修改，点「开始压缩」重新生成结果"
BUSY_PLACEHOLDER = "正在压缩…"

# 底部提示条文案（normal / 参数已改）
HINT_NORMAL = ("提示：改完参数点「开始压缩」（压缩在后台跑，界面不会卡）；"
               "照片类素材 WebP 通常比 JPEG 更小（噪点极多的图可能反之）")
HINT_STALE = "参数已修改 —— 点「开始压缩」生成新结果"


class _CompressTask(QThread):
    """后台压缩线程：缩图 + 编码 + 出预览，算完把结果发回 GUI 线程。

    PIL 的 resize / save 都在 C 层跑且会释放 GIL，所以放后台不会把主线程
    卡住（"点一下等几秒"变成"点一下立刻有反应，结果稍后到"）。

    约定：
      · 只读入参图，绝不改它（encode_image 全是产生新对象）；
      · 结果打包成一个纯 dict 用信号发回，界面更新一律在 GUI 线程做
        （QPixmap 只能在 GUI 线程建，所以预览只传裸字节）。
    """

    done = Signal(int, dict)          # (token, payload)

    def __init__(self, token, image, target, quality, max_edge,
                 png_reduce, png_colors, note, orig_size, parent=None):
        super().__init__(parent)
        self._token = token
        self._image = image
        self._target = target
        self._quality = quality
        self._max_edge = max_edge
        self._png_reduce = png_reduce
        self._png_colors = png_colors
        self._note = note
        self._orig_size = orig_size

    def run(self):
        try:
            payload = ToolImageCompressWindow.compute(
                self._image, self._target, self._quality, self._max_edge,
                self._png_reduce, self._png_colors, self._note)
        except Exception as exc:      # noqa: BLE001
            # 后台线程里抛出去的异常没人接（会连带把进程带崩），必须自己兜住
            payload = {"ok": False,
                       "error": "%s: %s" % (type(exc).__name__, exc)}
        payload["orig_size"] = self._orig_size
        self.done.emit(self._token, payload)


class ToolImageCompressWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("图片压缩")
        self.setGeometry(260, 130, 880, 700)

        self.src_path = ""
        self.src_format = ""
        self.src_note = ""
        self.src_image = None         # 原图（PIL，RGBA）
        self.orig_size = 0            # 原图磁盘体积（字节）
        self.out_bytes = b""          # 压缩后的文件字节
        self.out_ext = ".png"
        self._suppress = False        # 程序改控件时的静默开关
        # ---- 压缩状态机（详见 _start_compress / _on_task_done）----
        self._task = None             # 正在跑的后台压缩线程（None = 空闲）
        self._token = 0               # 期望结果的版本号：换图/换参数就 +1
        self._busy = False            # 后台正在压
        self._rerun = False           # 压的过程中又被点了「开始压缩」
        self._dirty = True            # 界面上的结果跟当前参数/图片对不上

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

        # ---- 上：左边原图预览 + 右边压缩设置 ----
        # 两个分组框用同一组内边距（标题条在框内），内容顶边才会齐平
        top = QHBoxLayout()
        top.setSpacing(12)

        preview_group = QGroupBox("原图预览")
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                          GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        preview_layout.setSpacing(8)
        self.preview_label = QLabel("点击「选择图片」后在此预览")
        self.preview_label.setFixedSize(PREVIEW_BOX, PREVIEW_BOX)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setStyleSheet(
            "QLabel { background-color: #F5F5F5; border: 1px solid #D0D0D0; color: #888888; }")
        self.info_label = QLabel(INFO_PLACEHOLDER)
        self.info_label.setWordWrap(True)
        self.info_label.setFixedWidth(PREVIEW_BOX)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        preview_layout.addWidget(self.preview_label)
        preview_layout.addWidget(self.info_label)
        preview_layout.addStretch()
        top.addWidget(preview_group)

        setting_group = QGroupBox("压缩设置")
        setting_layout = QVBoxLayout(setting_group)
        setting_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                          GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        setting_layout.setSpacing(12)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)

        # 输出格式
        self.format_combo = QComboBox()
        for label, _key in OUTPUT_FORMATS:
            self.format_combo.addItem(label)
        self.format_combo.currentIndexChanged.connect(self._on_setting_changed)

        # 质量（JPEG / WEBP 生效）
        self.quality_slider = QSlider(Qt.Orientation.Horizontal)
        self.quality_slider.setRange(1, 100)
        self.quality_slider.setValue(DEFAULT_QUALITY)
        self.quality_slider.setMinimumWidth(180)
        self.quality_slider.valueChanged.connect(self._on_quality_moving)
        # 拖完松手才重压：拖动过程中每一格都压一遍，大图会卡
        self.quality_slider.sliderReleased.connect(self._on_setting_changed)
        self.quality_label = QLabel(str(DEFAULT_QUALITY))
        self.quality_label.setFixedWidth(46)
        quality_row = QHBoxLayout()
        quality_row.setSpacing(8)
        quality_row.addWidget(self.quality_slider)
        quality_row.addWidget(self.quality_label)

        # 最长边限制
        self.max_edge_spin = QSpinBox()
        self.max_edge_spin.setRange(0, MAX_EDGE_LIMIT)
        self.max_edge_spin.setValue(DEFAULT_MAX_EDGE)
        self.max_edge_spin.setSpecialValueText("不限制")
        self.max_edge_spin.setSuffix(" 像素")
        self.max_edge_spin.valueChanged.connect(self._on_setting_changed)

        # PNG 减色（有损，PNG 想变小基本只能靠它）
        self.png_reduce_check = QCheckBox("PNG 减色压缩（有损，体积更小）")
        self.png_reduce_check.stateChanged.connect(self._on_setting_changed)
        self.png_colors_spin = QSpinBox()
        self.png_colors_spin.setRange(4, 256)
        self.png_colors_spin.setValue(DEFAULT_PNG_COLORS)
        self.png_colors_spin.setSuffix(" 色")
        self.png_colors_spin.valueChanged.connect(self._on_setting_changed)
        png_row = QHBoxLayout()
        png_row.setSpacing(8)
        png_row.addWidget(self.png_reduce_check)
        png_row.addWidget(self.png_colors_spin)
        png_row.addStretch()

        grid.addWidget(QLabel("输出格式"), 0, 0)
        grid.addWidget(self.format_combo, 0, 1)
        grid.addWidget(QLabel("质量"), 1, 0)
        grid.addLayout(quality_row, 1, 1)
        grid.addWidget(QLabel("最长边"), 2, 0)
        grid.addWidget(self.max_edge_spin, 2, 1)
        grid.addWidget(QLabel("PNG 选项"), 3, 0)
        grid.addLayout(png_row, 3, 1)
        setting_layout.addLayout(grid)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.pick_btn = QPushButton("选择图片")
        self.pick_btn.clicked.connect(self._select_image)
        self.compress_btn = QPushButton("开始压缩")
        self.compress_btn.setEnabled(False)
        self.compress_btn.clicked.connect(self._start_compress)
        self.save_btn = QPushButton("另存为")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save_as)
        self.clear_btn = QPushButton("清理")
        self.clear_btn.clicked.connect(self._do_clear)
        for btn in (self.pick_btn, self.compress_btn, self.save_btn, self.clear_btn):
            btn.setFixedWidth(BUTTON_WIDTH)
            btn.setMinimumHeight(BUTTON_HEIGHT)
            btn_row.addWidget(btn)
        btn_row.addStretch()
        setting_layout.addLayout(btn_row)

        self.hint_label = QLabel(HINT_NORMAL)
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("QLabel { color: #888888; }")
        setting_layout.addWidget(self.hint_label)
        setting_layout.addStretch()

        top.addWidget(setting_group, 1)
        main.addLayout(top)

        # ---- 下：压缩结果 ----
        result_group = QGroupBox("压缩结果")
        result_layout = QHBoxLayout(result_group)
        result_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                         GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        result_layout.setSpacing(14)

        self.result_preview = QLabel(RESULT_PLACEHOLDER)
        self.result_preview.setFixedSize(RESULT_BOX_W, RESULT_BOX_H)
        self.result_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.result_preview.setStyleSheet(
            "QLabel { background-color: #F5F5F5; border: 1px solid #D0D0D0; color: #888888; }")

        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.result_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        result_layout.addWidget(self.result_preview)
        result_layout.addWidget(self.result_label, 1)
        main.addWidget(result_group, 1)

        self._sync_controls()

    # ===================== 参数联动 =====================

    def _output_key(self):
        return OUTPUT_FORMATS[self.format_combo.currentIndex()][1]

    def _effective_target(self):
        """算出这次真正要写的格式（jpeg / png / webp）与说明。

        "保持原格式"时按原图格式走：PNG/JPEG/WEBP 各按各的编码；其它格式
        （BMP/TIFF/GIF/ICO/TGA...）统一输出 PNG —— 它们本身就不是为体积
        设计的容器格式，硬压回去没意义。
        """
        key = self._output_key()
        if key != "keep":
            return key, ""
        src = (self.src_format or "").upper()
        if src in ("JPG", "JPEG"):
            return "jpeg", ""
        if src == "WEBP":
            return "webp", ""
        if src == "PNG":
            return "png", ""
        if not src:
            return "png", ""
        return "png", "原格式 %s 不是压缩型格式，已按 PNG 输出" % src

    def _sync_controls(self):
        """按当前输出格式启用/禁用参数（PNG 无损，质量对它没意义）。"""
        target, _note = self._effective_target()
        lossy = target in ("jpeg", "webp")
        self._suppress = True
        self.quality_slider.setEnabled(lossy)
        self.quality_label.setEnabled(lossy)
        is_png = target == "png"
        self.png_reduce_check.setEnabled(is_png)
        self.png_colors_spin.setEnabled(is_png and self.png_reduce_check.isChecked())
        self._suppress = False

    def _on_quality_moving(self, value):
        """拖动过程中只更新数字（不再重压，怎么拖都不卡）。"""
        self.quality_label.setText(str(value))

    def _on_setting_changed(self, *_args):
        """参数变了：只标"待压缩"，等用户点「开始压缩」再干活。

        这里以前直接调 _do_compress()，于是拖一下输出格式、勾一下 PNG 减色
        都要当场压完才返回 —— 大图就是"点一下卡一下"。改成只翻状态位，
        交互立刻响应；真正的压缩交给后台线程（_start_compress）。
        """
        if self._suppress:
            return
        self._sync_controls()
        if self.src_image is not None:
            self._dirty = True
            self._token += 1          # 在跑的那次结果作废，别把过期结果摆上来
            self.save_btn.setEnabled(False)
            self._sync_hint()

    def _sync_hint(self):
        """底部提示条：参数改了就用醒目颜色提示"该点按钮了"。"""
        if self._dirty and self.src_image is not None:
            self.hint_label.setText(HINT_STALE)
            self.hint_label.setStyleSheet("QLabel { color: #C0392B; }")
        else:
            self.hint_label.setText(HINT_NORMAL)
            self.hint_label.setStyleSheet("QLabel { color: #888888; }")

    # ===================== 选择 / 载入 =====================

    def _select_image(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.jfif *.bmp *.gif *.webp *.tif *.tiff "
            "*.ico *.tga *.jp2 *.ppm *.pgm *.pbm *.pcx *.xbm);;所有文件 (*)")
        if not path:
            return
        if self.load_source(path):
            # 选完图先按默认参数压一次（后台跑，弹窗关掉就能立刻操作）
            self._start_compress()

    def load_source(self, path):
        """载入图片（供选择文件与自动化测试共用）；返回是否成功。"""
        try:
            img, src_format, note = load_image(path)
            self.orig_size = os.path.getsize(path)
        except (OSError, ValueError, TypeError) as exc:
            self.statusBar().showMessage("无法识别的图片：%s" % exc, 4000)
            return False

        self.src_path = path
        self.src_format = src_format
        self.src_note = note
        self.src_image = img
        self.out_bytes = b""
        # 换了图：版本号 +1（让后台还没回来的那次结果作废），标记待压缩
        self._token += 1
        self._dirty = True

        self._show_preview()
        self.compress_btn.setEnabled(True)
        self.save_btn.setEnabled(False)
        self._sync_hint()
        self.info_label.setText(
            "文件：%s\n格式：%s\n原图：%d × %d 像素，%s%s"
            % (os.path.basename(path), self.src_format, img.width, img.height,
               human_size(self.orig_size), ("\n" + note) if note else ""))
        self._sync_controls()
        self.statusBar().showMessage(
            "已选择：%s（%s，%s）"
            % (os.path.basename(path), self.src_format, human_size(self.orig_size)), 4000)
        return True

    def _show_preview(self):
        """原图预览：先缩到预览框大小再取裸字节。

        以前是"整图 PNG 编码 -> QPixmap -> 再缩"，一张 4000×3000 的图光
        编码那一步就要好几秒（用户感受就是"选完图卡一下"）。现在缩到 224
        像素以内才转字节，几毫秒的事。
        """
        raw, w, h = self._preview_raw(self.src_image, (PREVIEW_BOX - 2, PREVIEW_BOX - 2))
        if raw:
            self.preview_label.setPixmap(self._pixmap_from_raw(raw, w, h))

    # ===================== 压缩 =====================

    def _compress_args(self):
        """把当前界面上的参数摊成 compute() 要的入参。"""
        target, note = self._effective_target()
        return (target, self.quality_slider.value(), self.max_edge_spin.value(),
                target == "png" and self.png_reduce_check.isChecked(),
                self.png_colors_spin.value(), note)

    def _start_compress(self):
        """界面入口：把压缩丢进后台线程，立刻返回（界面不卡）。"""
        if self.src_image is None:
            self.statusBar().showMessage("请先选择图片", 3000)
            return
        if self._busy:
            # 正在压：不排队堆积，只记一个"压完再按最新参数来一次"
            self._rerun = True
            return

        self._token += 1
        self._set_busy(True)
        self.statusBar().showMessage(BUSY_PLACEHOLDER, 2000)
        task = _CompressTask(self._token, self.src_image, *self._compress_args(),
                             self.orig_size, parent=self)
        task.done.connect(self._on_task_done)
        task.finished.connect(task.deleteLater)
        self._task = task
        task.start()

    def _on_task_done(self, token, payload):
        """后台压完了（GUI 线程回调）：收状态、必要时刷界面。"""
        self._task = None
        self._set_busy(False)
        if token == self._token:
            self._apply_result(payload)
        elif self.src_image is not None:
            # 图还在、只是参数被改过 —— 这次结果作废，别把过期结果摆出来
            # （src_image 为空说明期间已经"清理"过，那就什么都别动）
            self._dirty = True
            self._sync_hint()
            self.result_label.setText(STALE_PLACEHOLDER)
            if not self.out_bytes:
                self.result_preview.setPixmap(QPixmap())
                self.result_preview.setText(STALE_PLACEHOLDER)
        if self._rerun:
            self._rerun = False
            self._start_compress()

    def _do_compress(self):
        """同步压缩一次并立刻刷新界面。

        界面按钮走 _start_compress()（后台线程）；这里保留同步版本，供自动化
        测试和"必须马上拿到结果"的调用方使用，计算逻辑与后台完全同一份
        （都调 compute()）。
        """
        if self.src_image is None:
            self.statusBar().showMessage("请先选择图片", 3000)
            return
        self._token += 1                     # 让后台还在跑的那次结果作废
        payload = self.compute(self.src_image, *self._compress_args())
        payload["orig_size"] = self.orig_size
        self._set_busy(False)
        self._apply_result(payload)

    def _set_busy(self, busy):
        """压缩进行中的界面状态（按钮文字 / 提示）。

        压缩期间按钮**保持可用**：用户改完参数可以直接再点一次，这次不排队，
        只记个标记，等当前这次算完再按最新参数重来（见 _start_compress）。
        """
        self._busy = busy
        self.compress_btn.setEnabled(self.src_image is not None)
        self.compress_btn.setText("重新压缩" if busy else "开始压缩")
        if busy:
            self.save_btn.setEnabled(False)
            self.result_label.setText(BUSY_PLACEHOLDER)

    def _apply_result(self, payload):
        """把一次压缩结果刷到界面（后台线程与同步调用共用这一份）。"""
        if not payload.get("ok"):
            err = payload.get("error") or "未知错误"
            self.out_bytes = b""
            self._dirty = True
            self.save_btn.setEnabled(False)
            self._sync_hint()
            self.result_label.setText("压缩失败：%s" % err)
            self.statusBar().showMessage("压缩失败：%s" % err, 5000)
            return False

        data = payload["data"]
        orig = payload.get("orig_size", self.orig_size)
        self.out_bytes = data
        self.out_ext = payload["ext"]
        self._dirty = False
        self._sync_hint()
        self.save_btn.setEnabled(True)

        # 结果预览用压缩后的真实像素：JPEG 掉不掉色、WebP 糊不糊，一眼看得出
        raw, pw, ph = payload["preview"], payload["pw"], payload["ph"]
        if raw:
            self.result_preview.setPixmap(self._pixmap_from_raw(raw, pw, ph))

        saved = orig - len(data)
        percent = (saved * 100.0 / orig) if orig else 0.0
        notes = list(payload["notes"])
        if saved >= 0:
            headline = "原图 %s → 压缩后 %s，省了 %s（%.0f%%）" % (
                human_size(orig), human_size(len(data)),
                human_size(saved), percent)
        else:
            headline = "原图 %s → 压缩后 %s，反而大了 %s" % (
                human_size(orig), human_size(len(data)), human_size(-saved))
            notes.append("原图已是高效编码，可试试改输出格式为 WebP 或调低质量")
        self.result_label.setText(
            "%s\n输出：%s ・ %d × %d 像素\n%s"
            % (headline, self.out_ext.lstrip(".").upper(),
               payload["width"], payload["height"],
               "\n".join("· " + n for n in notes) if notes else ""))
        self.statusBar().showMessage(headline, 5000)
        return True

    def closeEvent(self, event):
        """关窗口前等后台压缩收尾。

        QThread 还在跑就被析构，Qt 会打 "Destroyed while thread is still
        running" 并可能直接 abort；这里等它跑完（大图最多几秒）再关。
        已经跑完的线程 wait() 立刻返回，不会白等。
        """
        task = self._task
        if task is not None:
            task.wait(10000)
            self._task = None
        super().closeEvent(event)

    @staticmethod
    def has_transparency(image):
        """图里是不是真有半透明/全透明像素。

        ⚠ 判据是 alpha 的**最小值 < 255**（存在不是完全不透明的像素）。
        写成"最大值 == 255"就几乎永远为真 —— 任何有一块不透明区域的图都会
        被误判成"没有透明"，转 WebP 时白白丢掉整个 alpha 通道。
        """
        if image.mode != "RGBA":
            return False
        return image.getextrema()[3][0] < 255

    @staticmethod
    def _drop_needless_alpha(image):
        """全不透明的图去掉 alpha 通道：RGB 比 RGBA 小一点，画质没差别。"""
        if image.mode == "RGBA" and image.getextrema()[3][0] == 255:
            return image.convert("RGB")
        return image

    @staticmethod
    def encode_image(image, target, quality, png_reduce=False, png_colors=128):
        """把 PIL 图编码成目标格式的字节，返回 (字节, 提示列表)。

        单独抽成静态方法，方便自动化测试直接验证编码结果。
        """
        notes = []
        buf = io.BytesIO()

        if target == "jpeg":
            # JPEG 没有透明通道：带 alpha 的图直接转 RGB 会把透明区变黑，
            # 所以先铺一层白底再贴上去
            if ToolImageCompressWindow.has_transparency(image):
                background = Image.new("RGB", image.size, (255, 255, 255))
                background.paste(image, mask=image.split()[3])
                image = background
                notes.append("JPEG 不支持透明，透明区域已填成白色")
            else:
                image = image.convert("RGB")
            image.save(buf, format="JPEG", quality=quality,
                       optimize=True, progressive=True)
        elif target == "webp":
            # WebP 支持 alpha，就不铺白底；本来就全不透明的话去掉通道更小
            image = ToolImageCompressWindow._drop_needless_alpha(image)
            image.save(buf, format="WEBP", quality=quality, method=6)
        else:  # png
            if png_reduce:
                # 减色：转 P 模式（自适应调色板），有透明的话得保住 alpha
                has_alpha = ToolImageCompressWindow.has_transparency(image)
                quantized = image.convert(
                    "RGBA" if has_alpha else "RGB",
                    palette=Image.Palette.ADAPTIVE, colors=png_colors)
                quantized = quantized.convert(
                    "P", palette=Image.Palette.ADAPTIVE, colors=png_colors)
                quantized.save(buf, format="PNG", optimize=True)
                notes.append("PNG 已减色到最多 %d 色（有损，放大会有色块）" % png_colors)
            else:
                # PNG 是无损格式，"压缩"主要靠上面的缩放；顺手去掉多余 alpha
                ToolImageCompressWindow._drop_needless_alpha(image).save(
                    buf, format="PNG", optimize=True)
        return buf.getvalue(), notes

    @staticmethod
    def compute(image, target, quality, max_edge, png_reduce, png_colors, note=""):
        """纯计算：缩图 → 编码 → 出预览。返回 dict，全程不碰任何界面。

        抽成静态方法的两个理由：① 后台线程里跑它，界面才不会卡；② 自动化
        测试可以直接验编码结果，不用起窗口。

        返回的 preview 是预览图的**裸 RGBA 字节**而不是 QPixmap —— QPixmap
        只能在 GUI 线程创建，跨线程只能传字节，GUI 侧一次内存拷贝即可成图。
        """
        out_img = downscale_to_fit(image, max_edge)
        data, notes = ToolImageCompressWindow.encode_image(
            out_img, target, quality, png_reduce, png_colors)
        if note:
            notes.insert(0, note)
        raw, pw, ph = ToolImageCompressWindow._preview_raw(
            out_img, (RESULT_BOX_W - 8, RESULT_BOX_H - 8))
        return {"ok": True, "data": data, "notes": notes,
                "width": out_img.width, "height": out_img.height,
                "ext": FORMAT_EXT[target], "preview": raw, "pw": pw, "ph": ph}

    @staticmethod
    def _preview_raw(image, box):
        """把图缩到 box 以内，返回 (裸 RGBA 字节, 宽, 高)。

        为什么要先缩再转字节：整图 PNG 编码是最慢的一步（4000×3000 要好几
        秒），而预览框最大也就 300 多像素，缩完再取字节是毫秒级。
        """
        img = image
        if img.width > box[0] or img.height > box[1]:
            img = image.copy()
            img.thumbnail(box, Image.Resampling.LANCZOS)   # 等比，只缩不放
        img = img.convert("RGBA")
        return img.tobytes("raw", "RGBA"), img.width, img.height

    @staticmethod
    def _pixmap_from_raw(raw, width, height):
        """裸 RGBA 字节 -> QPixmap（GUI 线程里一次内存拷贝）。"""
        return QPixmap.fromImage(
            QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888))

    # ===================== 保存 / 清理 =====================

    def _default_name(self):
        stem = os.path.splitext(os.path.basename(self.src_path))[0] or "image"
        return "%s_compressed%s" % (stem, self.out_ext)

    def _save_as(self):
        if not self.out_bytes:
            self.statusBar().showMessage("还没有压缩结果", 3000)
            return
        ext = self.out_ext.lstrip(".").upper()
        path, _filter = QFileDialog.getSaveFileName(
            self, "保存压缩后的图片", self._default_name(),
            "%s 图片 (*%s);;所有文件 (*)" % (ext, self.out_ext))
        if not path:
            return
        if not path.lower().endswith(self.out_ext):
            path += self.out_ext
        if self.write_result(path):
            self.statusBar().showMessage("已保存：%s" % path, 4000)

    def write_result(self, path):
        """把压缩结果写到磁盘；返回是否成功。"""
        if not self.out_bytes:
            return False
        try:
            with open(path, "wb") as f:
                f.write(self.out_bytes)
        except OSError as exc:
            self.statusBar().showMessage("保存失败：%s" % exc, 5000)
            return False
        return True

    def _do_clear(self):
        self.src_path = ""
        self.src_format = ""
        self.src_note = ""
        self.src_image = None
        self.orig_size = 0
        self.out_bytes = b""
        # 清理也把版本号推一格：正在后台跑的那次结果回来时会被丢掉，
        # 不会把已清理的界面又"填"上一个旧结果
        self._token += 1
        self._rerun = False
        self._dirty = True
        self._set_busy(False)
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText("点击「选择图片」后在此预览")
        self.result_preview.setPixmap(QPixmap())
        self.result_preview.setText(RESULT_PLACEHOLDER)
        self.result_label.setText("")
        self.info_label.setText(INFO_PLACEHOLDER)
        self.compress_btn.setEnabled(False)
        self.save_btn.setEnabled(False)
        self._sync_controls()
        self._sync_hint()
        self.statusBar().showMessage("已清理", 3000)
