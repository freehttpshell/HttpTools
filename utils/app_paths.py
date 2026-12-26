#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""程序资源根目录解析。

同一个程序有三种运行形态，资源的相对位置各不相同：

1. 源码运行：resources/ 在项目根，按 __file__ 向上推算；
2. PyInstaller：解包目录在 sys._MEIPASS；
3. pyside6-deploy（Nuitka standalone）：resources/ 被 --include-data-dir
   拷到 exe 同级。注意 Nuitka 编译后的模块 __file__ 仍指向**源码路径**
   （机器上不一定存在），所以不能拿 __file__ 当首选，得先找 exe 所在目录。
"""

import os
import sys


def app_base_dir():
    """返回含有 resources/ 的根目录，找不到就退回源码布局。"""
    # 1) Nuitka standalone / 一般打包：resources 和 exe 放在一起
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.isdir(os.path.join(exe_dir, "resources")):
        return exe_dir

    # 2) PyInstaller 的解包目录
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and os.path.isdir(os.path.join(meipass, "resources")):
        return meipass

    # 3) 源码运行：按本文件位置向上推算项目根
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(here)
