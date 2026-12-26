# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""图片转 ICO 工具窗口。

把一张图片转成 10 种标准档位的 ICO 图标（16~256），每个档位一张独立预览、
一个独立的保存按钮，另有「全部保存」按钮一次性写到一个文件夹里。

输入格式：凡是 Pillow 解得出像素的常见位图都能转（PNG / JPG / BMP / GIF /
WEBP / TIFF / ICO / TGA / JP2 / PNM / PCX / XBM）。输出统一是 ICO —— ICO 内部
只允许 BMP(DIB) 与 PNG 两种条目，所以输入是什么格式其实无关紧要，我们要的
只是"像素"。

界面布局：
    左上角 —— 原图预览
    右侧   —— 选择图片 / 开始转换 / 清理 / 全部保存
    下方   —— 转换结果（每个尺寸一张卡片：缩略图 + 保存按钮）
"""
import io
import os

from PIL import Image

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QMainWindow, QPushButton, QScrollArea, QVBoxLayout, QWidget
)


# 读图 / 摘 iCCP 这些公共逻辑在 utils/image_util.py（图片压缩工具也用它）。
# 这里仍然以同名导入，`views.tool_pngtoico_window.strip_png_iccp` 依旧可用。
from utils.image_util import load_image, strip_png_iccp  # noqa: F401

# ===================== 可自行修改的配置 =====================

# 允许选择的输入格式（文件对话框过滤器）。判断能不能转看的是 Pillow 能不能
# 解码，而不是这个列表 —— 列表只影响对话框里默认能不能选中该文件。
IMAGE_EXTS = [
    "png", "jpg", "jpeg", "jfif", "bmp", "gif", "webp", "tif", "tiff",
    "ico", "tga", "jp2", "ppm", "pgm", "pbm", "pcx", "xbm",
]
FILE_FILTER_IMAGES = ";;".join([
    "图片文件 (%s)" % " ".join("*." + e for e in IMAGE_EXTS),
    "PNG 图片 (*.png)",
    "JPEG 图片 (*.jpg *.jpeg *.jfif)",
    "图标 (*.ico)",
    "所有文件 (*)",
])
# ICO 标准档位（Windows 图标规范里的常用尺寸，256 是 ICO 格式的上限）
ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]

# 原图预览框边长（像素）；结果区每张缩略图的展示框边长
PREVIEW_BOX = 224
THUMB_BOX = 76

# 顶部两个分组框共用的内边距：两边一致，内容顶边才会在同一条水平线上
GROUP_MARGIN_LEFT = 12
GROUP_MARGIN_TOP = 14
GROUP_MARGIN_BOTTOM = 12

# 操作区按钮的统一尺寸
BUTTON_WIDTH = 140
BUTTON_HEIGHT = 36

# 未选图时"文件信息"的占位提示
INFO_PLACEHOLDER = "未选择图片（选择图片后这里显示文件名与原始尺寸）"

# 结果卡片一行放几个
RESULT_COLUMNS = 2

# 小于等于这个档位写成传统 BMP(DIB) 条目，更大的写 PNG 条目。
# 依据微软 ICO 规范：PNG 压缩条目从 Vista 才开始支持，且建议只用于
# 256×256；其余档位用 BMP 兼容性最好（老程序 / 老系统的图标解析器
# 不一定认 PNG 条目）。
DIB_MAX_SIZE = 64

class ToolPngToIcoWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("图片转ICO")
        self.setGeometry(240, 120, 880, 700)

        self.src_path = ""            # 当前选中的图片路径
        self.src_format = ""          # 原图格式（PNG/JPG/GIF...，显示在信息区）
        self.src_note = ""            # 多帧/多尺寸图的说明（见 _pick_frame_note）
        self.src_image = None         # 原图（PIL，已补成正方形的 RGBA）
        self.src_padded = False       # 原图不是正方形、补过透明边
        self.results = {}             # {尺寸: ICO 文件字节}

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

        # ---- 上：左边原图预览 + 右边操作区 ----
        # 两边都包在 QGroupBox 里：标题条画在框**内部**，两框的上边距又一致，
        # 于是"预览图顶边"和"第一个按钮顶边"落在同一条水平线上（原来是裸
        # 标签 + 裸按钮，标签占掉一行高度，右边整体比左边高出一截）。
        top = QHBoxLayout()
        top.setSpacing(12)

        preview_group = QGroupBox("原图预览")
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                          GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        preview_layout.setSpacing(0)
        self.preview_label = QLabel("点击「选择图片」后在此预览")
        self.preview_label.setFixedSize(PREVIEW_BOX, PREVIEW_BOX)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setStyleSheet(
            "QLabel { background-color: #F5F5F5; border: 1px solid #D0D0D0; color: #888888; }")
        preview_layout.addWidget(self.preview_label)
        preview_layout.addStretch()
        top.addWidget(preview_group)

        action_group = QGroupBox("操作")
        action_layout = QHBoxLayout(action_group)
        action_layout.setContentsMargins(GROUP_MARGIN_LEFT, GROUP_MARGIN_TOP,
                                         GROUP_MARGIN_LEFT, GROUP_MARGIN_BOTTOM)
        action_layout.setSpacing(18)

        # 按钮列：宽度统一、左对齐、自顶向下排（末尾 stretch 保证不被拉开）
        btn_col = QVBoxLayout()
        btn_col.setSpacing(10)

        self.pick_btn = QPushButton("选择图片")
        self.pick_btn.clicked.connect(self._select_image)

        self.convert_btn = QPushButton("开始转换")
        self.convert_btn.setEnabled(False)
        self.convert_btn.clicked.connect(self._do_convert)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.clicked.connect(self._do_clear)

        self.save_all_btn = QPushButton("全部保存")
        self.save_all_btn.setEnabled(False)
        self.save_all_btn.clicked.connect(self._save_all)

        for btn in (self.pick_btn, self.convert_btn, self.clear_btn, self.save_all_btn):
            btn.setFixedWidth(BUTTON_WIDTH)
            btn.setMinimumHeight(BUTTON_HEIGHT)
            btn_col.addWidget(btn)
        btn_col.addStretch()
        action_layout.addLayout(btn_col)

        # 文件信息列：顶边和第一个按钮齐平，占满右侧余下宽度
        info_col = QVBoxLayout()
        info_col.setSpacing(6)
        self.info_label = QLabel(INFO_PLACEHOLDER)
        self.info_label.setWordWrap(True)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        info_col.addWidget(self.info_label)
        info_col.addStretch()
        action_layout.addLayout(info_col, 1)

        top.addWidget(action_group, 1)
        main.addLayout(top)

        # ---- 下：转换结果（可滚动） ----
        result_group = QGroupBox("转换结果（每个尺寸都能单独保存成 .ico 文件）")
        result_outer = QVBoxLayout(result_group)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        self.result_layout = QGridLayout(inner)
        self.result_layout.setSpacing(10)
        self.result_layout.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(inner)

        result_outer.addWidget(scroll)
        main.addWidget(result_group, 1)

        self._render_placeholder()

    def _render_placeholder(self, text="点击「开始转换」后，这里会按尺寸列出所有生成的图标"):
        self._clear_result_widgets()
        self.placeholder = QLabel(text)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setStyleSheet("QLabel { color: #888888; padding: 30px; }")
        self.result_layout.addWidget(self.placeholder, 0, 0, 1, RESULT_COLUMNS)

    def _clear_result_widgets(self):
        """清空结果区（占位提示与所有尺寸卡片）。"""
        self.placeholder = None
        while self.result_layout.count():
            item = self.result_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    # ===================== 选择 / 载入图片 =====================

    def _select_image(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择图片", "", FILE_FILTER_IMAGES)
        if not path:
            return
        if self.load_source(path):
            self._do_convert()

    def load_source(self, path):
        """载入图片并刷新预览（供选择文件与自动化测试共用）。

        不挑格式：能解码成像素的位图都能转（PNG/JPG/BMP/GIF/WEBP/TIFF/ICO/
        TGA/JP2/...），因为 ICO 内部只认 BMP 与 PNG 两种条目，输入是什么
        格式无所谓。

        载入时顺手做两件事：
          1. 多帧图（动图 GIF/WEBP、多页 TIFF、多尺寸 ICO）只取一帧 ——
             取"信息量最大"的那张：ICO 取最大尺寸那一档，其余取第 1 帧；
          2. 补成正方形 —— ICO 必须是正方形，非正方形原图按比例居中、四周补
             透明边（直接拉伸会把图标压扁/拉长，裁掉又会丢内容）。

        返回是否载入成功。
        """
        try:
            img, src_format, note = load_image(path)
        except (OSError, ValueError, TypeError) as exc:
            self.statusBar().showMessage("无法识别的图片：%s" % exc, 4000)
            return False

        self.src_path = path
        self.src_format = src_format
        self.src_note = note
        orig_w, orig_h = img.size
        self.src_padded = orig_w != orig_h
        if self.src_padded:
            side = max(orig_w, orig_h)
            canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            canvas.paste(img, ((side - orig_w) // 2, (side - orig_h) // 2))
            img = canvas
        self.src_image = img

        self._show_preview()
        self.convert_btn.setEnabled(True)
        self.info_label.setText(
            "文件：%s\n格式：%s\n原图：%d × %d 像素%s%s"
            % (os.path.basename(path), self.src_format, orig_w, orig_h,
               "（非正方形，已居中补透明边）" if self.src_padded else "",
               ("\n" + note) if note else "")
        )
        self.statusBar().showMessage(
            "已选择：%s（%s，%d × %d）"
            % (os.path.basename(path), self.src_format, orig_w, orig_h), 4000)
        return True

    @staticmethod
    def _pick_frame_note(raw):
        """多帧/多尺寸图的说明文字（已挪到 utils/image_util.frame_note）。"""
        from utils.image_util import frame_note
        return frame_note(raw)

    def _show_preview(self):
        pixmap = self._pixmap_from_png(self._png_bytes(self.src_image))
        if pixmap is None:
            return
        self.preview_label.setPixmap(pixmap.scaled(
            PREVIEW_BOX, PREVIEW_BOX,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    # ===================== 转换 =====================

    def _do_convert(self):
        if self.src_image is None:
            self.statusBar().showMessage("请先选择图片", 3000)
            return

        self._clear_result_widgets()
        self.results = {}
        try:
            for index, size in enumerate(ICO_SIZES):
                icon = self._downscale_to_square(self.src_image, size)
                self.results[size] = self._encode_ico(icon, size)
                self._add_result_card(index, size, icon)
        except (OSError, ValueError) as exc:
            self.results = {}
            self._render_placeholder("转换失败：%s" % exc)
            self.save_all_btn.setEnabled(False)
            self.statusBar().showMessage("转换失败：%s" % exc, 5000)
            return

        self.save_all_btn.setEnabled(True)
        self.statusBar().showMessage(
            "转换完成，共 %d 个尺寸（16 ~ 256），每张都能单独保存" % len(self.results), 4000)

    def _add_result_card(self, index, size, icon):
        """给一个尺寸生成一张卡片：缩略图 + 保存按钮。"""
        card = QGroupBox("%d × %d" % (size, size))
        row = QHBoxLayout(card)
        row.setSpacing(8)

        thumb = QLabel()
        thumb.setFixedSize(THUMB_BOX, THUMB_BOX)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setStyleSheet("QLabel { background-color: #F5F5F5; border: 1px solid #D8D8D8; }")
        thumb.setToolTip("%d × %d 像素" % (size, size))
        pixmap = self._pixmap_from_png(self._png_bytes(icon))
        if pixmap is not None:
            # 小图标放大时用平滑插值，观感更接近真实显示效果
            thumb.setPixmap(pixmap.scaled(
                THUMB_BOX - 8, THUMB_BOX - 8,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        row.addWidget(thumb)

        col = QVBoxLayout()
        col.setSpacing(6)
        label = QLabel("%d × %d 像素" % (size, size))
        save_btn = QPushButton("保存")
        save_btn.setFixedWidth(110)
        save_btn.setMinimumHeight(28)
        save_btn.clicked.connect(lambda _checked=False, s=size: self._save_one(s))
        col.addWidget(label)
        col.addWidget(save_btn)
        col.addStretch()
        row.addLayout(col, 1)

        self.result_layout.addWidget(card, index // RESULT_COLUMNS, index % RESULT_COLUMNS)

    @staticmethod
    def _downscale_to_square(image, size):
        """把正方形原图缩到 size×size。

        大图一步缩到 16×16 会出现严重采样混叠（细线丢失、边缘发脏），
        所以先逐级减半到目标的两倍以内，再用 LANCZOS 缩到位 —— 图标类
        工具都这么做，小尺寸下肉眼差别很明显。
        """
        img = image
        while img.width > size * 2:
            img = img.resize((img.width // 2, img.height // 2),
                             Image.Resampling.LANCZOS)
        if img.size != (size, size):
            img = img.resize((size, size), Image.Resampling.LANCZOS)
        return img

    @staticmethod
    def _encode_ico(image, size):
        """把（已经是 size×size 的）图编码成只含这一档位的 ICO 字节。"""
        buf = io.BytesIO()
        kwargs = {}
        if size <= DIB_MAX_SIZE:
            kwargs["bitmap_format"] = "bmp"   # 传统 DIB 条目，兼容性最好
        image.save(buf, format="ICO", sizes=[(size, size)], **kwargs)
        return buf.getvalue()

    @staticmethod
    def _png_bytes(image):
        """预览用：把 PIL 图编码成 PNG 字节（Qt 直接读 PNG 最稳）。"""
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue()

    @staticmethod
    def _pixmap_from_png(data):
        pixmap = QPixmap()
        if not pixmap.loadFromData(data, "PNG"):
            return None
        return pixmap

    # ===================== 保存 =====================

    def _default_name(self, size):
        """默认文件名：原图名 + 尺寸，例如 logo_32x32.ico。"""
        stem = os.path.splitext(os.path.basename(self.src_path))[0] or "icon"
        return "%s_%dx%d.ico" % (stem, size, size)

    def _save_one(self, size):
        data = self.results.get(size)
        if not data:
            self.statusBar().showMessage("还没有 %d×%d 的转换结果" % (size, size), 3000)
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, "保存 %d × %d 的图标" % (size, size),
            self._default_name(size), "ICO 图标 (*.ico)")
        if not path:
            return
        if not path.lower().endswith(".ico"):
            path += ".ico"
        if self.write_ico(path, size):
            self.statusBar().showMessage("已保存：%s" % path, 4000)

    def _save_all(self):
        """把 10 个尺寸各写成一个 .ico 文件，落到用户选的文件夹里。"""
        if not self.results:
            self.statusBar().showMessage("还没有转换结果", 3000)
            return
        folder = QFileDialog.getExistingDirectory(self, "选择保存文件夹")
        if not folder:
            return

        saved, failed = 0, []
        for size in ICO_SIZES:
            path = os.path.join(folder, self._default_name(size))
            if self.write_ico(path, size, quiet=True):
                saved += 1
            else:
                failed.append("%dx%d" % (size, size))

        if failed:
            self.statusBar().showMessage(
                "已保存 %d 个，失败 %d 个（%s）" % (saved, len(failed), "、".join(failed)), 5000)
        else:
            self.statusBar().showMessage("已保存 %d 个 ICO 到：%s" % (saved, folder), 5000)

    def write_ico(self, path, size, quiet=False):
        """把某个尺寸的 ICO 字节写到磁盘；返回是否成功。"""
        data = self.results.get(size)
        if not data:
            if not quiet:
                self.statusBar().showMessage("还没有 %d×%d 的转换结果" % (size, size), 3000)
            return False
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError as exc:
            if not quiet:
                self.statusBar().showMessage("保存失败：%s" % exc, 5000)
            return False
        return True

    # ===================== 清理 =====================

    def _do_clear(self):
        self.src_path = ""
        self.src_format = ""
        self.src_note = ""
        self.src_image = None
        self.src_padded = False
        self.results = {}
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText("点击「选择图片」后在此预览")
        self.info_label.setText(INFO_PLACEHOLDER)
        self.convert_btn.setEnabled(False)
        self.save_all_btn.setEnabled(False)
        self._render_placeholder()
        self.statusBar().showMessage("已清理", 3000)
