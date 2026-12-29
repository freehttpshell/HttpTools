#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""HTTP 请求树的数据仓库。

表结构：
  http_folder  —— 目录，ParentId=0 表示根
  http_request —— 请求，FolderId=0 表示挂在根下

请求的 params / headers 等结构化字段统一用 JSON 文本存，避免为了加一个
Query 参数就改一次表结构。
"""

import json

from models.sqlite_db import SQLiteDB
from utils.date_util import get_datetime as dt

ROOT = 0
NODE_FOLDER = "folder"
NODE_REQUEST = "request"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS http_folder(
        PkId       INTEGER PRIMARY KEY AUTOINCREMENT,
        ParentId   INTEGER NOT NULL DEFAULT 0,
        FolderName TEXT    NOT NULL,
        Seq        INTEGER NOT NULL DEFAULT 0,
        CreateTime TEXT,
        UpdateTime TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS http_request(
        PkId          INTEGER PRIMARY KEY AUTOINCREMENT,
        FolderId      INTEGER NOT NULL DEFAULT 0,
        Name          TEXT    NOT NULL,
        Method        TEXT    NOT NULL DEFAULT 'GET',
        Url           TEXT    NOT NULL DEFAULT '',
        QueryParams   TEXT    NOT NULL DEFAULT '[]',
        Headers       TEXT    NOT NULL DEFAULT '[]',
        Cookies       TEXT    NOT NULL DEFAULT '[]',
        BodyType      TEXT    NOT NULL DEFAULT 'none',
        BodyContent   TEXT    NOT NULL DEFAULT '',
        AuthType      TEXT    NOT NULL DEFAULT 'none',
        AuthConfig    TEXT    NOT NULL DEFAULT '{}',
        Timeout       INTEGER NOT NULL DEFAULT 0,
        FollowRedirects INTEGER NOT NULL DEFAULT 1,
        VerifySsl     INTEGER NOT NULL DEFAULT 0,
        Seq           INTEGER NOT NULL DEFAULT 0,
        Remark        TEXT    NOT NULL DEFAULT '',
        ResponseExample TEXT  NOT NULL DEFAULT '',
        LastStatus    INTEGER,
        LastDuration  REAL,
        LastRunTime   TEXT,
        CreateTime    TEXT,
        UpdateTime    TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_folder_parent ON http_folder(ParentId, Seq)",
    "CREATE INDEX IF NOT EXISTS idx_request_folder ON http_request(FolderId, Seq)",
    # 全局 Header / 全局 Cookie。
    # ⚠️ **独立成表而不是塞进 ssh_base_data 的 KV**：全局配置是
    # 「有顺序的一组键值对」，要能增删改查、要能按 Seq 排序，
    # 塞进 JSON 文本里每次改都要整个读写一遍。
    # Kind 区分是 header 还是 cookie，两类各存各的，互不影响。
    """CREATE TABLE IF NOT EXISTS http_global_config(
        PkId       INTEGER PRIMARY KEY AUTOINCREMENT,
        Kind       TEXT    NOT NULL DEFAULT 'header',
        Name       TEXT    NOT NULL,
        Value      TEXT    NOT NULL DEFAULT '',
        Enabled    INTEGER NOT NULL DEFAULT 1,
        Desc       TEXT    NOT NULL DEFAULT '',
        Seq        INTEGER NOT NULL DEFAULT 0,
        CreateTime TEXT,
        UpdateTime TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_global_kind ON http_global_config(Kind, Seq)",
    # 环境管理：每个环境有一个默认请求地址（BaseUrl）和一组 Header。
    # 环境切换只改 AppConfig 的 active_environment_id，不改动请求本身。
    """CREATE TABLE IF NOT EXISTS http_environment(
        PkId       INTEGER PRIMARY KEY AUTOINCREMENT,
        Name       TEXT    NOT NULL UNIQUE,
        BaseUrl    TEXT    NOT NULL DEFAULT '',
        Seq        INTEGER NOT NULL DEFAULT 0,
        CreateTime TEXT,
        UpdateTime TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS http_environment_header(
        PkId       INTEGER PRIMARY KEY AUTOINCREMENT,
        EnvId      INTEGER NOT NULL,
        Name       TEXT    NOT NULL,
        Value      TEXT    NOT NULL DEFAULT '',
        Desc       TEXT    NOT NULL DEFAULT '',
        Seq        INTEGER NOT NULL DEFAULT 0,
        CreateTime TEXT,
        UpdateTime TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_env_header_env ON http_environment_header(EnvId, Seq)",
    # 发送历史：每次请求回来都记一条快照（collect_fields 的 JSON）。
    # ⚠️ **快照存成 JSON 而不是拆列**：历史记录只写不改、整存整取，
    # 拆列没有意义；字段以后变了也不用动表结构。
    # 只保留最近 HISTORY_LIMIT 条，插入时裁剪。
    """CREATE TABLE IF NOT EXISTS http_history(
        PkId    INTEGER PRIMARY KEY AUTOINCREMENT,
        Name    TEXT NOT NULL DEFAULT '',
        Fields  TEXT NOT NULL DEFAULT '{}',
        RunTime TEXT
    )""",
]

# 全局配置的两类
GLOBAL_HEADER = "header"
GLOBAL_COOKIE = "cookie"

# 首次初始化时默认写入的全局 Header（顺序即界面展示顺序）
DEFAULT_GLOBAL_HEADERS = [
    ("Accept", "*/*"),
    ("Accept-Encoding", "gzip, deflate, br"),
    ("Cache-control", "no-cache"),
    ("Connection", "keep-alive"),
    ("User-Agent", "HttpTools"),
]
# AppConfig 里的一次性初始化标记：灌过后用户可自由增删改，重启不再补回
DEFAULT_GLOBAL_HEADER_SEEDED_KEY = "default_global_headers_seeded"

REQUEST_FIELDS = (
    "name", "method", "url", "query_params", "headers", "cookies",
    "body_type",
    "body_content", "auth_type", "auth_config", "timeout", "follow_redirects",
    "verify_ssl", "remark", "response_example",
)

_COLMAP = {
    "name": "Name", "method": "Method", "url": "Url",
    "query_params": "QueryParams", "headers": "Headers",
    "cookies": "Cookies",
    "body_type": "BodyType", "body_content": "BodyContent",
    "auth_type": "AuthType", "auth_config": "AuthConfig",
    "timeout": "Timeout", "follow_redirects": "FollowRedirects",
    "verify_ssl": "VerifySsl", "remark": "Remark",
    "response_example": "ResponseExample",
}


# ---------------------------------------------------------------- 建表

def _ensure_column(db, table, column, ddl):
    """老库补列：CREATE TABLE IF NOT EXISTS 不会给已有表加新列。"""
    cols = [r["name"] for r in db.query("PRAGMA table_info(%s)" % table)]
    if column not in cols:
        db.conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, ddl))
        db.conn.commit()


def ensure_schema():
    db = SQLiteDB()
    for stmt in SCHEMA:
        db.conn.execute(stmt)
    db.conn.commit()
    # Cookies 是后加的列，老库要补上（默认 '[]' 与新建表一致）
    _ensure_column(db, "http_request", "Cookies",
                   "TEXT NOT NULL DEFAULT '[]'")
    # 响应示例同理：后加的 TEXT 列，老库补上，默认空串
    _ensure_column(db, "http_request", "ResponseExample",
                   "TEXT NOT NULL DEFAULT ''")
    # 全局配置的「说明」（备注）列也是后加的，老库补上
    _ensure_column(db, "http_global_config", "Desc",
                   "TEXT NOT NULL DEFAULT ''")
    _ensure_column(db, "http_environment_header", "Desc",
                   "TEXT NOT NULL DEFAULT ''")
    _ensure_root_folder(db)
    return db


def seed_demo():
    """首次运行时灌一份示例，用户打开就能点。"""
    db = SQLiteDB()
    row = db.query_one("SELECT COUNT(*) AS c FROM http_request")
    if row and row.get("c"):
        return False

    now = dt()
    db.execute(
        "INSERT INTO http_folder(ParentId, FolderName, Seq, CreateTime, UpdateTime)"
        " VALUES(?,?,?,?,?)", (ROOT, "示例接口", 0, now, now))
    fid = db.last_id

    samples = [
        ("获取用户信息", "GET", "https://httpbin.org/get", 0),
        ("创建订单", "POST", "https://httpbin.org/post", 1),
        ("更新用户", "PUT", "https://httpbin.org/put", 2),
        ("删除用户", "DELETE", "https://httpbin.org/delete", 3),
    ]
    for i, (name, method, url, seq) in enumerate(samples):
        body = ""
        btype = "none"
        if method in ("POST", "PUT"):
            btype = "json"
            body = json.dumps({"name": "HttpTools", "seq": i}, indent=2)
        db.execute(
            "INSERT INTO http_request(FolderId, Name, Method, Url, BodyType,"
            " BodyContent, QueryParams, Seq, CreateTime, UpdateTime)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (fid, name, method, url, btype, body,
             json.dumps([{"key": "", "value": "", "enabled": False}]),
             seq, now, now))
    db.commit()
    return True


# ---------------------------------------------------------------- 根节点

# 早期版本会在列表最前面自动建一条「全部接口」目录记录，纯粹是个
# 装饰性的根；所有顶级内容本来都挂在 ROOT(0) 下。现在初始列表只保留
# 用户自己的目录，启动时由 _remove_legacy_root_folder() 把老库里的
# 这条记录清掉（里面的内容挪回顶级）。
ROOT_NAME_KEY = "root_folder_name"       # 兼容旧版：用户曾改过的根名
ROOT_ID_KEY = "root_folder_id"
ROOT_DELETED_KEY = "root_folder_deleted"  # 兼容旧版：用户主动删过的标记
ROOT_ANCHOR = -1                         # 根目录的 Seq 锚点
DEFAULT_ROOT_NAME = "全部接口"


def get_root_name():
    """旧版根目录的默认名（仅保留给历史库/兼容调用，现已不再创建根目录）。"""
    from utils.config_util import AppConfig
    name = AppConfig.get(ROOT_NAME_KEY)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return DEFAULT_ROOT_NAME


def get_root_folder_id():
    """根目录「全部接口」的 PkId；已被删除时返回 None。"""
    from utils.config_util import AppConfig
    rid = AppConfig.get(ROOT_ID_KEY)
    if not rid:
        return None
    row = SQLiteDB().query_one("SELECT PkId FROM http_folder WHERE PkId=?", (rid,))
    if row:
        return rid
    # 配置里的 id 已失效（比如手工清理过库），退化成按名字找回
    row = SQLiteDB().query_one(
        "SELECT PkId FROM http_folder WHERE ParentId=? AND Seq=? ORDER BY PkId LIMIT 1",
        (ROOT, ROOT_ANCHOR))
    return row["PkId"] if row else None


def _remove_legacy_root_folder(db):
    """清理早期版本自动创建的「全部接口」根目录记录。

    那条记录只是列表里的一个装饰性根，所有顶级内容本来就挂在 ROOT(0)
    下。升级时先把万一被拖进它里面的内容挪回顶级，再删掉记录本身，列表
    就只剩用户自己的目录了。新库不建这条记录，这里什么都不做。
    """
    from utils.config_util import AppConfig
    rid = AppConfig.get(ROOT_ID_KEY)
    row = None
    if rid:
        row = db.query_one("SELECT PkId FROM http_folder WHERE PkId=?", (rid,))
    if row is None:
        # 配置丢了或被手改过：根目录是唯一用 ROOT_ANCHOR 当 Seq 的记录
        row = db.query_one(
            "SELECT PkId FROM http_folder WHERE ParentId=? AND Seq=?",
            (ROOT, ROOT_ANCHOR))
    if row is None:
        if rid:
            AppConfig.set(ROOT_ID_KEY, None)
        return None

    pk = row["PkId"]
    db.execute("UPDATE http_folder SET ParentId=? WHERE ParentId=?", (ROOT, pk))
    db.execute("UPDATE http_request SET FolderId=? WHERE FolderId=?", (ROOT, pk))
    db.execute("DELETE FROM http_folder WHERE PkId=?", (pk,))
    db.commit()
    AppConfig.set(ROOT_ID_KEY, None)
    return pk


def _ensure_root_folder(db):
    """兼容旧调用点：根目录记录已废弃，只保留迁移清理。"""
    return _remove_legacy_root_folder(db)


def mark_root_deleted():
    """用户删掉了「全部接口」：记一笔，之后启动不再自动重建。"""
    from utils.config_util import AppConfig
    AppConfig.set(ROOT_DELETED_KEY, True)


# ---------------------------------------------------------------- 查询

def _rows(sql, args=()):
    return SQLiteDB().query(sql, args)


def list_all_folders():
    return _rows("SELECT * FROM http_folder ORDER BY Seq ASC, PkId ASC")


def list_all_requests():
    return _rows("SELECT * FROM http_request ORDER BY Seq ASC, PkId ASC")


def get_request(pk):
    return SQLiteDB().query_one(
        "SELECT * FROM http_request WHERE PkId=?", (pk,))


def get_folder(pk):
    """按主键取目录行；不存在返回 None。"""
    return SQLiteDB().query_one(
        "SELECT * FROM http_folder WHERE PkId=?", (pk,))


def folder_children(folder_id):
    """取某个目录下的子目录和请求，用于懒加载展开。"""
    folders = _rows("SELECT * FROM http_folder WHERE ParentId=? ORDER BY Seq ASC, PkId ASC",
                    (folder_id,))
    reqs = _rows("SELECT * FROM http_request WHERE FolderId=? ORDER BY Seq ASC, PkId ASC",
                  (folder_id,))
    return folders, reqs


# ---------------------------------------------------------------- 目录写操作

def add_folder(name, parent_id=ROOT, seq=None):
    db = SQLiteDB()
    if seq is None:
        seq = _next_folder_seq(parent_id)
    if parent_id is None:
        parent_id = ROOT
    now = dt()
    db.execute(
        "INSERT INTO http_folder(ParentId, FolderName, Seq, CreateTime, UpdateTime)"
        " VALUES(?,?,?,?,?)", (parent_id, name, seq, now, now))
    db.commit()
    return db.last_id


def rename_folder(pk, name):
    db = SQLiteDB()
    db.execute("UPDATE http_folder SET FolderName=?, UpdateTime=? WHERE PkId=?",
               (name, dt(), pk))
    db.commit()


def delete_folder(pk):
    """删目录，连带里面的目录与请求一起删。

    整棵树在**同一个事务**里删：以前每层递归各自 commit，中途失败会
    留下「子目录请求已删、父目录还在」的半删状态。
    """
    db = SQLiteDB()
    try:
        _delete_folder_in_tx(db, pk)
        db.commit()
    except Exception:
        db.rollback()
        raise


def _delete_folder_in_tx(db, pk):
    for child in _rows("SELECT PkId FROM http_folder WHERE ParentId=?", (pk,)):
        _delete_folder_in_tx(db, child["PkId"])
    db.execute("DELETE FROM http_request WHERE FolderId=?", (pk,))
    db.execute("DELETE FROM http_folder WHERE PkId=?", (pk,))


def _next_folder_seq(parent_id):
    rows = _rows("SELECT MAX(Seq) AS m FROM http_folder WHERE ParentId=?", (parent_id,))
    m = rows[0]["m"] if rows and rows[0]["m"] is not None else -1
    # 根目录占了 -1，给新目录留出位置
    return max(int(m), ROOT_ANCHOR) + 1


def is_descendant_folder(candidate, target):
    """candidate 是否是 target 的后代（拖拽防成环用）。"""
    if candidate == target:
        return True
    cur = target
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        rows = _rows("SELECT ParentId FROM http_folder WHERE PkId=?", (cur,))
        if not rows or rows[0]["ParentId"] is None:
            return False
        cur = rows[0]["ParentId"]
        if cur == candidate:
            return True
    return False


# ---------------------------------------------------------------- 请求写操作

def add_request(folder_id, name="新建请求", method="GET", url=""):
    db = SQLiteDB()
    now = dt()
    seq = _next_request_seq(folder_id)
    db.execute(
        "INSERT INTO http_request(FolderId, Name, Method, Url, QueryParams, Headers,"
        " Cookies, BodyType, BodyContent, AuthType, AuthConfig, Timeout,"
        " FollowRedirects, VerifySsl, Seq, CreateTime, UpdateTime)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (folder_id, name, method, url,
         json.dumps([{"key": "", "value": "", "enabled": False}], ensure_ascii=False),
         json.dumps([{"key": "", "value": "", "enabled": True}], ensure_ascii=False),
         json.dumps([{"key": "", "value": "", "enabled": True}], ensure_ascii=False),
         "none", "", "none", "{}", 0, 1, 0, seq, now, now))
    db.commit()
    return db.last_id


def duplicate_request(pk, name_suffix="(复制)"):
    """复制一条请求，返回新记录的 PkId。原记录不存在时返回 None。

    副本落在**同目录下、紧跟原记录后面**，内容（方法/URL/参数/头/Cookie/
    Body/认证/超时/重定向/证书校验/备注/响应示例）逐字段照搬，名称加后缀。

    ⚠️ 故意**不**复制 LastStatus / LastDuration / LastRunTime ——
    那是「上次跑的结果」，跟请求本身无关，复制出来会让副本看起来
    像也跑过。

    名称若已存在同名副本就继续加序号（`(复制)` → `(复制 2)` → …），
    否则连点两次复制会撞名，树上分不清哪个是哪个。
    """
    row = get_request(pk)
    if not row:
        return None
    db = SQLiteDB()
    folder_id = row.get("FolderId", ROOT)
    now = dt()
    db.execute(
        "INSERT INTO http_request(FolderId, Name, Method, Url, QueryParams,"
        " Headers, Cookies, BodyType, BodyContent, AuthType, AuthConfig,"
        " Timeout, FollowRedirects, VerifySsl, Remark, ResponseExample, Seq,"
        " CreateTime, UpdateTime)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (folder_id, unique_copy_name(row.get("Name") or "新建请求",
                                      folder_id, name_suffix),
         row.get("Method", "GET"),
         row.get("Url", ""),
         row.get("QueryParams") or "[]",
         row.get("Headers") or "[]",
         row.get("Cookies") or "[]",
         row.get("BodyType") or "none",
         row.get("BodyContent") or "",
         row.get("AuthType") or "none",
         row.get("AuthConfig") or "{}",
         row.get("Timeout", 30),
         1 if row.get("FollowRedirects", 1) else 0,
         1 if row.get("VerifySsl", 0) else 0,
         row.get("Remark", "") or "",
         row.get("ResponseExample", "") or "",
         _next_request_seq(folder_id), now, now))
    db.commit()
    return db.last_id


def unique_copy_name(base, folder_id, suffix):
    """`base(复制)` 已被占用时自动加序号，返回没被占用的那个名字。"""
    taken = {r["Name"] for r in _rows(
        "SELECT Name FROM http_request WHERE FolderId=?", (folder_id,))}
    name = "%s%s" % (base, suffix)
    if name not in taken:
        return name
    n = 2
    while "%s %d" % (name, n) in taken:
        n += 1
    return "%s %d" % (name, n)


def unique_folder_name(base, parent_id=ROOT):
    """同级目录重名时自动加序号：swagger2 / swagger2 2 / swagger2 3 …

    导入 Swagger 每次都要求新建一个目录，重名了就加序号，不覆盖已有目录。
    """
    folders, _ = folder_children(parent_id or ROOT)
    taken = {r["FolderName"] for r in folders}
    if base not in taken:
        return base
    n = 2
    while "%s %d" % (base, n) in taken:
        n += 1
    return "%s %d" % (base, n)


def update_request(pk, fields):
    """按字段更新。fields 的键用 REQUEST_FIELDS 里的名字。

    list/dict 类型的字段（query_params / headers / auth_config）自动序列化
    成 JSON 文本，调用方直接传结构化对象即可。
    """
    fields = {k: v for k, v in fields.items() if k in _COLMAP}
    if not fields:
        return
    json_fields = {"query_params", "headers", "cookies", "auth_config"}
    sets, args = [], []
    for key, value in fields.items():
        sets.append("%s=?" % _COLMAP[key])
        if key in json_fields:
            args.append(json.dumps(value, ensure_ascii=False))
        elif isinstance(value, bool):
            args.append(1 if value else 0)
        else:
            args.append(value)
    args += [dt(), pk]
    db = SQLiteDB()
    db.execute("UPDATE http_request SET %s, UpdateTime=? WHERE PkId=?" % ", ".join(sets),
               args)
    db.commit()


def delete_request(pk):
    db = SQLiteDB()
    db.execute("DELETE FROM http_request WHERE PkId=?", (pk,))
    db.commit()


def record_run_result(pk, status, duration_ms):
    db = SQLiteDB()
    db.execute("UPDATE http_request SET LastStatus=?, LastDuration=?, LastRunTime=?,"
               " UpdateTime=? WHERE PkId=?",
               (status, duration_ms, dt(), dt(), pk))
    db.commit()


def _next_request_seq(folder_id):
    rows = _rows("SELECT MAX(Seq) AS m FROM http_request WHERE FolderId=?", (folder_id,))
    m = rows[0]["m"] if rows and rows[0]["m"] is not None else -1
    return int(m) + 1


# ---------------------------------------------------------------- 拖拽

def move_node(node_type, pk, new_parent, before_pk=None, after_pk=None):
    """把节点拖到新位置。

    - `before_pk` / `after_pk` 都为 None：放到目标目录末尾；
    - `before_pk=某兄弟`：插到它前面（拖到该行「上方」）；
    - `after_pk=某兄弟`：插到它后面（拖到该行「下方」）。

    拖拽后 Seq 按目标区间整体重排，保证刷新、重启后顺序稳定。
    """
    db = SQLiteDB()
    table = "http_folder" if node_type == NODE_FOLDER else "http_request"
    parent_col = "ParentId" if node_type == NODE_FOLDER else "FolderId"
    id_col = "PkId"
    seq_col = "Seq"

    if node_type == NODE_FOLDER and is_descendant_folder(pk, new_parent):
        raise ValueError("不能把目录移动到它自己的子目录里")

    siblings = _rows(
        f"SELECT {id_col} AS id FROM {table} WHERE {parent_col}=? AND {id_col}<>?"
        " ORDER BY Seq ASC, PkId ASC", (new_parent, pk))
    ids = [r["id"] for r in siblings]
    if before_pk in ids:
        ids.insert(ids.index(before_pk), pk)
    elif after_pk in ids:
        ids.insert(ids.index(after_pk) + 1, pk)
    else:
        ids.append(pk)

    # 先把被拖节点摘出来，避免它残留在旧父目录的排序里
    db.execute(f"UPDATE {table} SET {parent_col}=?, UpdateTime=? WHERE {id_col}=?",
               (new_parent, dt(), pk))
    for i, nid in enumerate(ids):
        db.execute(f"UPDATE {table} SET {seq_col}=? WHERE {id_col}=?", (i, nid))
    db.commit()


def move_request_before(pk, before_pk):
    """同级拖拽排序：都挂在同一目录内，把 pk 插到 before_pk 前面。"""
    db = SQLiteDB()
    row = _rows("SELECT FolderId FROM http_request WHERE PkId=?", (pk,))
    if not row:
        return
    siblings = _rows(
        "SELECT PkId AS id FROM http_request WHERE FolderId=? AND PkId<>?"
        " ORDER BY Seq ASC, PkId ASC", (row[0]["FolderId"], pk))
    ids = [r["id"] for r in siblings]
    if before_pk in ids:
        ids.insert(ids.index(before_pk), pk)
    else:
        ids.append(pk)
    for i, nid in enumerate(ids):
        db.execute("UPDATE http_request SET Seq=? WHERE PkId=?", (i, nid))
    db.commit()


# ---------------------------------------------------------------- 搜索

def search(keyword):
    """跨目录搜索请求，按 名称/URL 模糊匹配。"""
    if not keyword:
        return []
    # % 和 _ 是 LIKE 通配符：搜 "100%" 不转义会匹配全库，"a_b" 会错配 aXb
    escaped = (keyword.replace("\\", "\\\\")
                      .replace("%", "\\%")
                      .replace("_", "\\_"))
    like = "%%%s%%" % escaped
    return _rows(
        "SELECT * FROM http_request WHERE Name LIKE ? ESCAPE '\\'"
        " OR Url LIKE ? ESCAPE '\\'"
        " OR BodyContent LIKE ? ESCAPE '\\'"
        " OR Remark LIKE ? ESCAPE '\\'"
        " ORDER BY UpdateTime DESC", (like, like, like, like))


def search_folders(keyword):
    if not keyword:
        return []
    escaped = (keyword.replace("\\", "\\\\")
                      .replace("%", "\\%")
                      .replace("_", "\\_"))
    return _rows("SELECT * FROM http_folder WHERE FolderName LIKE ?"
                 " ESCAPE '\\' ORDER BY Seq ASC", ("%%%s%%" % escaped,))


# ---------------------------------------------------------------- 全局配置

def list_global_items(kind):
    """列出某一类全局配置（header / cookie），按 Seq 排序。"""
    return _rows(
        "SELECT * FROM http_global_config WHERE Kind=? ORDER BY Seq ASC, PkId ASC",
        (kind,))


def global_items_as_pairs(kind, only_enabled=True):
    """全局配置转成 [(name, value)]，发送层直接可用。

    `only_enabled=True` 时跳过没启用的行（用户可以在页面里把某一行
    暂时关掉，而不用删掉它）。
    """
    out = []
    for row in list_global_items(kind):
        name = (row.get("Name") or "").strip()
        if not name:
            continue
        if only_enabled and not row.get("Enabled", 1):
            continue
        out.append((name, row.get("Value") or ""))
    return out


def save_global_items(kind, rows):
    """整表覆盖保存某一类全局配置。

    `rows` 是 [{key, value, enabled, desc}] 列表（键名跟 KeyValueTable.data()
    一致）。整表覆盖而不是逐条 diff ——
    页面上的增删改最终都要落到「这张表现在长这样」，整表写最不容易
    出现顺序错乱或残留行。

    空 key 的行直接丢掉（表格里那种占位空行）。

    ⚠️ **键名是 `key` 不是 `name`** —— 上游 KeyValueTable.data() 就是这个
    键名，写成 `name` 会一行都存不进去（而且不报错，最难查）。
    """
    db = SQLiteDB()
    db.execute("DELETE FROM http_global_config WHERE Kind=?", (kind,))
    now = dt()
    for i, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        name = (row.get("key") or "").strip()
        if not name:
            continue
        db.execute(
            "INSERT INTO http_global_config(Kind, Name, Value, Enabled, Desc,"
            " Seq, CreateTime, UpdateTime) VALUES(?,?,?,?,?,?,?,?)",
            (kind, name, row.get("value") or "",
             0 if row.get("enabled") is False else 1,
             row.get("desc") or "", i, now, now))
    db.commit()


def seed_default_global_headers():
    """首次启动时灌入默认全局 Header（只执行一次，不覆盖用户数据）。

    规则：
    - 用 ``AppConfig.default_global_headers_seeded`` 做一次性标记，
      灌过之后用户删掉某条默认项、或清空整表，重启都不会再补回来；
    - 默认 5 条按固定顺序排在最前，用户已配的同名项（忽略大小写）
      保留原来的值与启用状态，不覆盖；
    - 用户自定义的其它 Header 跟在默认项后面，顺序不变。
    """
    from utils.config_util import AppConfig
    if AppConfig.get(DEFAULT_GLOBAL_HEADER_SEEDED_KEY):
        return False

    existing = []
    for r in list_global_items(GLOBAL_HEADER):
        name = (r.get("Name") or "").strip()
        if not name:
            continue
        existing.append({
            "key": name,
            "value": r.get("Value") or "",
            "enabled": bool(r.get("Enabled", 1)),
            "desc": r.get("Desc") or "",
        })
    existing_lower = {row["key"].lower() for row in existing}
    default_lower = {name.lower() for name, _ in DEFAULT_GLOBAL_HEADERS}

    merged = []
    for name, value in DEFAULT_GLOBAL_HEADERS:
        hit = next((row for row in existing
                    if row["key"].lower() == name.lower()), None)
        if hit is not None:
            merged.append(hit)
        else:
            merged.append({"key": name, "value": value,
                           "enabled": True, "desc": ""})
    for row in existing:
        if row["key"].lower() not in default_lower:
            merged.append(row)

    changed = merged != existing
    if changed:
        save_global_items(GLOBAL_HEADER, merged)
    AppConfig.set(DEFAULT_GLOBAL_HEADER_SEEDED_KEY, True)
    return changed


def add_global_item(kind, name, value="", enabled=True, desc=""):
    """加一条全局配置，返回新记录的 PkId。"""
    db = SQLiteDB()
    rows = _rows(
        "SELECT MAX(Seq) AS m FROM http_global_config WHERE Kind=?", (kind,))
    m = rows[0]["m"] if rows and rows[0]["m"] is not None else -1
    now = dt()
    db.execute(
        "INSERT INTO http_global_config(Kind, Name, Value, Enabled, Desc, Seq,"
        " CreateTime, UpdateTime) VALUES(?,?,?,?,?,?,?,?)",
        (kind, name, value, 1 if enabled else 0, desc or "", int(m) + 1,
         now, now))
    db.commit()
    return db.last_id


def update_global_item(pk, name=None, value=None, enabled=None, desc=None):
    """改一条全局配置。只传要改的字段。"""
    sets, args = [], []
    if name is not None:
        sets.append("Name=?")
        args.append(name)
    if value is not None:
        sets.append("Value=?")
        args.append(value)
    if enabled is not None:
        sets.append("Enabled=?")
        args.append(1 if enabled else 0)
    if desc is not None:
        sets.append("Desc=?")
        args.append(desc)
    if not sets:
        return
    args += [dt(), pk]
    db = SQLiteDB()
    db.execute(
        "UPDATE http_global_config SET %s, UpdateTime=? WHERE PkId=?"
        % ", ".join(sets), args)
    db.commit()


def delete_global_item(pk):
    db = SQLiteDB()
    db.execute("DELETE FROM http_global_config WHERE PkId=?", (pk,))
    db.commit()


# ---------------------------------------------------------------- 环境管理

def _env_row(row):
    """环境库行 -> {pk, name, base_url}。"""
    if not row:
        return None
    return {
        "pk": row.get("PkId"),
        "name": row.get("Name") or "",
        "base_url": row.get("BaseUrl") or "",
    }


def list_environments():
    """全部环境，按创建顺序。"""
    return [_env_row(r) for r in
            _rows("SELECT * FROM http_environment ORDER BY Seq ASC, PkId ASC")]


def get_environment(pk):
    """按 id 取环境；不存在返回 None。"""
    if not pk:
        return None
    return _env_row(SQLiteDB().query_one(
        "SELECT * FROM http_environment WHERE PkId=?", (pk,)))


def add_environment(name, base_url=""):
    """新建环境，返回新环境 id；重名返回 0（界面会提示改名）。"""
    name = (name or "").strip()
    if not name:
        return 0
    if SQLiteDB().query_one("SELECT PkId FROM http_environment WHERE Name=?",
                            (name,)):
        return 0
    db = SQLiteDB()
    row = db.query_one("SELECT MAX(Seq) AS m FROM http_environment")
    seq = (row["m"] if row and row["m"] is not None else -1) + 1
    now = dt()
    db.execute(
        "INSERT INTO http_environment(Name, BaseUrl, Seq, CreateTime, UpdateTime)"
        " VALUES(?,?,?,?,?)", (name, base_url or "", seq, now, now))
    db.commit()
    return db.last_id


def update_environment(pk, name=None, base_url=None):
    """改环境名或默认请求地址；重名返回 False。"""
    sets, args = [], []
    if name is not None:
        name = name.strip()
        if not name:
            return False
        dup = SQLiteDB().query_one(
            "SELECT PkId FROM http_environment WHERE Name=? AND PkId<>?",
            (name, pk))
        if dup:
            return False
        sets.append("Name=?")
        args.append(name)
    if base_url is not None:
        sets.append("BaseUrl=?")
        args.append(base_url or "")
    if not sets:
        return True
    args += [dt(), pk]
    db = SQLiteDB()
    db.execute("UPDATE http_environment SET %s, UpdateTime=? WHERE PkId=?"
               % ", ".join(sets), args)
    db.commit()
    return True


def delete_environment(pk):
    """删环境及其全部 Header。"""
    db = SQLiteDB()
    db.execute("DELETE FROM http_environment_header WHERE EnvId=?", (pk,))
    db.execute("DELETE FROM http_environment WHERE PkId=?", (pk,))
    db.commit()


def list_environment_headers(pk):
    """环境 Header 表格数据 [{key, value, desc}]，按 Seq 排序。"""
    return [{"key": r.get("Name") or "", "value": r.get("Value") or "",
             "desc": r.get("Desc") or "", "enabled": True}
            for r in _rows(
                "SELECT * FROM http_environment_header WHERE EnvId=?"
                " ORDER BY Seq ASC, PkId ASC", (pk,))]


def environment_headers_as_pairs(pk):
    """发送层用的 [(name, value)]；环境里的 Header 全部启用。"""
    out = []
    for row in list_environment_headers(pk):
        name = (row["key"] or "").strip()
        if name:
            out.append((name, row["value"]))
    return out


def save_environment_headers(pk, rows):
    """整表覆盖保存环境 Header（结构与全局配置一致，忽略 enabled）。"""
    db = SQLiteDB()
    db.execute("DELETE FROM http_environment_header WHERE EnvId=?", (pk,))
    now = dt()
    for i, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        name = (row.get("key") or "").strip()
        if not name:
            continue
        db.execute(
            "INSERT INTO http_environment_header(EnvId, Name, Value, Desc,"
            " Seq, CreateTime, UpdateTime) VALUES(?,?,?,?,?,?,?)",
            (pk, name, row.get("value") or "", row.get("desc") or "",
             i, now, now))
    db.commit()


# ---------------------------------------------------------------- 行 -> 字段

def row_to_fields(row):
    """数据库行转成 update_request 用的字段字典（列表字段反序列化成 list）。"""
    def jload(text, default):
        try:
            val = json.loads(text)
            return val if val is not None else default
        except (ValueError, TypeError):
            return default

    return {
        "name": row.get("Name", ""),
        "method": row.get("Method", "GET"),
        "url": row.get("Url", ""),
        "query_params": jload(row.get("QueryParams"), []),
        "headers": jload(row.get("Headers"), []),
        "cookies": jload(row.get("Cookies"), []),
        "body_type": row.get("BodyType", "none"),
        "body_content": row.get("BodyContent", ""),
        "auth_type": row.get("AuthType", "none"),
        "auth_config": jload(row.get("AuthConfig"), {}),
        "timeout": row.get("Timeout", 30),
        "follow_redirects": bool(row.get("FollowRedirects", 1)),
        "verify_ssl": bool(row.get("VerifySsl", 0)),
        "remark": row.get("Remark", ""),
        "response_example": row.get("ResponseExample", ""),
    }


# ---------------------------------------------------------------- 发送历史
#
# 每次请求回来都记一条快照，只保留最近 HISTORY_LIMIT 条。历史记录
# 「只写不改、整存整取」，所以快照直接存 collect_fields() 的 JSON，
# 不拆列 —— 字段以后变了也不用动表结构。

HISTORY_LIMIT = 500


def add_history(fields):
    """记一条发送历史，返回新记录的 PkId。超出上限自动裁掉最旧的。"""
    db = SQLiteDB()
    db.execute(
        "INSERT INTO http_history(Name, Fields, RunTime) VALUES(?,?,?)",
        ((fields or {}).get("name") or "未命名请求",
         json.dumps(fields or {}, ensure_ascii=False), dt()))
    db.commit()
    # 裁剪：只留最近 HISTORY_LIMIT 条（PkId 越大越新）
    db.execute(
        "DELETE FROM http_history WHERE PkId NOT IN "
        "(SELECT PkId FROM http_history ORDER BY PkId DESC LIMIT ?)",
        (HISTORY_LIMIT,))
    db.commit()
    return db.last_id


def _history_item(row):
    """库行 -> {pk, name, run_time, fields}。Fields 坏了退空字典。"""
    try:
        fields = json.loads(row.get("Fields") or "{}")
    except ValueError:
        fields = {}
    if not isinstance(fields, dict):
        fields = {}
    return {
        "pk": row.get("PkId"),
        "name": row.get("Name") or (fields.get("name") or "未命名请求"),
        "run_time": row.get("RunTime") or "",
        "fields": fields,
    }


def list_history():
    """全部历史，最新在前。"""
    return [_history_item(r) for r in
            SQLiteDB().query("SELECT * FROM http_history ORDER BY PkId DESC")]


def get_history(pk):
    """按 id 取一条历史；不存在返回 None。"""
    row = SQLiteDB().query_one(
        "SELECT * FROM http_history WHERE PkId=?", (pk,))
    return _history_item(row) if row else None


def clear_history():
    """清空全部发送历史。"""
    db = SQLiteDB()
    db.execute("DELETE FROM http_history")
    db.commit()
