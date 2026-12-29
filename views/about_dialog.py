#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""「关于」对话框：介绍项目是什么、能干什么。

内容分两块：
- 上半：logo + 名称 + 版本 + 一句话定位
- 下半：功能清单（接口调试 / 效率工具两块），逐条列

⚠️ **功能清单要跟实际有的对得上** —— 写了个没有的功能比不写更糟。
`TOOL_GROUPS` 跟主窗口「工具」菜单里的项一一对应（那边加了新的，
这里也得同步加）。
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,QVBoxLayout, QWidget,
)

from utils import theme
from utils.icon_util import get_logo_icon
from utils.constant_util import APP_VERSION

APP_NAME = "HttpTools"
APP_TAGLINE = "轻量级HTTP接口调试与开发效率工具箱"

# 联系方式：官网下面紧跟着列（第一项是官网，后面是问题反馈渠道）
WEBSITE = "https://www.httptools.me"
GITHUB = "https://github.com/freehttpshell/HttpTools"
GITEE = "https://gitee.com/freehttpshell/HttpTools"
CONTACT_MAIL = "httptools@outlook.com"

# 功能分组：(小标题, [(功能名, 一句话说明), ...])
FEATURE_GROUPS = [
    ("接口调试", [
        ("请求管理", "按目录组织请求，支持增删改查、拖拽移动、复制"),
        ("多标签页", "同时开多个请求页，右键可批量关闭"),
        ("完整参数编辑", "Query / Header / Cookie / Body / 认证，表格化编辑"),
        ("多种请求体", "form-data、x-www-form-urlencoded、JSON、原始文本"),
        ("响应查看", "状态码、耗时、大小、响应头，Body 语法高亮"),
        ("响应格式化", "HTML 响应可按 JSON / HTML / XML / TEXT 切换排版"),
        ("图片预览", "图片响应直接渲染，可另存为文件"),
        ("CURL 导出", "一键生成 CURL 命令，方便贴到终端复现"),
        ("接口文档导出", "选中目录导出 Markdown 接口文档，含参数说明表"),
        ("全局配置", "全局 Header / Cookie，请求时自动添加,可禁用启用"),
        ("数据导出导入", "选中目录导出 JSON 文件，导入 JSON 文件"),
        ("Swagger", "支持导入 Swagger2 JSON 文件"),
        ("历史请求", "查看最近500次历史请求,可重复发送"),
    ]),
    ("效率工具", [
        ("JSON格式化", "美化、压缩、语法高亮、字段树查看"),
        ("XML格式化", "排版缩进、语法高亮，注释和声明原样保留"),
        ("HTML格式化", "排版缩进、语法高亮、一键删标签取正文"),
        ("URL编码解码", "encode / decode 双向转换"),
        ("Base64编码解码", "字符串与 Base64 互转"),
        ("Base64图片互转", "图片与 Base64 字符串互转"),
        ("Unicode中文互转", "中文与 Unicode 转义互转"),
        ("乱码转中文", "把日志中的 \\xNN 字节与 \\uNNNN 码点还原成中文"),
        ("图片压缩", "调整质量、尺寸、格式"),
        ("图片转ICO", "单张图片生成多尺寸 Windows 图标"),
        ("生成二维码", "文本或网址生成二维码图片"),
        ("字符串加密", "MD5 / SHA / Base64 编码与摘要"),
        ("日期时间转换", "时间戳与日期互转，含时区"),
        ("生成随机密码", "按长度与字符集生成强密码"),
        ("文件信息检测", "按文件头判断真实类型"),
        ("一列数据排序", "文本按行排序、去重、去空行"),
        ("二列数据对比", "两列文本逐行比对差异"),
        ("CodeReview", "Patience 算法并排对比，中间色带连接差异块，"
                       "行内字符级高亮，支持差异导航"),
        ("局域网文件互传", "起一个局域网 HTTP 服务，手机/电脑浏览器即可"
                       "互传文件，上传带进度、网页文件在线预览"),
        ("JWT生成和解析", "HS/RS 签发与校验；解析区分仅解码与验签，"
                       "时间字段自动换算北京时间"),
    ]),
]

# 快捷键说明
SHORTCUTS = [
    ("Ctrl+N", "新建请求"),
    ("Ctrl+Shift+N", "新建目录"),
    ("Ctrl+S", "保存当前请求"),
    ("Ctrl+Enter", "发送请求"),
    ("F5", "刷新左侧目录树"),
    ("Ctrl+.", "打开设置"),
    ("Ctrl+W", "关闭当前标签"),
    ("Ctrl+F", "查找响应 Body 内容"),
    ("Ctrl+H", "关于 HttpTools"),
]

_STYLE_GROUP_TITLE = "color:#3A4557;background:transparent;"
_STYLE_ITEM_NAME = "color:#1F2430;background:transparent;"
_STYLE_ITEM_DESC = "color:#7C8DA6;background:transparent;"
_STYLE_GROUP_TITLE_DARK = "color:#E6E9EF;background:transparent;"
_STYLE_ITEM_NAME_DARK = "color:#E6E9EF;background:transparent;"
_STYLE_ITEM_DESC_DARK = "color:#8E99AB;background:transparent;"


class AboutDialog(QDialog):
    """关于页。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于 %s" % APP_NAME)
        self.setModal(True)
        self.resize(560, 620)
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 顶部：logo + 名称 + 版本 ------------------------------
        header = QWidget()
        header.setObjectName("aboutHeader")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 18, 20, 18)
        hl.setSpacing(14)

        logo = QLabel()
        # logo.png 原图是 200x200 的正方形；QLabel 不锁尺寸的话，
        # 布局/高 DPI 缩放可能把它拉成长条 —— 固定成正方形 + 居中，
        # 保证任何环境下都是方的。
        logo.setFixedSize(80, 80)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setPixmap(get_logo_icon().pixmap(80, 80))
        hl.addWidget(logo)

        title_box = QVBoxLayout()
        title_box.setSpacing(4)

        # 名称 + 版本号同一行：版本号跟在名称右边一点，底边对齐看着像同一基线
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)

        title = QLabel(APP_NAME)
        tf = title.font()
        tf.setBold(True)
        tf.setPointSize(15)
        title.setFont(tf)
        title.setObjectName("aboutTitle")
        title_row.addWidget(title, 0, Qt.AlignmentFlag.AlignBottom)

        version = QLabel("版本 %s" % APP_VERSION)
        version.setObjectName("aboutVersion")
        vf = version.font()
        vf.setPointSize(10)
        version.setFont(vf)
        title_row.addWidget(version, 0, Qt.AlignmentFlag.AlignBottom)
        title_row.addStretch(1)
        title_box.addLayout(title_row)

        tagline = QLabel(APP_TAGLINE)
        tagline.setObjectName("aboutTagline")
        tagline.setWordWrap(True)
        gf = tagline.font()
        gf.setPointSize(10)                  # 比默认字号大一号
        tagline.setFont(gf)
        title_box.addWidget(tagline)

        # 官网 + 问题反馈渠道：一行一条，行距收紧，紧贴官网下面显示
        title_box.addWidget(self._info_label(
            '官网：<a href="%s">%s</a>' % (WEBSITE, WEBSITE)))

        contact_box = QVBoxLayout()
        contact_box.setSpacing(1)
        contact_box.addWidget(self._info_label(f'GitHub地址：<a href="{GITHUB}">%s</a' % GITHUB))
        contact_box.addWidget(self._info_label(f'gitee地址：<a href="{GITEE}">%s</a' % GITEE))
        contact_box.addWidget(self._info_label(
            '问题反馈邮箱：<a href="mailto:%s">%s</a>' % (CONTACT_MAIL, CONTACT_MAIL)))
        title_box.addLayout(contact_box)

        hl.addLayout(title_box, 1)
        root.addWidget(header)

        # ---- 中部：功能清单（可滚动）--------------------------------
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 16, 20, 16)
        bl.setSpacing(14)

        for gi, (group_title, items) in enumerate(FEATURE_GROUPS):
            if gi:
                bl.addSpacing(4)
            bl.addWidget(self._group_title(group_title))
            for name, desc in items:
                bl.addWidget(self._feature_row(name, desc))

        bl.addSpacing(4)
        bl.addWidget(self._group_title("快捷键"))
        grid = QWidget()
        gl = QVBoxLayout(grid)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(4)
        for i, (key, what) in enumerate(SHORTCUTS):
            gl.addWidget(self._shortcut_row(key, what, i % 2 == 0))
        bl.addWidget(grid)

        bl.addStretch(1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(body)
        root.addWidget(self._scroll, 1)

        # ---- 底部：关闭按钮 -----------------------------------------
        footer = QWidget()
        footer.setObjectName("aboutFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(20, 12, 20, 12)
        fl.addStretch(1)
        btn = QPushButton("关闭")
        btn.setFixedWidth(90)
        btn.clicked.connect(self.accept)
        fl.addWidget(btn)
        root.addWidget(footer)

        self._enable_copy()
        self._refresh_theme()

    # ------------------------------------------------------------ 部件

    def _enable_copy(self):
        """页面上所有文字都能鼠标选中复制。

        ⚠️ 要在原有 flags 上「或」，不能直接赋值 —— 官网/邮箱那几行带
        LinksAccessibleByMouse，覆盖掉链接就点不开了。
        """
        want = (Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        for label in self.findChildren(QLabel):
            label.setTextInteractionFlags(label.textInteractionFlags() | want)
            label.setCursor(Qt.CursorShape.IBeamCursor)

    @staticmethod
    def _info_label(html):
        """官网 / 联系方式这类文字行：可点链接，配色跟版本号一致。"""
        label = QLabel(html)
        label.setObjectName("aboutVersion")  # 复用版本号样式，自动适配明暗主题
        f = label.font()
        f.setPointSize(10)                   # 比默认字号大一号，看着清楚
        label.setFont(f)
        label.setOpenExternalLinks(True)     # 点击自动打开浏览器 / 邮件客户端
        label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        return label

    @staticmethod
    def _group_title(text):
        label = QLabel(text)
        f = label.font()
        f.setBold(True)
        label.setFont(f)
        label.setObjectName("aboutGroupTitle")
        return label

    @staticmethod
    def _feature_row(name, desc):
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        dot = QLabel("•")
        dot.setObjectName("aboutDot")
        dot.setFixedWidth(10)
        lay.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        name_label = QLabel(name)
        name_label.setObjectName("aboutItemName")
        name_label.setFixedWidth(96)
        name_label.setWordWrap(True)
        lay.addWidget(name_label, 0, Qt.AlignmentFlag.AlignTop)
        desc_label = QLabel(desc)
        desc_label.setObjectName("aboutItemDesc")
        desc_label.setWordWrap(True)
        lay.addWidget(desc_label, 1)
        return row

    @staticmethod
    def _shortcut_row(key, what, alt):
        row = QWidget()
        row.setObjectName("aboutShortcutAlt" if alt else "aboutShortcut")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(10)
        k = QLabel(key)
        k.setObjectName("aboutKey")
        k.setFixedWidth(88)
        k.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(k)
        w = QLabel(what)
        w.setObjectName("aboutItemDesc")
        lay.addWidget(w)
        return row

    # ------------------------------------------------------------ 主题

    def _refresh_theme(self):
        """按当前主题重刷配色。

        顶部/底部是自绘背景的（不走 QPalette），文字颜色也得自己管。
        """
        dark = theme.is_dark()
        self.setStyleSheet(self._build_qss(dark))
        for label in self.findChildren(QLabel):
            name = label.objectName()
            if name == "aboutGroupTitle":
                label.setStyleSheet(
                    _STYLE_GROUP_TITLE_DARK if dark else _STYLE_GROUP_TITLE)
            elif name == "aboutItemName":
                label.setStyleSheet(
                    _STYLE_ITEM_NAME_DARK if dark else _STYLE_ITEM_NAME)
            elif name == "aboutItemDesc":
                label.setStyleSheet(
                    _STYLE_ITEM_DESC_DARK if dark else _STYLE_ITEM_DESC)

    @staticmethod
    def _build_qss(dark):
        if dark:
            return """
            QWidget { background:#1E2229; color:#E6E9EF; }
            QWidget#aboutHeader { background:#232830; }
            QWidget#aboutFooter { background:#232830; }
            QLabel#aboutTitle { color:#F2F5FA; }
            QLabel#aboutVersion { color:#8E99AB; }
            QLabel#aboutTagline { color:#B6BFCD; }
            QLabel#aboutDot { color:#5B8DEF; }
            QLabel#aboutKey {
                color:#E6E9EF; background:#2E343D; border-radius:3px;
                padding:2px 4px;
            }
            QWidget#aboutShortcut { background:transparent; }
            QWidget#aboutShortcutAlt { background:#232830; border-radius:3px; }
            QPushButton {
                background:#5B8DEF; color:#FFFFFF; border:none;
                border-radius:4px; padding:6px 12px;
            }
            QPushButton:hover { background:#4B7BE0; }
            QScrollArea { border:none; background:#1E2229; }
            QScrollBar:vertical {
                background:transparent; width:10px; margin:0;
            }
            QScrollBar::handle:vertical {
                background:#3A414D; border-radius:5px; min-height:30px;
            }
            QScrollBar::handle:vertical:hover { background:#4A5464; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height:0px;
            }
            """
        return """
        QWidget { background:#FFFFFF; color:#1F2430; }
        QWidget#aboutHeader { background:#F7F9FC; }
        QWidget#aboutFooter { background:#F7F9FC; }
        QLabel#aboutTitle { color:#1F2430; }
        QLabel#aboutVersion { color:#1F2430; }
        QLabel#aboutTagline { color:#1F2430; }
        QLabel#aboutDot { color:#5B8DEF; }
        QLabel#aboutKey {
            color:#3A4557; background:#EEF1F6; border-radius:3px;
            padding:2px 4px;
        }
        QWidget#aboutShortcut { background:transparent; }
        QWidget#aboutShortcutAlt { background:#F5F7FA; border-radius:3px; }
        QPushButton {
            background:#5B8DEF; color:#FFFFFF; border:none;
            border-radius:4px; padding:6px 12px;
        }
        QPushButton:hover { background:#4B7BE0; }
        QScrollArea { border:none; background:#FFFFFF; }
        QScrollBar:vertical {
            background:transparent; width:10px; margin:0;
        }
        QScrollBar::handle:vertical {
            background:#C3CEDD; border-radius:5px; min-height:30px;
        }
        QScrollBar::handle:vertical:hover { background:#A9B8CC; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
            height:0px;
        }
        """
