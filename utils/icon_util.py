#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""图标工具。

图标来源分三层，按优先级取用：

1. **Qt 内置标准图标**（_STANDARD_ICONS）：QStyle.StandardPixmap 是 Qt /
   操作系统自带的，随主风格（windowsvista 等）渲染，完全没有版权问题，
   能对应的语义优先走这一层。
2. **resources/theme1/ 下的 PNG**（_ICON_FILES）：标准图标里没有合适
   形状的（齿轮、Cookie、编辑、工具箱…）继续用现成图片。
3. **demo.png 染色兜底**（_FALLBACK_SPEC）：两层都没有的语义，把
   demo.png 染成语义色，保证界面不出现空白格。

保留 get_icon(kind, size) 这个接口，视图层调用方式不变；想回退某一项
只要把 _STANDARD_ICONS 里对应那行删掉即可（PNG 都还留在磁盘上）。"""

import os

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QStyle

from utils.app_paths import app_base_dir

ICON_DIR = "theme1"
FALLBACK_SOURCE = "demo.png"

# 语义 -> 资源文件名。视图层只认语义名，不直接碰文件名。
_ICON_FILES = {
    # 目录
    "folder":         "folder_list.png",     # 树里展示的目录
    "folder_add":     "folder_add.png",      # 新建目录
    "folder_edit":    "folder_edit.png",     # 重命名目录
    "folder_delete":  "folder_delete.png",   # 删除目录

    # 请求：界面上已改用「方法名彩色文字」徽标（见下面的方法徽标段），
    # 原 http_get.png 那组图片已删（commit 删除未使用的图标）

    # 对 HTTP 请求本身的操作（区别于对目录的操作，目录走 folder_* 那组）
    "link_add":       "link_add.png",        # 新建请求（工具栏）
    "link_new":       "link_new.png",        # 新建请求（标签栏右侧 +）
    "link_go":        "link_go.png",         # 打开请求
    "link_edit":      "link_edit.png",       # 重命名请求
    "link_delete":    "link_delete.png",     # 删除请求
    "link_copy":      "link_copy.png",       # 复制请求
    "move":           "move.png",            # 批量移动请求到其它目录
    "windows":        "windows.png",
    "linux":          "linux.png",

    # 全局配置（Header / Cookie）
    "header":         "header.png",         # 全局 Header
    "cookie":         "cookie.png",         # 全局 Cookie

    # 工具栏
    "refresh":        "refresh.png",
    "export":         "export.png",         # 导出 Markdown 接口文档
    "import":         "import.png",          # 导入（Swagger2 等）
    "settings":       "setting.png",         # 设置
    "about":          "about.png",           # 关于
    "help":           "help.png",            # 帮助（工具栏下拉，关于在里面）
    "save":           "save.png",
    "send":           "send.png",
    "start":          "start.png",          # 局域网共享：启动服务
    "stop":           "stop.png",            # 发送中，中断请求
    "expand":         "expand.png",
    "collapse":       "collapse.png",
    "tools":          "tools.png",           # 工具箱（下拉里是各种小工具）
    "history":        "history.png",         # 历史记录

    # 文件对比
    "compare_all":     "file-compare-all.png",
    "compare_diff":    "file-compare-diff.png",
    "compare_equal":   "file-compare-equal.png",
    "compare_left":    "file-compare-left.png",
    "compare_next":    "file-compare-next.png",
    "compare_reload":  "file-compare-reload.png",
    "compare_right":   "file-compare-right.png",
    "compare_up":      "file-compare-up.png",
    "compare_change":  "file-compare-change.png",

}

# 语义 -> Qt 内置标准图标。这些图标由当前 QStyle 提供（Windows 上是
# windowsvista 风格的系统图标），随系统走、无版权风险。
# ⚠️ 目前只保留了「刷新」一项（用户确认保留）；其余语义回退到
# theme1 的 PNG。想把某一项换成标准图标，从下方注释掉的清单里挑
# 一行解开即可（完整清单见 list_standard_icons()）。
_STANDARD_ICONS = {
    # 工具栏
    # "refresh":        QStyle.StandardPixmap.SP_BrowserReload,        # 刷新

    # ---- 备选清单（需要时解开注释）----
    # "folder":         QStyle.StandardPixmap.SP_DirIcon,              # 目录
    # "folder_add":     QStyle.StandardPixmap.SP_FileDialogNewFolder,  # 新建目录
    # "folder_delete":  QStyle.StandardPixmap.SP_TrashIcon,            # 删除目录
    # "link_add":       QStyle.StandardPixmap.SP_FileIcon,             # 新建请求
    # "link_go":        QStyle.StandardPixmap.SP_DialogOpenButton,     # 打开请求
    # "link_delete":    QStyle.StandardPixmap.SP_TrashIcon,            # 删除请求
    # "windows":        QStyle.StandardPixmap.SP_ComputerIcon,         # Windows CURL 页
    # "linux":          QStyle.StandardPixmap.SP_DesktopIcon,          # Linux CURL 页
    # "export":         QStyle.StandardPixmap.SP_ArrowDown,            # 导出（向下）
    # "import":         QStyle.StandardPixmap.SP_ArrowUp,              # 导入（向上）
    # "about":          QStyle.StandardPixmap.SP_MessageBoxInformation,     # 关于
    # "save":           QStyle.StandardPixmap.SP_DialogSaveButton,     # 保存
    # "send":           QStyle.StandardPixmap.SP_MediaPlay,            # 发送
    # "stop":           QStyle.StandardPixmap.SP_MessageBoxCritical,            # 停止
    # "add":            QStyle.StandardPixmap.SP_FileIcon,             # 添加一行
    # "delete":         QStyle.StandardPixmap.SP_TrashIcon,            # 删除当前行
    # "close":          QStyle.StandardPixmap.SP_DialogCloseButton,    # 清空
}

# 没有专门图标的语义：回退到 demo.png 染色，保留原有配色约定
_FALLBACK_SPEC = {
    "request":    {"color": "#5B8DEF", "ratio": 1.0},
    "add":        {"color": "#5FA88B", "ratio": 1.0},
    "delete":     {"color": "#D9646A", "ratio": 1.0},
    "search":     {"color": "#8A94A6", "ratio": 1.0},
    "close":      {"color": "#8A94A6", "ratio": 1.0},
    "settings":   {"color": "#7C8DA6", "ratio": 1.0},
    "copy":       {"color": "#7C8DA6", "ratio": 0.7},
    # 请求/响应区的子标签：目前没有原生图标，先用语义色区分开
    "params":     {"color": "#5B8DEF", "ratio": 0.55},
    "headers":    {"color": "#5FA88B", "ratio": 0.55},
    "body":       {"color": "#E0A458", "ratio": 0.55},
    "auth":       {"color": "#A87BC0", "ratio": 0.55},
    "response_headers": {"color": "#7C8DA6", "ratio": 0.55},
    "cookies":    {"color": "#C99A4E", "ratio": 0.55},
}

_cache = {}


def _base_dir():
    """资源根目录，兼容源码运行与打包（PyInstaller / Nuitka）。"""
    return app_base_dir()


def icon_path(filename):
    return os.path.join(app_base_dir(), "resources", ICON_DIR, filename)


def logo_path():
    """程序 logo（resources/theme1/logo.png），窗口/托盘图标用它。"""
    return os.path.join(app_base_dir(), "resources", ICON_DIR, "logo.png")


def get_logo_icon(size=256):
    """logo 图标。

    QIcon 直接挂原始 PNG（200x200），各尺寸渲染时自动取最接近的，
    不需要预先缩出一堆缓存。
    """
    key = ("__logo__",)
    if key in _cache:
        return _cache[key]
    icon = QIcon(logo_path())
    _cache[key] = icon
    return icon


def get_method_icon(method, size=16):
    """按 HTTP 方法取图标 —— 现在**转发给方法文字徽标**。

    界面已经全部换成彩色方法名文字（GET 绿 / POST 橙 …），原来的
    http_get.png 那组图删掉了。保留这个函数是为了兼容：万一哪里还要
    「按方法拿个图标」，拿到的就是对应的文字徽标，大小写不敏感。
    """
    return get_method_label_icon(method)


# ---------------------------------------------------------------- 方法徽标
#
# 侧栏和标签页原来用 http_get.png 这类 16×16 小图标标识请求方法，
# 四种颜色的小图在缩到 16px 后细节全糊了，绿/蓝尤其分不清。改成
# **把方法名本身画成彩色文字**（GET / POST / PUT / DEL），
# 字号小但笔画清晰，颜色也还是 method_color 里那套。
#
# ⚠️ 宽度**所有方法共用同一个值**（按最长的 "POST" 算）：
# QTreeWidget / QTabWidget 的 iconSize 是整控件统一的，给不同宽度
# Qt 会把窄的拉伸去凑，字体大小就不一致了。统一宽度 + 居中绘制，
# 各方法的字看起来才一样大。
#
# 两套尺寸：侧栏树（tree）和标签页（tab）。标签页的高度被标签栏限制，
# 还要把宽度让给标题，所以字号更小、留白更少。
#
# **想调大小就改这两个字典**：font_px = 字号（像素），side_pad = 左右
# 各留多少像素，height = 徽标高，baseline 里的方法名决定统一宽度。

_LABEL_SPEC = {
    "tree": {"height": 16, "font_px": 9, "side_pad": 6},
    "tab":  {"height": 16, "font_px": 8, "side_pad": 2},
}

# 统一宽度按这几个方法里最宽的算（短名，见 method_color.method_label_text）
_LABEL_BASELINE = ("GET", "POST", "PUT", "DEL")


def _label_spec(mode="tree"):
    return _LABEL_SPEC.get(mode) or _LABEL_SPEC["tree"]


def _label_font(mode="tree"):
    """徽标用的字体：粗体小号，不用等宽（等宽下每个字母都要顶满）。"""
    from PySide6.QtGui import QFont
    f = QFont()
    f.setBold(True)
    f.setPixelSize(_label_spec(mode)["font_px"])
    return f


def method_label_size(mode="tree"):
    """徽标尺寸（QSize）。宽度固定，取最宽的 "POST" 再留点边。"""
    from PySide6.QtGui import QFontMetrics
    spec = _label_spec(mode)
    fm = QFontMetrics(_label_font(mode))
    widest = max(fm.horizontalAdvance(m) for m in _LABEL_BASELINE)
    return QSize(widest + spec["side_pad"] * 2, spec["height"])


def _device_pixel_ratio():
    """屏幕缩放比。高清屏上不放大就会发虚（1x 图被拉伸）。"""
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    if screen is None:
        return 1.0
    try:
        return max(1.0, float(screen.devicePixelRatio()))
    except Exception:
        return 1.0


def method_label_pixmap(method, mode="tree"):
    """把方法名画成彩色文字位图（透明背景）。"""
    from PySide6.QtGui import QFontMetrics
    from utils.method_color import method_color, method_label_text

    name = (method or "").strip().upper() or "GET"
    text = method_label_text(name)          # DELETE -> DEL
    size = method_label_size(mode)
    spec = _label_spec(mode)
    avail = size.width() - spec["side_pad"] * 2
    dpr = _device_pixel_ratio()
    key = ("method_label", mode, text, size.width(), size.height(), dpr)
    if key in _cache:
        return _cache[key]

    # 字太长（比如以后加了 OPTIONS）就逐级缩字号，而不是截成 "OPTIO"
    px = spec["font_px"]
    font = _label_font(mode)
    fm = QFontMetrics(font)
    while px > 6 and fm.horizontalAdvance(text) > avail:
        px -= 1
        font = _label_font(mode)
        font.setPixelSize(px)
        fm = QFontMetrics(font)

    pm = QPixmap(int(round(size.width() * dpr)),
                 int(round(size.height() * dpr)))
    # 先设缩放比，后面 QPainter 的坐标就是逻辑像素了
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setFont(font)
    p.setPen(QColor(method_color(name)))
    p.drawText(QRect(0, 0, size.width(), size.height()), Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    _cache[key] = pm
    return pm


def get_method_label_icon(method, mode="tree"):
    """方法文字徽标的 QIcon。mode="tab" 用标签页那套更紧凑的尺寸。"""
    return QIcon(method_label_pixmap(method, mode))



def tick_path(size=16):
    """对勾图片的缓存路径（程序化画出来的，不占仓库资源）。

    QSS 里 `QCheckBox::indicator:checked` 光给个蓝底是看不出勾没勾的，
    必须有张对勾图。resources 里没有现成的，与其加二进制资源，不如
    运行时画一张 —— 深浅两个版本（勾线颜色不同）。

    ⚠️ **落在用户缓存目录，不放程序目录**：`app_base_dir()` 在源码运行时
    是项目根，打包后是 exe 所在目录 —— 那可能是 `Program Files`，
    只读，画图会直接失败。取不到可写目录就退回程序目录（开发环境可写）。
    """
    name = "_tick_%d_%s.png" % (size, "light" if _tick_is_light() else "dark")
    for folder in (_writable_dir(), app_base_dir()):
        if not folder:
            continue
        path = os.path.join(folder, name)
        try:
            if not os.path.exists(path):
                pm = _draw_tick(size, "#FFFFFF" if _tick_is_light()
                                else "#E6E9EF")
                pm.save(path, "PNG")
            return path
        except OSError:
            continue
    return ""      # 实在没地方写：QSS 里 image:url() 留空，勾框退化成纯色块


_WRITABLE_DIR = [None]      # 缓存结果：[_writable_dir() 只算一次]


def _writable_dir():
    """用户缓存目录，取不到就返回 None。

    ⚠️ **结果要缓存**：原实现每次调用都 makedirs + 写/删探针文件，
    单次 0.4 秒 —— 而 `arrow_path()` / `tick_path()` 在建界面时会被
    反复调用（每个控件一次），慢到能感觉到卡顿。
    目录能不能写，跟进程生命周期内基本不变，算一次就够。
    """
    if _WRITABLE_DIR[0] is not None:
        return _WRITABLE_DIR[0]
    import tempfile
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "HttpTools", "cache")
    try:
        os.makedirs(path, exist_ok=True)
        # ⚠️ **别再写探针文件验证可写性**：makedirs 成功已经说明目录
        # 能创建，而「目录存在但里面不能写」这种边缘情况本来就极少，
        # 真遇到了存图会失败，那时自然会走 fallback 分支。
        # 探针那套在沙箱/网络盘上要 0.4 秒（实测），而这个函数
        # 在建界面时会被调用很多次。
    except OSError:
        path = os.path.join(tempfile.gettempdir(), "HttpTools") \
            if os.access(tempfile.gettempdir(), os.W_OK) else None
    _WRITABLE_DIR[0] = path
    return path


def _tick_is_light():
    """勾线该用什么颜色：跟着当前主题的「选中底色」走。"""
    try:
        from utils import theme
        # 浅色主题下指示器选中底是主蓝，勾线要白才看得见
        return not theme.is_dark()
    except Exception:
        return True


def arrow_path(size=16, dark=False):
    """下拉小箭头的图片路径（运行时画出来的）。

    QSS 里 `::down-arrow` 想用「上下左右边框拼三角」在 Windows 上
    大小对不齐（Qt 对 sub-control 的 border-triangle 支持不稳），
    画一张真图最可控。

    ⚠️ **默认只画一张「中间灰」的图，深浅主题共用**：
    QSS 里的 `image:url()` 路径不会被 `theme.repaint_qss` 替换
    （它只换颜色），所以切主题时图片路径是不变的 —— 想换图就得
    重新 setStyleSheet，很麻烦。中间灰（#6B7889）在白底和深底上
    都能看清，一图通吃。
    """
    name = "_arrow_%d.png" % size
    for folder in (_writable_dir(), app_base_dir()):
        if not folder:
            continue
        path = os.path.join(folder, name)
        try:
            if not os.path.exists(path):
                pm = _draw_arrow(size, "#6B7889")
                pm.save(path, "PNG")
            return path
        except OSError:
            continue
    return ""


def _draw_arrow(size, color):
    """画一个朝下的小三角。"""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainter, QPainterPath, QPen, QPixmap
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.0, size / 12.0))
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    w = size / 16.0
    path = QPainterPath()
    path.moveTo(QPointF(3.4 * w, 6.0 * w))
    path.lineTo(QPointF(12.6 * w, 6.0 * w))
    path.lineTo(QPointF(8.0 * w, 10.8 * w))
    path.closeSubpath()
    p.drawPath(path)
    p.end()
    return pm


def _draw_tick(size, color):
    """画一张对勾：左下到中间的一小段 + 中间到右上的一长段。"""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainter, QPen, QPixmap
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.6, size / 9.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    u = size / 16.0
    # 逐段画：drawPolyline 只接受一个 QPolygonF，传点列表会报类型错
    p.drawLine(QPointF(3.4 * u, 8.4 * u), QPointF(6.6 * u, 11.5 * u))
    p.drawLine(QPointF(6.6 * u, 11.5 * u), QPointF(12.6 * u, 4.8 * u))
    p.end()
    return pm


def _standard_icon(sp):
    """取 QStyle 标准图标；拿不到（无 QApplication / 无 style）返回 None。

    ⚠️ 标准图标必须等 QApplication 建好才有（style 是 QApplication 的
    产物）。测试里常只建 QGuiApplication，这时 style() 拿不到，返回
    None 让调用方回退 PNG —— 所以必须能安全失败，不能抛异常。
    """
    if sp in _cache:
        icon = _cache[sp]
        return icon if icon is not None else None
    icon = None
    try:
        app = QApplication.instance()
        style = app.style() if app is not None else None
        if style is not None:
            icon = style.standardIcon(sp)
    except Exception:
        icon = None
    _cache[sp] = icon
    return icon


def get_icon(kind="request", size=16):
    """按语义取图标：标准图标 > theme1 PNG > demo.png 染色兜底。"""

    sp = _STANDARD_ICONS.get(kind)
    if sp is not None:
        icon = _standard_icon(sp)
        if icon is not None and not icon.isNull():
            return icon
    filename = _ICON_FILES.get(kind)
    if filename:
        pixmap = _load_scaled(filename, size)
        if not pixmap.isNull():
            return QIcon(pixmap)
    return _fallback_icon(kind, size)


def _load_scaled(filename, size):
    """按需读图并缓存缩放结果。"""
    key = (filename, size)
    if key in _cache:
        return _cache[key]
    pm = QPixmap(icon_path(filename))
    if not pm.isNull():
        # 图标本身是正方形，统一按 size 缩放；高质量插值避免小图发虚
        pm = pm.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    _cache[key] = pm
    return pm


def _fallback_icon(kind, size):
    """没有对应资源时，用 demo.png 染色生成一个，保证不出现空白格。"""
    spec = _FALLBACK_SPEC.get(kind, _FALLBACK_SPEC["request"])
    return QIcon(_tinted(size, spec["color"], spec["ratio"]))


def _tinted(size, color, ratio=1.0):
    key = (size, color, round(ratio, 2))
    if key in _cache:
        return _cache[key]

    src = QPixmap(icon_path(FALLBACK_SOURCE))
    if src.isNull():
        pm = QPixmap(size, size)
        pm.fill(QColor(color))
        _cache[key] = pm
        return pm

    # 先放大再染色，避免小图直接染色后边缘发虚
    big = src.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
    tinted = QPixmap(big.size())
    tinted.fill(Qt.GlobalColor.transparent)
    painter = QPainter(tinted)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.drawPixmap(0, 0, big)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    qc = QColor(color)
    if ratio < 1.0:
        qc.setAlphaF(max(0.0, min(1.0, ratio)))
    painter.fillRect(tinted.rect(), qc)
    painter.end()

    pm = tinted.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    _cache[key] = pm
    return pm
