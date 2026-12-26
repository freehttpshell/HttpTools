#!/usr/bin/env python3
# -*- coding:utf-8 -*-

import sqlite3
import threading

from controllers.config_controller import db_init


class SQLiteDB:
    """SQLite 访问层。

    连接按线程复用。原来每次 SQLiteDB() 都新开一条连接且从不关闭 ——
    而"切换一次目录就写一次最近访问路径"这类调用会让长会话累积出成百上千条
    未关闭的连接（文件句柄泄漏，最终 sqlite 会报 unable to open database file）。
    sqlite3 连接本身不是线程安全的，所以按线程各缓存一条。
    """

    _local = threading.local()

    def __init__(self):
        self.db_full_path = db_init()
        conn = getattr(SQLiteDB._local, "conn", None)
        if conn is None or getattr(SQLiteDB._local, "path", None) != self.db_full_path:
            conn = sqlite3.connect(self.db_full_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            SQLiteDB._local.conn = conn
            SQLiteDB._local.path = self.db_full_path
        self.conn = conn
        self.cursor = conn.cursor()

    # ----------------------------------------------------------- 读

    def query(self, sql, args=()):
        """返回 dict 列表。"""
        cur = self.conn.execute(sql, args)
        rows = cur.fetchall()
        cur.close()
        return [dict(r) for r in rows]

    def query_one(self, sql, args=()):
        """返回 dict 或 None。"""
        cur = self.conn.execute(sql, args)
        row = cur.fetchone()
        cur.close()
        return dict(row) if row is not None else None

    def query_value(self, sql, args=(), default=None):
        row = self.query_one(sql, args)
        if not row:
            return default
        return list(row.values())[0]

    # ----------------------------------------------------------- 写

    def execute(self, sql, args=()):
        cur = self.conn.execute(sql, args)
        cur.close()
        return cur.rowcount

    def executemany(self, sql, seq):
        cur = self.conn.executemany(sql, seq)
        cur.close()

    @property
    def last_id(self):
        return self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()
