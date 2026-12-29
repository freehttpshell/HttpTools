#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""主题：跟随系统 / 深色模式 / 夜间模式。

## 为什么不逐个文件改成变量

界面里散着两百多处硬编码颜色（`#FFFFFF` 出现在 28 处），分别在
main_window / table_style / sidebar / response_* 等十来个文件里。
全改成 `var(--bg)` 之类的变量要动每个文件、每处 QSS，还要记得同步
`QColor("#...")` 的直接绘制代码 —— 漏一处就是半深半浅的鬼样子。

所以走**运行时替换**：所有 QSS 照旧写浅色值，切换主题时把已应用的
样式表按一张映射表整体换色。两处要特别处理：

1. QSS 只挂在控件的 `styleSheet()` 上（还有 QApplication 的全局样式），
   换主题时要把这些样式重新取出来、替换、再设回去；
2. 用 `QColor("#xxx")` 直接画的地方（表格悬停轮廓、树拖拽高亮…）
   换不了样式表，得靠 `color()` 这个取色入口。

`color()` 是全局唯一取色口 —— 想加新的颜色对，先在 `_PALETTE` 里补一条，
**不用**去改调用点。
"""

import weakref

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

# ---------------------------------------------------------------- 模式

THEME_SYSTEM = "system"      # 跟随系统：系统浅色就浅色，系统深色就深色
THEME_LIGHT = "light"        # 浅色模式：始终浅色，不受系统影响
THEME_NIGHT = "night"        # 夜间模式：更黑的底（OLED 省电，夜里不刺眼）

# 「深色」不是用户能直接选的档位，而是「跟随系统」解析出来的结果 ——
# 用户想固定深色的话，选「夜间模式」就够了（它本来就是深色系）。
_THEME_DARK = "dark"

THEME_ITEMS = [
    (THEME_SYSTEM, "跟随系统"),
    (THEME_LIGHT, "浅色模式"),
    (THEME_NIGHT, "深色模式"),
]

# 夜间模式比深色更黑一点（OLED 屏省电，夜里也不刺眼）
_NIGHT_BG = "#0F1115"
_NIGHT_SURFACE = "#171A21"

# 深色底色层级：窗口 -> 面板/表头 -> 交替行 -> 悬停 -> 输入框
_DARK_BG = "#1E2229"
_DARK_SURFACE = "#262B33"
_DARK_ALT = "#22262E"
_DARK_HOVER = "#2E343D"
_DARK_INPUT = "#1A1E24"

# 夜间模式对应的层级（更黑）
_DARK_BG_N = _NIGHT_BG
_DARK_SURFACE_N = _NIGHT_SURFACE
_DARK_ALT_N = "#1B1F26"
_DARK_HOVER_N = "#242932"
_DARK_INPUT_N = "#12151A"

# 深色底上的文字层级：正文 -> 次要 -> 弱化
_DARK_TEXT = "#E6E9EF"
_DARK_TEXT_2 = "#AAB2BF"
_DARK_TEXT_3 = "#7C8798"

# 深色底上的分隔线 / 边框
_DARK_LINE = "#333944"
_DARK_BORDER = "#3A414D"

# 深色下的主色（比浅色底上的亮一点才看得清）
_DARK_ACCENT = "#6FA0F5"
_DARK_ACCENT_2 = "#4B7BE0"

# ---------------------------------------------------------------- 调色板

# 浅色值 -> (深色值, 夜间值)。三处要一起加，只给深色不给夜间会让
# 夜间模式下这个颜色还是浅色的（刺眼）。
#
# 只列实际用到的浅色值；没列到的会保持原样 —— 那些多是彩色点缀
# （方法色、状态码色），在深色底上本来就够显眼，不用动。
_PALETTE = {
    # ---- 底色 ----
    "#FFFFFF": ("#1E2229", "#0F1115"),        # 主背景 / 输入框 / 选中页
    "#FBFCFE": ("#1B1F26", "#111318"),        # 树背景
    "#FBFBFE": ("#1B1F26", "#111318"),
    "#FAFBFE": ("#1B1F26", "#111318"),
    "#F8FAFE": ("#1F232A", "#141720"),        # 卡片 hover
    "#F5F8FE": ("#1C2027", "#121419"),
    "#F5F7FB": ("#1C2027", "#121419"),
    "#F5F7FA": ("#262B33", "#171A21"),        # 工具栏 / 表头 / 状态栏 / 左侧树选中底
    "#000000": ("#E6E9EF", "#E2E6ED"),        # 左侧树选中后的字体（2026-10 用户定：浅色下黑字）
    "#F7F9FC": ("#22262E", "#14171D"),        # 对话框头尾
    "#F3F6FB": ("#1C2027", "#121419"),
    "#F2F7FF": ("#1C2027", "#121419"),
    "#EEF1F6": ("#2A3038", "#1A1E25"),        # 未选中页签
    "#EEF2F7": ("#2A3038", "#1A1E25"),
    "#EDF1F8": ("#2E343D", "#232830"),        # 悬停底
    "#EDF1F6": ("#2E343D", "#232830"),
    "#EAF1FE": ("#24334A", "#18212F"),        # 浅蓝底
    "#E8EDF5": ("#2E343D", "#232830"),
    "#E7EBF1": ("#333944", "#1F242C"),
    "#E4EAF3": ("#2E343D", "#232830"),
    "#E3E8EF": ("#333944", "#1F242C"),        # 分隔线 / 边框
    "#CCCCCC": ("#3A414D", "#262C36"),        # 边框（#ccc 缩写展开后走这里）
    "#D8DEE7": ("#3A414D", "#262C36"),        # 输入框边框
    "#D8E1EE": ("#2E343D", "#232830"),
    "#D6E4FF": ("#2A3648", "#1B2333"),

    # ---- 文字 ----
    "#1F2430": ("#E6E9EF", "#E2E6ED"),        # 正文
    "#3A4557": ("#C6CDD9", "#C2C9D5"),        # 段落标题
    "#4B5563": ("#C6CDD9", "#C2C9D5"),
    "#5A6478": ("#AAB2BF", "#A5ADBB"),        # 次要文字
    "#6B7C93": ("#AAB2BF", "#A5ADBB"),
    "#7C8DA6": ("#8E99AB", "#8A94A6"),        # 说明文字
    "#8A97AB": ("#7C8798", "#757F8F"),
    "#8A94A6": ("#7C8798", "#757F8F"),
    "#98A2B3": ("#6F7A8A", "#68727F"),        # 弱化文字
    "#B4BCC8": ("#5A6472", "#525B67"),        # 禁用文字
    "#9FB6D9": ("#3A4557", "#333E4E"),

    # ---- 线条 ----
    "#EDEFF4": ("#2E343D", "#1F242C"),        # 行间横线
    "#C9D6EA": ("#3D4655", "#2A323E"),
    "#C9D2E0": ("#3D4655", "#2A323E"),
    "#C3CEDD": ("#454E5C", "#313842"),        # 输入框悬停轮廓
    "#8FB9A0": ("#2E5B45", "#254D3A"),

    # ---- 主色 ----
    "#5B8DEF": ("#6FA0F5", "#7FB0FF"),        # 选中 / 焦点
    "#4A7FE0": ("#7FB0FF", "#8CBBFF"),        # 主色上的 hover
    "#2F6FD0": ("#8CBBFF", "#9CC4FF"),
    "#4B7BE0": ("#7FB0FF", "#8CBBFF"),

    # ---- 语义色（浅底上的浅色块，深底上要加深）----
    "#FBDDDD": ("#3D2626", "#341F1F"),        # 错误底
    "#E0A458": ("#C9974F", "#C9974F"),        # 琥珀（够亮，不用变）
    "#E08A2B": ("#C9974F", "#C9974F"),
    "#B26A00": ("#D9A05A", "#D9A05A"),
    "#C99A4E": ("#C9974F", "#C9974F"),
    "#A87BC0": ("#B08FD0", "#B08FD0"),
    "#9C4DBB": ("#B07ED0", "#B07ED0"),
    "#5FA88B": ("#6FBFA0", "#6FBFA0"),
    "#2E9E5B": ("#5FBF87", "#5FBF87"),
    "#2E7D32": ("#5FBF87", "#5FBF87"),
    "#D64545": ("#E06868", "#E06868"),
    "#D9646A": ("#E06868", "#E06868"),
}

# 直接绘制代码（QColor）用的取色入口。键和 _PALETTE 对应，
# 拿不到映射就原样返回 —— 彩色点缀在深底上本来就够显眼。
_SOLID = {
    "hover_border": ("#C3CEDD", "#454E5C", "#313842"),
    "row_line": ("#EDEFF4", "#2E343D", "#1F242C"),
    "drop_ok": ("#5B8DEF", "#6FA0F5", "#7FB0FF"),
    "drop_bad": ("#D9646A", "#E06868", "#E06868"),
    "key_text": ("#5A6478", "#AAB2BF", "#A5ADBB"),
    "val_text": ("#1F2430", "#E6E9EF", "#E2E6ED"),
    # 树/列表里「被选中那一行」的文字色：与左侧树的 QSS
    # `color:#1F2430` 同步（选中底 #D6E4FF，2026-12 与目录选择弹窗统一）。
    "item_text_selected": ("#1F2430", "#E6E9EF", "#E2E6ED"),
    # 参数表格里「未勾选（停用）」行的文字色，与 _PALETTE 的禁用文字同色
    "disabled_text": ("#B4BCC8", "#5A6472", "#525B67"),
    # 文件对比：左侧差异（删除/修改）、右侧差异（新增/修改）、占位行、
    # 当前导航块，以及行号栏前的 3px 色条。
    "diff_left_bg":     ("#FFEBE9", "#3D2528", "#2E1D20"),
    "diff_right_bg":    ("#E6FFEC", "#1F3A2A", "#172A20"),
    "diff_left_inline": ("#FFBDB6", "#7A3A3E", "#5F2E32"),
    "diff_right_inline": ("#A8E6B8", "#2F6B43", "#245235"),
    "diff_current_bg":  ("#FFF3C4", "#4A4020", "#3A3419"),
    "diff_left_bar":    ("#D9646A", "#E06868", "#E06868"),
    "diff_right_bar":   ("#3E9E63", "#5FC58A", "#5FC58A"),
}

# 系统标题栏（最上面那条）的配色：(底色, 文字色, 外框色)。
# 浅色档是 None —— 交还系统原生外观，见 utils/titlebar.py 的说明。
# 深色 / 夜间两档的底色取自工具栏那条（#F5F7FA 的深色对应值），
# 这样标题栏和下面的工具栏是连着的一片，不会断开。
_TITLEBAR = {
    THEME_LIGHT: None,
    _THEME_DARK: ("#262B33", "#E6E9EF", "#3A414D"),
    THEME_NIGHT: ("#171A21", "#E2E6ED", "#262C36"),
}

_current_mode = THEME_SYSTEM
_resolved = THEME_LIGHT


def _system_is_dark():
    """系统当前是不是深色。

    ⚠️ **不能读 `app.palette()`** —— `apply()` 会用 setPalette() 把整个
    QApplication 的调色板换成当前主题的，于是「系统是不是深色」这个问题
    的答案被我们自己改掉了：切到深色后再切回「跟随系统」，读到的是我们自己
    设的深色调色板，于是永远停在深色，回不去浅色（实测踩过）。

    所以只认 `Qt::ColorScheme`（它来自系统设置，不受 palette 影响）。
    拿不到（Qt < 6.5 / 离屏）就按浅色处理 —— 宁可不上深色，
    也不能让用户「跟随系统」切不回去。
    """
    app = QApplication.instance()
    if app is None:
        return False
    scheme = getattr(Qt, "ColorScheme", None)
    hints = getattr(app, "styleHints", None)
    if scheme is None or hints is None:
        return False
    try:
        value = hints().colorScheme()
    except Exception:
        return False
    return value == scheme.Dark


def _resolve(mode):
    """用户选的模式 -> 实际生效的档位。

    内部档位只有三个：light / dark / night。`light` 既表示
    「浅色模式」，也表示「跟随系统且系统是浅色」——两者渲染上
    没区别，没必要再分一个名字。
    """
    if mode == THEME_NIGHT:
        return THEME_NIGHT
    if mode == THEME_LIGHT:
        return THEME_LIGHT
    # 跟随系统
    return _THEME_DARK if _system_is_dark() else THEME_LIGHT


def _idx():
    """_PALETTE / _SOLID 里三元组的下标：0 浅色，1 深色，2 夜间。"""
    return {THEME_LIGHT: 0, _THEME_DARK: 1, THEME_NIGHT: 2}[_resolved]


def is_dark():
    """当前是不是深色底（夜间也算）。"""
    return _resolved in (_THEME_DARK, THEME_NIGHT)


def current_mode():
    """用户选的那个模式（可能是 system）。"""
    return _current_mode


def resolved_mode():
    """实际生效的档位：system 会被解析成浅色或深色。"""
    return _resolved


def color(name):
    """按语义名取 QColor。深色模式下自动换成深色档的值。"""
    entry = _SOLID.get(name)
    if entry is None:
        return QColor("#5B8DEF")
    return QColor(entry[_idx()])


def repaint_qss(qss):
    """把一段**原始**（浅色）QSS 换算成当前主题的值。

    ⚠️ 入参必须是**原文**：这个函数是单向替换（浅 -> 深），
    可逆靠的是 `_restyle()` 那边缓存原文，不是靠反查
    （调色板里深色值大量重复，反查会串色）。

    ⚠️ **大小写必须忽略**：源码里既有 `#FFFFFF` 也有 `#ffffff`，
    甚至有 `#FfFfFf`。查表统一用小写（实测踩过：回调查小写、
    表里存大写，替换静默失效，界面怎么切都不变）。
    """
    if not qss:
        return qss
    idx = _idx()
    if idx == 0:
        return qss

    def swap(m):
        token = m.group(0)
        if len(token) == 4:            # 3 位缩写展开成 6 位再查表
            token = "#" + "".join(ch * 2 for ch in token[1:])
        pair = _PALETTE_LOWER.get(token.lower())
        return pair[idx - 1] if pair else m.group(0)

    return _color_re().sub(swap, qss)


# 调色板键统一存成**小写**，正则是大小写无关的。
_PALETTE_LOWER = {k.lower(): v for k, v in _PALETTE.items()}


_RE_COLOR = [None]


def _color_re():
    """懒编译颜色正则（模块级 import re 也没问题，但放这里更省事）。"""
    if _RE_COLOR[0] is None:
        import re
        # 6 位在前：先试长匹配，#cccccc 不会被 3 位分支吃掉前缀；
        # 3 位缩写（#ccc）也是合法 QSS，不认的话深色下这些色换不掉
        _RE_COLOR[0] = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
    return _RE_COLOR[0]


def palette_qcolor(qcolor):
    """QPalette.ColorRole -> 当前主题该用的 QColor。"""
    if not is_dark():
        return QColor(qcolor)
    base = QColor(qcolor)
    if base.lightness() > 140:
        # 浅色的按钮/高亮在深底上要压暗，否则会「发白」
        return QColor(0x1E, 0x22, 0x29)
    if base.lightness() > 100:
        return QColor(_DARK_SURFACE)
    return QColor(base)


def apply(app, mode, widgets=None, include_covered=False):
    """切换到 mode 并刷新所有已存在的界面。

    做法是把控件的样式表取出来、替换、再设回去 ——
    QSS 一旦设过就不会重算，不这样做的话切了主题界面纹丝不动。

    ⚠️ **targets 之间不能有父子重叠**：设置对话框是主窗口的子控件，
    同时传 `[主窗口, 对话框]` 的话，对话框那棵树会被遍历两遍。
    `setStyleSheet` 是唯一的大开销（实测每控件 0.4ms），控件上千
    就是接近 1 秒 —— 表现就是「点主题卡死」。所以这里先把被别的
    target 覆盖到的控件剔除掉。

    include_covered=True 时**连被模态框挡住的窗口一起刷**：设置页里
    点主题必须让主窗口立刻跟着变（用户 2026-11-16 明确要求），不能
    等对话框关掉才补。被挡住不看 ≠ 不该变色 —— 关掉对话框的瞬间
    用户就会看到它。
    """
    global _current_mode, _resolved
    _current_mode = mode if mode in (THEME_SYSTEM, THEME_LIGHT,
                                     THEME_NIGHT) else THEME_SYSTEM
    _resolved = _resolve(_current_mode)

    if app is not None:
        app.setPalette(_build_palette())
        install_show_hook(app)

    targets = widgets if widgets is not None else [
        w for w in (app.topLevelWidgets() if app else [])]
    visible = []
    for w in targets:
        try:
            # ⚠️ 判「用户真的看得见」不能只看 w.isVisible()：
            # 设置对话框是模态的，弹出来之后主窗口的 isVisible()
            # 仍然是 True —— 于是点一下主题就要把被对话框完全遮住的
            # 主窗口也重刷一遍（实测 0.33s，占了全部耗时的绝大部分）。
            # 有模态对话框时只刷那个对话框，剩下等它关掉再刷。
            # （设置页里的即时切换用 include_covered=True 主动要这份开销）
            if not _really_visible(w, include_covered):
                continue
        except RuntimeError:
            continue          # 已被销毁的 C++ 对象，跳过
        # 父窗口和它的子窗口（设置对话框、工具栏上那几个 QMenu 都是
        # isWindow 的顶层 widget）同时出现在 targets 里时，**跳过子窗口**：
        # 父窗口那趟 findChildren 已经把子窗口整棵子树带上了，再单独刷一遍
        # 等于白跑。
        # ⚠️ 方向别写反了。这里以前是反的（跳过父窗口、只刷子窗口），
        # 当时设置页只打算刷对话框才凑巧能用；一改成「整窗立即生效」，
        # 主窗口就会因为「有个 QMenu 是它的子窗口」被整体跳过 ——
        # 现象就是「点了主题，主窗口纹丝不动」。
        if any(other is not w and _is_ancestor_of(other, w)
               for other in targets):
            continue
        visible.append(w)

    for w in visible:
        _restyle(w)
        # ⚠️ **只对顶层窗口 unpolish/polish，别对整棵树做**：
        # setStyleSheet 本身已经会重算样式，polish 整棵树等于把
        # 那份开销又做一遍（控件多时直接卡住）。
        try:
            w.style().unpolish(w)
            w.style().polish(w)
            w.update()
        except (RuntimeError, AttributeError):
            pass

    # 系统标题栏由 DWM 画，QSS 刷不到，单独走一趟（调用很便宜，
    # 而且必须对**所有**顶层窗口刷：工具窗口、对话框各有自己的标题栏）
    _style_titlebars(app)
    # QSS 管不到的 item 前景色（如参数表里未勾选行的灰字），
    # 让注册方按当前主题重新刷一遍
    for fn in list(_REAPPLY_HOOKS):
        try:
            fn()
        except Exception:
            pass
    return _resolved


_REAPPLY_HOOKS = []


def add_reapply_hook(fn):
    """注册主题切换后的额外刷新回调（幂等）。"""
    if fn not in _REAPPLY_HOOKS:
        _REAPPLY_HOOKS.append(fn)


def _style_titlebar_one(win):
    """把一个顶层窗口的系统标题栏刷成当前主题色。"""
    from utils import titlebar
    try:
        if not win.isWindow():
            return
    except (RuntimeError, AttributeError):
        return
    entry = _TITLEBAR.get(_resolved)
    try:
        if entry is None:
            titlebar.apply(win, dark=False)          # 浅色：交还系统默认
        else:
            titlebar.apply(win, dark=True, caption=entry[0],
                           text=entry[1], border=entry[2])
    except Exception:
        # 标题栏是锦上添花，任何失败都不该影响主题切换本身
        pass


def _style_titlebars(app=None):
    """把当前所有顶层窗口的标题栏刷一遍。"""
    if app is None:
        app = QApplication.instance()
    if app is None:
        return
    try:
        windows = app.topLevelWidgets()
    except RuntimeError:
        return
    for w in windows:
        _style_titlebar_one(w)


def _is_ancestor_of(ancestor, widget):
    """ancestor 是不是 widget 的祖先（widget 是它的子孙）。"""
    parent = widget.parent()
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.parent()
    return False


def _really_visible(widget, include_covered=False):
    """这个窗口此刻是不是「用户正看着」。

    被模态对话框挡住的主窗口 `isVisible()` 还是 True，但它一行都露不出来
    —— 花 0.3s 去重刷它纯属浪费，而用户此刻看的只有那个对话框。

    include_covered=True 时把「被挡住」也算进来：设置页里切主题要求
    主窗口立刻变色，这时候 0.3s 是该花的（用户关掉对话框就要看它）。

    ⚠️ 模态窗口要从 **QWidget 的模态栈**取，不能用
    `QGuiApplication.modalWindow()` —— 它返回 QWindow，压根没有
    QWidget 的 `isAncestorOf`，一调就 TypeError。
    """
    try:
        if not widget.isVisible():
            return False
        if include_covered:
            return True
        from PySide6.QtWidgets import QApplication as _App
        modal = _App.activeModalWidget()
        if modal is not None and modal is not widget:
            return False        # 正被别的模态框挡着
        return True
    except RuntimeError:
        return False


def _restyle(widget):
    """递归把这个控件树里的样式表重新上过一遍色。

    ⚠️ **必须从「原始 QSS」重建，不能在已替换的样式上再替换**。
    颜色替换是单向的：`#FFFFFF` -> `#1E2229` 之后原值已经不存在了，
    再切回浅色时无从还原。

    ⚠️ **双向映射也不可行**（试过）：调色板里二十多个深色值是重复的
    （`#2E343D` 被 6 个条目共用），反查时无法确定一个深色值原本对应哪个
    浅色值，换回浅色会串色。所以老老实实缓存原文。

    缓存时机是关键：**只在「当前是浅色」时记原文**。深色下看到的
    样式表已经被替换过，存下来就废了。

    ⚠️ **遍历必须一次性取全树，别在栈里对每层再调 `findChildren`**：
    `findChildren` 返回的是**全部后代**（不是直接子控件），所以层数越深
    叠得越多 —— 实测 46 个控件的窗口会访问 579 次（12.6 倍）。
    打开几个请求标签页后控件上千，这个膨胀就是「切主题卡死」的主因。

    ⚠️ **`setStyleSheet` 才是真正的瓶颈，必须按 QSS 内容分组**：
    Qt 每次 setStyleSheet 都会重算该控件**及其所有后代**的样式，
    实测每个控件约 0.8ms —— 391 个带样式的控件逐个调就是 0.31s，
    控件再多直接卡死。但这些控件里只有 31 种不同的 QSS 字符串
    （表格的 cellWidget 全共用同一份），**按内容分组后 0.013s，
    快 24 倍**（实测）。
    """
    # ⚠️ 分组键必须是**每个控件各自的原文**，不能用当前 QSS：
    # #FBFCFE / #FBFBFE / #FAFBFE 都映射到同一个深色值，按当前 QSS
    # 分组后组长只有一份原文，切回浅色时其余控件会被改成组长的颜色。
    groups = {}
    for w in [widget] + widget.findChildren(QWidget):
        try:
            qss = w.styleSheet()
        except RuntimeError:
            continue          # 已被销毁的 C++ 对象，跳过
        if not qss:
            continue
        # 每个控件都单独记一份原文（缓存以控件为键）
        groups.setdefault(_original_of(w, qss), []).append((w, qss))
    for original, items in groups.items():
        # ⚠️ 不能用 `painted == original` 整组跳过：浅色模式下
        # repaint_qss 是原样返回（idx==0），这个条件恒成立，
        # 深 -> 浅时所有控件都会被跳过、永远停在深色（2026-11-23
        # 用户实测「深色切浅色要切一下窗口才生效」就是这个）。
        # 「已经是当前主题的颜色」的判断交给下面逐控件的
        # `qss == painted`，那里才真正幂等且无多余开销。
        painted = repaint_qss(original)
        for w, qss in items:
            if qss == painted:
                continue      # 这个控件已经是当前主题的颜色
            try:
                # ⚠️ **不可见的控件先不改**：setStyleSheet 是这里唯一
                # 的开销（每控件约 0.4ms），没打开的标签页占了绝大多数。
                # 它们显示之前会由 `restyle_on_show` 补上（见
                # install_show_hook），用户根本感知不到差异。
                if not w.isVisible():
                    continue
                w.setStyleSheet(painted)
            except RuntimeError:
                continue


def install_show_hook(app):
    """给 app 装一个「控件显示前补刷样式」的事件过滤器（幂等）。

    ⚠️ **用 `installEventFilter` 而不是覆盖 `app.event()`**：
    后者在 PySide6 里签名对不上（`receiver` 不按预期传），
    装上去第一次派发事件就 TypeError，整套界面直接崩。

    过滤器挂在 app 上只加一次；控件是动态创建的，不需要给每个都装。
    """
    global _HOOK
    if _HOOK is not None:
        return
    try:
        _HOOK = _ShowRestyler()
        app.installEventFilter(_HOOK)
    except (TypeError, RuntimeError):
        _HOOK = None


_HOOK = None


_EV_SHOW = QEvent.Type.Show


class _ShowRestyler(QObject):
    """控件 Show 时补一次样式替换。

    ⚠️ **这个过滤器挂在 app 上，全程序每个事件都要过一遍**（实测一次
    主题切换就会穿过上万次 StyleChange 事件）。所以这里刻意写得抠门：
    模块级缓存好 Show 的枚举值、不在函数里 import 任何东西 —— 之前
    每次调用都 `from PySide6.QtCore import QEvent` + 现取
    `QEvent.Type.Show`，光这两下就占了切换总耗时的 24%。
    """

    def eventFilter(self, obj, ev):
        if ev.type() != _EV_SHOW:
            return False
        try:
            if isinstance(obj, QWidget):
                # 延后一拍：Show 事件派发时控件可能还没进可见状态，
                # 这里直接调 setStyleSheet 是安全的（不依赖可见性判断）
                _restyle_single(obj)
                # 标题栏是 DWM 画的，新窗口第一次显示时补刷一次 ——
                # 有些 Windows 版本在窗口 show 之前设的标题栏颜色不生效
                if obj.isWindow():
                    _style_titlebar_one(obj)
        except RuntimeError:
            pass
        return False          # 不吞事件，继续正常派发


def _restyle_single(widget):
    """只给一个控件补刷样式（不遍历）。"""
    try:
        qss = widget.styleSheet()
    except RuntimeError:
        return
    if not qss:
        return
    painted = repaint_qss(_original_of(widget, qss))
    if painted != qss:
        try:
            widget.setStyleSheet(painted)
        except RuntimeError:
            pass


# 控件 -> 它最初的样式表。用弱引用存控件，控件被销毁后条目自动失效
# （不过期也不影响正确性：`_original_of` 里有 `is widget` 校验，
# 地址复用时查不中会重新记一份）。
_ORIGINALS = {}


def _original_of(widget, current_qss):
    """取这个控件的原始样式。

    ⚠️ **浅色态下拿到的就一定是原文**：这时控件上挂的是最初那份 QSS，
    直接缓存。深色态下拿到的可能已经是替换过的（不能存），但也可能
    是刚在深色下新建的控件（那它挂的就是原文，可以存）。

    区分办法：看这份 QSS 里有没有「深色档的颜色」。
      - 有 -> 已经替换过，不是原文，别存；
      - 没有 -> 原文，存下来。
    """
    key = id(widget)
    entry = _ORIGINALS.get(key)
    if entry is not None:
        cached_widget = entry[0]()
        if cached_widget is widget:
            return entry[1]
        if cached_widget is None:
            # 控件已销毁：顺手清掉失效条目，避免长期运行时字典只增不减
            del _ORIGINALS[key]
    if not _looks_replaced(current_qss):
        try:
            _ORIGINALS[key] = (weakref.ref(widget), current_qss)
        except TypeError:
            pass
        return current_qss
    # 深色态下第一次见到且已带深色色：没原文可用，只能拿当前的
    # （宁可一次不还原，也不能拿一个错的去覆盖）
    return current_qss


def forget_original(widget):
    """业务代码用 setStyleSheet() 改了控件样式后，调这个函数作废旧缓存。

    ⚠️ 不调的话，_ORIGINALS 里还是**改之前**那份 QSS，下次控件 Show
    （切标签页）或切主题时，_restyle 会把旧样式刷回来。典型症状：
    请求方法从 GET 切到 POST，框体字色明明是橙色，切个页面却变回
    GET 的绿色 —— 用户 2026-11-19 报告的正是这个。

    只清这一个控件的条目，其它控件不受影响。清完后下次 _original_of
    会把当前（新）样式当作原文重新缓存，主题色照常随主题切换。
    """
    _ORIGINALS.pop(id(widget), None)


# 深色档和夜间档里出现过的颜色，用于判断一段 QSS 是否已被替换过
_REPLACED_HINTS = [None]


def _looks_replaced(qss):
    """这段 QSS 里有没有「只在深色/夜间档出现」的颜色。

    ⚠️ 结果要**按字符串缓存**：一次切主题要对几百段 QSS 各扫一遍
    调色板全集（100+ 个子串），实测每段 ~1ms，几百段就是 0.3s ——
    而这些 QSS 字符串高度重复，缓存命中率极高。
    """
    if qss in _REPLACED_CACHE:
        return _REPLACED_CACHE[qss]
    if _REPLACED_HINTS[0] is None:
        hints = set()
        for pair in _PALETTE.values():
            for value in pair:
                hints.add(value.lower())
        _REPLACED_HINTS[0] = hints
    lowered = qss.lower()
    hit = any(hint in lowered for hint in _REPLACED_HINTS[0])
    # 只留最近的一批，别让长跑进程无限涨
    if len(_REPLACED_CACHE) > 200:
        _REPLACED_CACHE.clear()
    _REPLACED_CACHE[qss] = hit
    return hit


_REPLACED_CACHE = {}


def _build_palette():
    """QPalette：管那些没被 QSS 覆盖到的原生控件（滚动条、提示框…）。"""
    p = QPalette()
    if is_dark():
        surface = QColor(_DARK_SURFACE_N if _resolved == THEME_NIGHT
                         else _DARK_SURFACE)
        window = QColor(_DARK_BG_N if _resolved == THEME_NIGHT else _DARK_BG)
        text = QColor(_DARK_TEXT)
        dim = QColor(_DARK_TEXT_2)
        base = QColor(_DARK_INPUT_N if _resolved == THEME_NIGHT
                      else _DARK_INPUT)
        p.setColor(QPalette.ColorRole.Window, window)
        p.setColor(QPalette.ColorRole.WindowText, text)
        p.setColor(QPalette.ColorRole.Base, base)
        p.setColor(QPalette.ColorRole.AlternateBase, surface)
        p.setColor(QPalette.ColorRole.Text, text)
        p.setColor(QPalette.ColorRole.Button, surface)
        p.setColor(QPalette.ColorRole.ButtonText, text)
        p.setColor(QPalette.ColorRole.ToolTipBase, surface)
        p.setColor(QPalette.ColorRole.ToolTipText, text)
        p.setColor(QPalette.ColorRole.Highlight, QColor(_DARK_ACCENT))
        p.setColor(QPalette.ColorRole.HighlightedText, QColor("#0F1115"))
        p.setColor(QPalette.ColorRole.PlaceholderText, dim)
        p.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText,
                   text)
        p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text,
                   QColor(_DARK_TEXT_3))
        p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText,
                   QColor(_DARK_TEXT_3))
    else:
        p.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText,
                   QColor("#1F2430"))
    return p


def load_saved():
    """从配置里读主题模式并应用（启动时调）。"""
    from utils.config_util import AppConfig
    saved = AppConfig.get("theme_mode", THEME_SYSTEM)
    # "dark" 是早期版本里「深色模式」那一档留下的值。现在用户能直接
    # 选的是浅色/夜间，深色只在「跟随系统」解析出来时内部用 ——
    # 老的 dark 映射到夜间（两者都是深色系），别把用户的设置丢掉。
    if saved == _THEME_DARK:
        saved = THEME_NIGHT
    if saved not in (THEME_SYSTEM, THEME_LIGHT, THEME_NIGHT):
        saved = THEME_SYSTEM
    return apply(QApplication.instance(), saved)