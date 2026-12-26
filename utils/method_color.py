#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""界面配色。

**请求方法颜色就在这里改**：改 METHOD_COLORS 里的十六进制值即可，
不用动任何界面代码。运行时想临时覆盖，也可以改配置项
`method_colors`（形如 {"GET": "#2E7D32"}），只覆盖写了的那些方法，
其余仍走下面的默认值。

颜色只作用于**字体**，不给下拉框铺垫底色。
"""

from utils.config_util import AppConfig

# ---------------------------------------------------------------- 方法颜色
# 值必须是 Qt 认得的颜色写法：'#RRGGBB'、'#AARRGGBB' 或颜色名（'green'）。
METHOD_COLORS = {
    "GET": "#2E9E5B",      # 绿色
    "POST": "#E08A2B",     # 橙色
    "PUT": "#2F6FD0",      # 蓝色
    "DELETE": "#D64545",   # 红色
}

# 未知方法（比如以后加的 PATCH）用的兜底色
METHOD_COLOR_FALLBACK = "#4B5563"

# ---------------------------------------------------------------- 方法短名
# 界面上**显示**用的短名（请求方法本身不变，还是 DELETE）。
# 侧栏/标签页的方法文字要占一列，DELETE 六个字母比其它三个多占一倍，
# 缩成 DEL 后四个方法都是 3~4 个字母，列宽能压下来。
METHOD_SHORT_NAMES = {
    "DELETE": "DEL",
}


def method_label_text(method):
    """方法在界面上显示的短名（DELETE -> DEL，其余原样，大写）。"""
    name = (method or "").strip().upper()
    return METHOD_SHORT_NAMES.get(name, name)

# 配置里覆盖方法颜色的 key
CONFIG_KEY = "method_colors"


def method_color(method):
    """取某个请求方法的字体颜色。

    先看用户配置（AppConfig 的 method_colors），再看 METHOD_COLORS，
    都没有就退回兜底色。方法名大小写不敏感。
    """
    name = (method or "").strip().upper()

    override = AppConfig.get(CONFIG_KEY) or {}
    if isinstance(override, dict):
        # 允许配置里写小写 key
        for k, v in override.items():
            if str(k).strip().upper() == name and v:
                return str(v)

    return METHOD_COLORS.get(name, METHOD_COLOR_FALLBACK)


def method_color_style(method):
    """给 QComboBox 用的只改字色的样式表（不带任何背景底色）。

    注意：样式表**只作用在框体本身**，不碰 QAbstractItemView——
    下拉列表里每一项的颜色由 apply_method_item_colors() 按各自方法
    单独上色（GET 绿 / POST 橙…），不能在这里一刀切。
    """
    color = method_color(method)
    return (
        "QComboBox{border:1px solid #C9D2E0;border-radius:4px;"
        "padding:2px 6px;color:%(c)s;}" % {"c": color}
    )


def apply_method_item_colors(combo, font=None):
    """把下拉列表里每一项染成它自己方法的颜色，并统一加粗。

    QComboBox 默认的 view 是模型驱动的，逐项前景色要用
    QStandardItem.setForeground 设置；样式表级的一刀切会把整个
    列表刷成同一种颜色，那正是要避免的。

    ⚠️ **字重也要逐项设，不能靠样式表**：QSS 一旦接管了弹层的绘制，
    `QComboBox QAbstractItemView::item { font-weight:bold }` 会把
    整个列表刷粗 —— 这个我们确实想要，但那样就和「框体用
    `method_color_style` 单独设」的路径分家了，两处容易走偏。
    逐项 `setFont` 更直白：框体粗、列表粗，一眼看过去一致。

    `font` 建议由调用方传进来（框体用的那个）。**不能直接取
    `combo.font()`** —— 它可能被框体自己的 `setStyleSheet` 重置成
    应用默认字体（实测离屏环境下字体族会变成 Sans Serif），
    结果列表和框体字型不一致。
    """
    from PySide6.QtGui import QFont, QStandardItem, QStandardItemModel, QColor

    model = combo.model()
    if not isinstance(model, QStandardItemModel):
        return
    base = QFont(font) if font is not None else QFont(combo.font())
    base.setBold(True)
    for row in range(model.rowCount()):
        it = model.item(row)
        if not isinstance(it, QStandardItem):
            continue
        it.setForeground(QColor(method_color(it.text())))
        # ⚠️ 别用 QFont() 空构造 —— 那会把字体族重置成默认的，
        # 列表里的字就不再是等宽的了。
        it.setFont(QFont(base))
