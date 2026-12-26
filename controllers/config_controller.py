#!/usr/bin/env python3
# -*- coding:utf-8 -*-

import os
import shutil
from pathlib import Path

from utils.app_paths import app_base_dir

_db_path_cache = None


def _bundled_init_db():
    """安装包内 init.db 的绝对路径。

    原来用 importlib.resources.path('resources.db', 'init.db')：这个 API 从
    Python 3.11 起已废弃，而且依赖"项目根目录在 sys.path 上"。这里统一走
    utils.app_paths.app_base_dir()，源码运行、PyInstaller、Nuitka 打包三种
    形态都能找到，也不受当前工作目录影响。
    """
    return os.path.join(app_base_dir(), "resources", "db", "init.db")


def db_init():
    """返回用户目录下的 HttpTools.db；首次使用时从安装包复制一份初始库。

    结果做了缓存：这个函数会被 SQLiteDB() 频繁调用，不必每次都
    mkdir + is_file 走一遍文件系统。
    """
    global _db_path_cache
    if _db_path_cache is not None and _db_path_cache.is_file():
        return _db_path_cache

    # 允许用环境变量指定数据库文件：自动化测试（以及想跑第二份配置的场景）
    # 靠它把库指到临时目录，避免污染用户的 ~/.HttpTools/HttpTools.db

    # 获取用户主目录并拼接目标目录
    http_tools_dir = Path.home() / '.HttpTools'
    # 如果目录不存在，则创建（包括所有父目录）
    http_tools_dir.mkdir(parents=True, exist_ok=True)
    # 数据库配置文件
    http_tools_db = http_tools_dir / 'HttpTools.db'
    if not http_tools_db.is_file():
        source = _bundled_init_db()
        if not os.path.isfile(source):
            raise FileNotFoundError("初始数据库文件缺失: " + source)
        shutil.copy2(source, http_tools_db)
    _db_path_cache = http_tools_db
    return http_tools_db
