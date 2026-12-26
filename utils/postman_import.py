#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Postman 集合（Collection v2.x）导入。

把 postman 导出的 JSON 按原有目录层级拆开：`item` 里嵌套的 folder 变成
子目录，带 `request` 的条目变成请求。URL、Query、Header、Body、认证都
按集合数据填好。

这个模块**只做解析**（文件文本 -> 节点树），不碰数据库，方便单测；
建目录、写库在 views/main_window.py 的 `_apply_postman_import()` 里。

格式不合规一律抛 `PostmanFormatError`，异常文本就是给用户看的提示 ——
每条都要说清「哪里不对」，不要写 traceback 式的话。
"""

import json
from urllib.parse import urlencode, urlsplit, urlunsplit

# 支持的方法：不在这四个里的（PATCH / HEAD / OPTIONS …）一律按 POST 导
ALLOWED_METHODS = ("GET", "POST", "PUT", "DELETE")
FALLBACK_METHOD = "POST"

# Postman 认证 -> HttpTools 认证。仅支持 basic / bearer（UI 已无 Digest）
_AUTH_MAP = {"basic": "basic", "bearer": "bearer"}


class PostmanFormatError(ValueError):
    """文件不是可用的 Postman 集合导出。文本直接展示给用户。"""


# ---------------------------------------------------------------- 校验

def load_postman(text):
    """校验并返回解析后的集合（dict）；格式不对抛 PostmanFormatError。"""
    if not (text or "").strip():
        raise PostmanFormatError("文件是空的。")

    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise PostmanFormatError("不是合法的 JSON 文件：%s" % exc)

    if not isinstance(doc, dict):
        raise PostmanFormatError("JSON 顶层应该是一个对象（{...}）。")

    if "swagger" in doc:
        raise PostmanFormatError(
            "这是 Swagger 2.0 文件，请用「导入 → Swagger2」导入。")

    items = doc.get("item")
    if not isinstance(items, list) or not items:
        raise PostmanFormatError(
            "缺少 item 列表（或 item 是空的），不像是 Postman 导出的集合"
            "（顶层应有 \"item\": [...]）。")

    if not _has_request(doc):
        raise PostmanFormatError(
            "集合里没有找到任何请求（条目里都没有 request 定义）。")

    return doc


def _has_request(container):
    """递归确认这棵树里至少有一个请求（纯目录集合不算可导入）。"""
    for item in container.get("item") or []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("request"), dict):
            return True
        if isinstance(item.get("item"), list) and _has_request(item):
            return True
    return False


def iter_nodes(container):
    """深度优先遍历集合，逐个产出节点。

    container 是带 "item" 的层（集合或 folder）。产出：
    - ("folder", {"name":..., "item":[...]})
    - ("request", {"name":..., "request": {...}})
    不合法的条目直接跳过，不抛错（导入尽量多带点东西回来）。
    """
    for item in container.get("item") or []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("item"), list):
            yield "folder", item
        elif isinstance(item.get("request"), dict):
            yield "request", item


def count_requests(nodes):
    """节点树里一共有多少个请求（状态栏提示用）。"""
    total = 0
    for node in nodes:
        if node["kind"] == "request":
            total += 1
        else:
            total += count_requests(node["children"])
    return total


# ---------------------------------------------------------------- 解析

def build_tree(doc):
    """整份集合 -> 节点树（目录层级原样保留）。

    节点两种：
    - {"kind": "folder", "name": str, "children": [节点...]}
    - {"kind": "request", "fields": {请求字段字典}}
    """
    return _build_level(doc)


def _build_level(container):
    nodes = []
    for kind, item in iter_nodes(container):
        if kind == "folder":
            nodes.append({
                "kind": "folder",
                "name": str(item.get("name") or "未命名目录"),
                "children": _build_level(item),
            })
        else:
            nodes.append({
                "kind": "request",
                "fields": build_request(item),
            })
    return nodes


def build_request(item):
    """单个 Postman 条目 -> 请求字段字典（键名与 repo._COLMAP 一致）。"""
    request = item.get("request") or {}
    method = str(request.get("method") or "GET").upper()
    if method not in ALLOWED_METHODS:
        method = FALLBACK_METHOD

    url_dict = _url_object(request.get("url"))
    body = request.get("body") or {}
    if not isinstance(body, dict):
        body = {}
    body_type, body_content = _build_body(body)

    auth_type, auth_config = _build_auth(request.get("auth"))

    return {
        "name": _request_name(item, method, url_dict),
        "method": method,
        "url": _build_url(url_dict),
        "query_params": _build_query(url_dict),
        "headers": _build_headers(request.get("header")),
        "cookies": [],
        "body_type": body_type,
        "body_content": body_content,
        "auth_type": auth_type,
        "auth_config": auth_config,
        "remark": _remark(item, request),
        "response_example": "",
    }


def _url_object(raw_url):
    """Postman 的 url 可能是对象（v2.x）也可能是纯字符串（老导出）。"""
    if isinstance(raw_url, dict):
        return raw_url
    if isinstance(raw_url, str):
        return {"raw": raw_url}
    return {}


def _build_url(url):
    """优先用 raw（Postman 保证它和界面显示一致）；没有 raw 就自己拼。

    ⚠️ raw 里通常已带 query，而 Params 表格里也有同一批参数；如果原样
    保留，发送时 http_client 会再拼一遍（`?a=1&a=1`），而且 disabled 的
    参数也会随 raw 偷偷发出去。所以有 query 列表时把 raw 的 query 剥掉，
    参数统一交给 Params 表格。
    """
    raw = str(url.get("raw") or "").strip()
    if raw:
        if any(isinstance(q, dict) and str(q.get("key") or "").strip()
               for q in (url.get("query") or [])):
            parts = urlsplit(raw)
            raw = urlunsplit((parts.scheme, parts.netloc, parts.path, "",
                              parts.fragment))
        return raw

    protocol = str(url.get("protocol") or "http").strip().rstrip(":/")
    host = url.get("host")
    if isinstance(host, list):
        host = ".".join(str(h) for h in host if h)
    host = str(host or "").strip()
    path = url.get("path")
    if isinstance(path, list):
        path = "/".join(str(p).strip("/") for p in path if str(p).strip("/"))
    path = str(path or "").strip()
    if path and not path.startswith("/"):
        path = "/" + path

    if host:
        url_text = "%s://%s%s" % (protocol, host, path)
    else:
        url_text = path        # 连 host 都没有：给相对路径，不瞎猜 localhost

    # raw 里通常已带 query；没有 raw 自己拼时要把 query 补上。
    # 必须走 urlencode：value 里的 & = 空格中文直接拼会把 URL 结构拼坏
    query = [q for q in (url.get("query") or []) if isinstance(q, dict)]
    clean = [(str(q.get("key") or ""), str(q.get("value") or ""))
             for q in query
             if str(q.get("key") or "").strip() and not q.get("disabled")]
    if clean:
        url_text += "?" + urlencode(clean)
    return url_text


def _build_query(url):
    rows = []
    for q in url.get("query") or []:
        if not isinstance(q, dict):
            continue
        key = str(q.get("key") or "").strip()
        if not key:
            continue
        rows.append({
            "key": key,
            "value": str(q.get("value") or ""),
            "enabled": not bool(q.get("disabled")),
            "required": False,
            "desc": _text_of(q.get("description")),
            "example": "",
        })
    return rows


def _build_headers(raw_headers):
    rows = []
    for h in raw_headers or []:
        if not isinstance(h, dict):
            continue
        key = str(h.get("key") or "").strip()
        if not key:
            continue
        rows.append({
            "key": key,
            "value": str(h.get("value") or ""),
            "enabled": not bool(h.get("disabled")),
        })
    return rows


def _build_body(body):
    """返回 (body_type, body_content)。

    Postman body.mode -> HttpTools：
      raw        -> json（文本原样存；language=json 时尝试格式化）
      urlencoded -> urlencode（行 JSON）
      formdata   -> form-data（行 JSON，file 类型带文件路径）
      file       -> form-data（单行文件）
      graphql    -> json（query+variables 整包存成 JSON）
    """
    mode = str(body.get("mode") or "").lower()

    if mode == "raw":
        text = str(body.get("raw") or "")
        return "json", _pretty_json_if_valid(text)

    if mode == "urlencoded":
        rows = [_kv_row(item) for item in body.get("urlencoded") or []
                if isinstance(item, dict) and str(item.get("key") or "").strip()]
        return "urlencode", json.dumps(rows, ensure_ascii=False)

    if mode == "formdata":
        rows = [_form_row(item) for item in body.get("formdata") or []
                if isinstance(item, dict) and str(item.get("key") or "").strip()]
        return "form-data", json.dumps(rows, ensure_ascii=False)

    if mode == "file":
        src = (body.get("file") or {}).get("src") if isinstance(
            body.get("file"), dict) else None
        if isinstance(src, list):
            src = src[0] if src else ""
        src = str(src or "")
        if src:
            row = {"key": _base_name(src), "value": "", "type": "file",
                   "file": src, "required": False, "desc": "", "example": ""}
            return "form-data", json.dumps([row], ensure_ascii=False)
        return "none", ""

    if mode == "graphql":
        g = body.get("graphql")
        if isinstance(g, dict) and g:
            return "json", json.dumps(g, ensure_ascii=False, indent=2)
        return "none", ""

    return "none", ""


def _kv_row(item):
    """urlencoded 一行。"""
    return {
        "key": str(item.get("key") or ""),
        "value": str(item.get("value") or ""),
        "type": "string",
        "file": "",
        "required": False,
        "desc": _text_of(item.get("description")),
        "example": "",
    }


def _form_row(item):
    """formdata 一行（file 类型要带上文件路径）。"""
    is_file = str(item.get("type") or "text").lower() == "file"
    src = item.get("src")
    if isinstance(src, list):
        src = src[0] if src else ""
    return {
        "key": str(item.get("key") or ""),
        "value": "" if is_file else str(item.get("value") or ""),
        "type": "file" if is_file else "string",
        "file": str(src or "") if is_file else "",
        "required": False,
        "desc": _text_of(item.get("description")),
        "example": "",
    }


def _pretty_json_if_valid(text):
    """language=json 的 raw：能解析就格式化一下，解析不动就原样保留。"""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except ValueError:
        return text


def _build_auth(auth):
    """Postman 的 auth 参数是 [{key, value}] 列表，拼回字典取值。

    ⚠️ 只认 request 级的 auth（集合级/folder 级的继承关系 Postman
    自己也是运行时算的，导入时强套容易填错）。认不出的类型一律 none。
    返回 (auth_type, auth_config)。
    """
    if not isinstance(auth, dict):
        return "none", {"username": "", "password": "", "token": ""}

    kind = _AUTH_MAP.get(str(auth.get("type") or "").lower())
    params = auth.get(kind) if kind else None
    # Postman v2.1 的 auth 参数是 [{key, value}] 数组，但老版本/第三方
    # 导出常是 {"username": ..., "password": ...} 对象形态 —— 不认的话
    # 凭据全被丢空，还带着 auth_type=basic 发出坏凭据（服务端 401）
    if isinstance(params, dict):
        table = {str(k): str(v or "") for k, v in params.items()}
    else:
        rows = [p for p in params or [] if isinstance(p, dict)]
        table = {str(p.get("key")): str(p.get("value") or "") for p in rows}

    if kind == "basic":
        return "basic", {"username": table.get("username", ""),
                         "password": table.get("password", ""), "token": ""}
    if kind == "bearer":
        return "bearer", {"username": "", "password": "",
                          "token": table.get("token", "")}
    return "none", {"username": "", "password": "", "token": ""}


def _request_name(item, method, url):
    name = str(item.get("name") or "").strip()
    if name:
        return name
    return "%s %s" % (method, _build_url(url))    # 连名字都没有：方法+地址


def _remark(item, request):
    """功能说明页的内容：描述 + 来源。"""
    lines = []
    desc = _text_of(request.get("description") or item.get("description"))
    if desc:
        lines.append(desc)
    lines.append("来源：Postman collection")
    return "\n".join(lines)


def _text_of(value):
    """description 可能是纯字符串，也可能是 {content: ...}，统一取文本。"""
    if isinstance(value, dict):
        value = value.get("content")
    return str(value or "").strip()


def _base_name(path):
    """文件路径 -> 文件名（file 模式补 key 用）。"""
    path = str(path or "").replace("\\", "/")
    return path.rsplit("/", 1)[-1]
