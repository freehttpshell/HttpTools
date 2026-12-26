# -*- coding: utf-8 -*-
"""「导出数据 / 导入数据」的文件格式与校验（纯函数，不碰数据库和 UI）。

用途：A 用户把选中的目录/请求导出成一个 JSON 文件发给 B 用户，
B 用户用「导入数据」原样导回来（目录层级、请求字段全部保留）。

文件格式（行业通用做法 —— JSON 信封 + 明细数组，参考 Postman v2.1
collection / OpenAPI 的「一个根对象 + 元信息 + items」结构）：

    {
      "app": "HttpTools",
      "kind": "httptools-data",     # 固定值，导入时靠它认格式
      "version": 1,                 # 格式版本，以后字段变了递增
      "exported_at": "2026-10-22 18:30:00",
      "items": [
        {"type": "request", "fields": {...}},                  # 一条请求
        {"type": "folder", "name": "目录名", "children": [...]}  # 子目录，可嵌套
      ]
    }

fields 的键和 `repo.row_to_fields()` / `repo.update_request()` 完全一致，
所以导出侧是 row_to_fields 的直出，导入侧是 update_request 的直入，
以后请求加新字段只需要改这两处 + 本文件的 `_REQUEST_FIELD_KEYS`。

校验失败统一抛 `DataFormatError`，文案直接给用户看（和 Swagger 导入同一套风格）。
"""

import json

# 信封字段 —— 导入时逐一核对，任何一个不对都算「不是本工具导出的文件」
APP_NAME = "HttpTools"
DATA_KIND = "httptools-data"
FORMAT_VERSION = 1

# 一条请求 fields 里必须有的键（其余键导入时按缺省补）
_REQUEST_REQUIRED_KEYS = ("name", "method", "url")
# 全部合法键：导出多给了不拦（前向兼容），导入只认这些，别的丢弃
_REQUEST_FIELD_KEYS = frozenset((
    "name", "method", "url", "query_params", "headers", "cookies",
    "body_type", "body_content", "auth_type", "auth_config",
    "timeout", "follow_redirects", "verify_ssl",
    "remark", "response_example",
))

# fields 里必须是 list / dict 的键（update_request 会 json 序列化，
# 导入前先兜一遍，防止手改文件填了字符串导致库里的 JSON 列脏掉）
_LIST_FIELDS = ("query_params", "headers", "cookies")
_DICT_FIELDS = ("auth_config",)
_BOOL_FIELDS = ("follow_redirects", "verify_ssl")
_INT_FIELDS = ("timeout",)


class DataFormatError(Exception):
    """文件不是本工具导出的数据文件（或内容损坏），文案直接给用户看。"""


# ---------------------------------------------------------------- 导出

def make_request_item(fields):
    """一条请求 -> 导出条目。fields 来自 row_to_fields / collect_fields。"""
    return {"type": "request", "fields": dict(fields)}


def make_folder_item(name, children):
    """一个目录 -> 导出条目（children 是本函数 / make_request_item 的产物）。"""
    return {"type": "folder", "name": str(name or ""), "children": list(children)}


def serialize(items, exported_at=""):
    """导出条目列表 -> 文件文本（UTF-8 JSON，中文不转义，缩进可读）。"""
    doc = {
        "app": APP_NAME,
        "kind": DATA_KIND,
        "version": FORMAT_VERSION,
        "exported_at": exported_at,
        "items": items,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 导入

def parse(text):
    """文件文本 -> 导出条目列表。格式不对抛 DataFormatError。"""
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise DataFormatError("不是有效的 JSON 文件（%s）" % _short(exc))

    if not isinstance(doc, dict):
        raise DataFormatError("文件内容应该是一个 JSON 对象，实际不是")

    kind = doc.get("kind")
    if kind == "openapi" or "openapi" in doc or "swagger" in doc:
        raise DataFormatError(
            "这是 Swagger/OpenAPI 文档，请用「导入 → Swagger2」导入")
    if kind != DATA_KIND:
        raise DataFormatError(
            "缺少 HttpTools 数据标识（kind=%s），不是「导出数据」生成的文件"
            % json.dumps(kind, ensure_ascii=False))
    if doc.get("app") != APP_NAME:
        raise DataFormatError("文件来源不对（app=%s）" % doc.get("app"))
    if doc.get("version") != FORMAT_VERSION:
        raise DataFormatError(
            "格式版本不匹配（文件版本 %r，本工具支持 %d）"
            % (doc.get("version"), FORMAT_VERSION))
    items = doc.get("items")
    if not isinstance(items, list):
        raise DataFormatError("文件里没有可导入的内容（items 缺失或不是列表）")
    _validate_items(items, where="items")
    return items


def _validate_items(items, where):
    """递归校验条目结构，有问题抛 DataFormatError（带位置方便定位）。"""
    for i, item in enumerate(items):
        path = "%s[%d]" % (where, i)
        if not isinstance(item, dict):
            raise DataFormatError("%s 应该是对象" % path)
        kind = item.get("type")
        if kind == "folder":
            if not isinstance(item.get("name"), str) or not item["name"].strip():
                raise DataFormatError("%s：目录缺少名字（name）" % path)
            children = item.get("children")
            if not isinstance(children, list):
                raise DataFormatError("%s：目录缺少 children 列表" % path)
            _validate_items(children, where=path + ".children")
        elif kind == "request":
            fields = item.get("fields")
            if not isinstance(fields, dict):
                raise DataFormatError("%s：请求缺少 fields" % path)
            for key in _REQUEST_REQUIRED_KEYS:
                if not isinstance(fields.get(key), str) or not fields[key].strip():
                    raise DataFormatError("%s：请求缺少 %s" % (path, key))
        else:
            raise DataFormatError(
                "%s：未知的条目类型（type=%s）"
                % (path, json.dumps(kind, ensure_ascii=False)))


def sanitize_fields(fields):
    """把一条请求的 fields 规整成 update_request 能直接吃的样子。

    导出侧的数据是程序写的，手改文件 / 别的工具生成的才需要兜底：
    只保留认识的键、列表/字典/布尔/整数字段类型不对就回到缺省值，
    绝不让脏数据进库。
    """
    out = {}
    for key in _REQUEST_FIELD_KEYS:
        if key not in fields:
            continue
        val = fields[key]
        if key in _LIST_FIELDS and not isinstance(val, list):
            continue
        if key in _DICT_FIELDS and not isinstance(val, dict):
            continue
        if key in _BOOL_FIELDS:
            # bool("false") 是 True：第三方导出的 JSON 常把布尔写成字符串
            if isinstance(val, str):
                val = val.strip().lower() in ("1", "true", "yes", "on")
            else:
                val = bool(val)
        elif key in _INT_FIELDS:
            try:
                val = int(val)
            except (TypeError, ValueError):
                continue
        elif key in ("name", "method", "url") and not isinstance(val, str):
            continue
        out[key] = val
    return out


def count_requests(items):
    """统计条目树里一共有多少条请求（导入完提示用）。"""
    n = 0
    for item in items:
        if item.get("type") == "request":
            n += 1
        elif item.get("type") == "folder":
            n += count_requests(item.get("children", []))
    return n


def _short(text):
    """异常信息太长就截断，弹窗里放不下。"""
    text = str(text).strip()
    return text if len(text) <= 80 else text[:77] + "..."
