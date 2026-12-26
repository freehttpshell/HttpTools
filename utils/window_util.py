#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""窗口几何持久化。

用 base64 存 QByteArray，落到 SQLite 的 kv 表里，跟其他配置同源。
"""

import base64
import json

from models.sqlite_db import SQLiteDB

KV_CODE = "app_state"
_GEOM_KEY = "main_window_geometry"
_STATE_KEY = "main_window_state"


def _get(key, default=None):
    db = SQLiteDB()
    row = db.query_one(
        "SELECT DataContent FROM ssh_base_data WHERE DataCode=?", (KV_CODE,))
    if not row:
        return default
    try:
        return json.loads(row["DataContent"]).get(key, default)
    except (ValueError, TypeError):
        return default


def _set(key, value):
    db = SQLiteDB()
    from utils.date_util import get_datetime as dt
    row = db.query_one(
        "SELECT DataContent FROM ssh_base_data WHERE DataCode=?", (KV_CODE,))
    try:
        data = json.loads(row["DataContent"]) if row else {}
    except (ValueError, TypeError):
        data = {}
    data[key] = value
    payload = json.dumps(data, ensure_ascii=False)
    if row:
        db.execute("UPDATE ssh_base_data SET DataContent=?, UpdateTime=? WHERE DataCode=?",
                   (payload, dt(), KV_CODE))
    else:
        db.execute("INSERT INTO ssh_base_data(DataCode, DataContent, CreateTime, UpdateTime)"
                   " VALUES(?,?,?,?)", (KV_CODE, payload, dt(), dt()))
    db.commit()


def save_geometry(win):
    try:
        _set(_GEOM_KEY, base64.b64encode(win.saveGeometry()).decode())
        _set(_STATE_KEY, base64.b64encode(win.saveState()).decode())
    except Exception:
        pass


def restore_geometry(win):
    try:
        g = _get(_GEOM_KEY)
        if g:
            win.restoreGeometry(base64.b64decode(g))
        s = _get(_STATE_KEY)
        if s:
            win.restoreState(base64.b64decode(s))
        return True
    except Exception:
        return False
