#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""应用级配置存储。

配置以一整份 JSON 存在 ssh_base_data 表的 DataCode='app_config' 行里，
按「先写库、成功后再更新内存」的顺序，避免写失败时内存和磁盘不一致
（表现是本次会话按新值跑、重启又变回去）。


query_base_data / insert_base_data / update_base_data。这份统一走
query_one / execute，与 models/sqlite_db.py 的接口保持一致。
"""

import json
import sys

from models.sqlite_db import SQLiteDB
from utils.date_util import get_datetime as dt

CONFIG_CODE = "app_config"

DEFAULTS = {
    "show_sidebar": True,      # 左侧导航栏可见
    "auto_save": True,         # 发送前自动保存当前请求
    "request_timeout": 30,     # 默认超时秒数
    "verify_ssl": False,       # 默认不校验 HTTPS 证书
    "follow_redirects": True,  # 默认跟随重定向
    "window_maximized": False,
    # 关闭主窗口的行为："exit" 直接退出程序；"tray" 最小化到托盘
    "close_action": "exit",
    # 直接退出前是否弹确认框（可在确认框里勾选「以后不再提示」关掉）
    "confirm_exit": True,
    # 界面主题："system" 跟随系统 / "dark" 深色 / "night" 夜间（更黑）
    "theme_mode": "system",
    # 全局 Header / 全局 Cookie 是否启用。关掉的话发送时不加这些内容，
    # 但**已维护的数据保留** —— 用户只是暂时不想用，不是要删掉。
    "global_header_enabled": True,          # 全局 Header 默认启用
    "global_cookie_enabled": False,
    # 默认全局 Header 是否已灌过（一次性标记，灌完后用户可自由增删改）
    "default_global_headers_seeded": False,
    # 当前选中的环境 id（0 = 选择环境 / 不使用环境）
    "active_environment_id": 0,
    # 请求方法的字体颜色，只覆盖这里写了的方法，其余走
    # utils/method_color.py 的 METHOD_COLORS 默认值
    "method_colors": {},
}


class AppConfig:
    """键值配置。类方法用法，config_dict 为全进程唯一副本。"""

    SYSTEM_TYPE = None
    SOFT_VERSION = "1.0.0"

    if sys.platform.startswith("win"):
        SYSTEM_TYPE = "windows"
    elif sys.platform.startswith("darwin"):
        SYSTEM_TYPE = "macos"
    else:
        SYSTEM_TYPE = "linux"

    class ScreenSize:
        WIDTH = 160
        HEIGHT = 40

    config_dict = dict(DEFAULTS)

    def __init__(self):
        self.db = SQLiteDB()
        data = self._read_raw()
        if not data:
            # 首次运行：写入默认值
            AppConfig.config_dict = dict(DEFAULTS)
            self._write(json.dumps(AppConfig.config_dict))
            return
        try:
            loaded = json.loads(data)
        except (ValueError, TypeError):
            # 配置内容坏了不能让程序起不来：退回默认值并覆盖写回
            AppConfig.config_dict = dict(DEFAULTS)
            self._write(json.dumps(AppConfig.config_dict))
            return

        if not isinstance(loaded, dict):
            loaded = {}
        # 与默认值合并：新增配置项在老数据库上也能取到默认
        merged = dict(DEFAULTS)
        merged.update(loaded)
        AppConfig.config_dict = merged
        # 把补齐后的内容写回，老库顺手完成升级
        if merged != loaded:
            self._write(json.dumps(merged))

    # ------------------------------------------------------------ 内部

    @staticmethod
    def _read_raw():
        row = SQLiteDB().query_one(
            "SELECT DataContent FROM ssh_base_data WHERE DataCode=?",
            (CONFIG_CODE,))
        return row["DataContent"] if row else None

    @staticmethod
    def _write(payload):
        db = SQLiteDB()
        if db.query_one("SELECT DataCode FROM ssh_base_data WHERE DataCode=?",
                        (CONFIG_CODE,)):
            db.execute("UPDATE ssh_base_data SET DataContent=?, UpdateTime=?"
                       " WHERE DataCode=?", (payload, dt(), CONFIG_CODE))
        else:
            db.execute("INSERT INTO ssh_base_data(DataCode, DataContent,"
                       " CreateTime, UpdateTime) VALUES(?,?,?,?)",
                       (CONFIG_CODE, payload, dt(), dt()))
        db.commit()

    # ------------------------------------------------------------ 对外

    @classmethod
    def get(cls, key, default=None):
        return cls.config_dict.get(key, DEFAULTS.get(key, default))

    @classmethod
    def set(cls, key, value):
        """写一项配置。先落库，成功后才改内存。"""
        try:
            data_config = cls.config_dict.copy()
            data_config[key] = value
            cls._write(json.dumps(data_config, ensure_ascii=False))
            cls.config_dict = data_config
            return True
        except Exception as e:
            print(f"更新配置失败({key}): {e}")
            return False

    @classmethod
    def all(cls):
        return cls.config_dict.copy()

    @classmethod
    def update_screen_width(cls, width: int):
        cls.ScreenSize.WIDTH = width

    @classmethod
    def update_screen_height(cls, height: int):
        cls.ScreenSize.HEIGHT = height


config_config = AppConfig()
