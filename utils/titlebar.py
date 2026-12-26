#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""Windows 系统标题栏配色 —— 让最上面那条（图标 + 标题 + 最小化/最大化/关闭）
跟着主题一起变。

## 为什么要单独一个模块

标题栏不是 Qt 画的，是 DWM（桌面窗口管理器）画的：QSS、QPalette 全都够
不着，它只认系统主题。唯一入口是 `DwmSetWindowAttribute`，而这个 API 的
可用属性**随 Windows 版本变**：

| 属性 | 属性号 | 系统要求 | 作用 |
|---|---|---|---|
| DWMWA_USE_IMMERSIVE_DARK_MODE | 20（旧版 19） | Win10 1809+ | 标题栏切深色，**颜色由系统定** |
| DWMWA_BORDER_COLOR | 34 | Win11 22000+ | 窗口外框那 1px 的边色 |
| DWMWA_CAPTION_COLOR | 35 | Win11 22000+ | 标题栏底色，**可以指定任意色** |
| DWMWA_TEXT_COLOR | 36 | Win11 22000+ | 标题文字色 |

所以实际能力分三档：

* **Win11（22000+）**：底色 / 文字 / 边框全部按主题精确指定，和界面完全一致；
* **Win10**：只能切成「深色标题栏」，具体颜色由系统给（深灰）——做不到
  精确一致，但至少不会出现「深色界面顶着一条刺眼白条」；
* **其它系统（Linux / macOS / 离屏）**：直接跳过，什么都不做。

## 浅色档为什么是「复位」而不是「指定白色」

浅色下把三个颜色属性复位成 `DWMWA_COLOR_DEFAULT`，交还系统原生外观 ——
这样从夜间切回浅色时不会残留上一轮的深色，而且用户在系统里开过「标题栏
显示强调色」时也不会被我们硬盖掉。
"""

import ctypes
import sys

from PySide6.QtGui import QColor

_IS_WIN = sys.platform == "win32"

_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19      # Win10 1809，属性号是 19
_DWMWA_BORDER_COLOR = 34
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36
_DWMWA_COLOR_DEFAULT = 0xFFFFFFFF            # 复位成系统默认

# 颜色属性（34/35/36）的可用版本线：Win11 首个正式版
_BUILD_COLOR_ATTR = 22000


# ---------------------------------------------------------------- 底层

_dwmapi = None          # None = 还没加载；False = 这台机器没有


def _dwm():
    """加载 dwmapi.dll 并定好函数签名（只做一次）。"""
    global _dwmapi
    if _dwmapi is not None:
        return _dwmapi or None
    if not _IS_WIN:
        _dwmapi = False
        return None
    try:
        lib = ctypes.windll.dwmapi
        # 显式写签名：HWND 是 64 位指针，交给 ctypes 猜容易截断
        lib.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        lib.DwmSetWindowAttribute.restype = ctypes.c_long      # HRESULT
        _dwmapi = lib
    except (AttributeError, OSError):
        _dwmapi = False
    return _dwmapi or None


def win_build():
    """Windows 内部版本号（Win10 19045 / Win11 22621…），拿不到返回 0。"""
    if not _IS_WIN:
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except (AttributeError, ValueError):
        return 0


def supports_color_attrs():
    """这个系统能不能指定标题栏的**具体颜色**（只有 Win11 能）。"""
    return win_build() >= _BUILD_COLOR_ATTR


def _colorref(value):
    """QColor / "#RRGGBB" -> COLORREF（0x00BBGGRR，注意是 BGR 顺序）。"""
    c = value if isinstance(value, QColor) else QColor(value)
    return (c.blue() << 16) | (c.green() << 8) | c.red()


def _dwm_set(hwnd, attr, value):
    lib = _dwm()
    if lib is None or not hwnd:
        return False
    try:
        raw = ctypes.c_uint(value & 0xFFFFFFFF)
        hr = lib.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), ctypes.c_uint(attr),
            ctypes.byref(raw), ctypes.sizeof(raw))
        return hr == 0
    except (OSError, ctypes.ArgumentError):
        return False


def _hwnd(widget):
    """取原生窗口句柄；不是顶层窗口 / 已销毁则返回 0。"""
    try:
        if not widget.isWindow():
            return 0
        # winId() 会顺手把原生窗口建出来，正好省一步
        return int(widget.winId())
    except (RuntimeError, AttributeError, TypeError):
        return 0


# ---------------------------------------------------------------- 对外

def apply(widget, dark, caption=None, text=None, border=None):
    """给一个顶层窗口设置标题栏配色。

    dark     : 是否走深色标题栏（Win10 只有这一档能改）
    caption  : 标题栏底色 "#RRGGBB"，None = 恢复系统默认
    text     : 标题文字色，同上
    border   : 外框边色，同上

    返回 True 表示至少有一项被系统接受了（离屏/非 Windows 会返回 False，
    调用方不用管返回值，纯属方便排查）。
    """
    hwnd = _hwnd(widget)
    if not hwnd:
        return False

    ok = False
    # 深色开关：新版属性号失败就退回 19（Win10 1809）
    flag = 1 if dark else 0
    for attr in (_DWMWA_USE_IMMERSIVE_DARK_MODE,
                 _DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
        if _dwm_set(hwnd, attr, flag):
            ok = True
            break

    want_color = dark and caption is not None and supports_color_attrs()
    if not want_color:
        # 复位：浅色档交还系统默认，也顺手清掉上一轮留下的深色
        if supports_color_attrs():
            for attr in (_DWMWA_CAPTION_COLOR, _DWMWA_TEXT_COLOR,
                         _DWMWA_BORDER_COLOR):
                _dwm_set(hwnd, attr, _DWMWA_COLOR_DEFAULT)
        return ok

    if _dwm_set(hwnd, _DWMWA_CAPTION_COLOR, _colorref(caption)):
        ok = True
    if text is not None:
        _dwm_set(hwnd, _DWMWA_TEXT_COLOR, _colorref(text))
    if border is not None:
        _dwm_set(hwnd, _DWMWA_BORDER_COLOR, _colorref(border))
    return ok
