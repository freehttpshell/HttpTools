#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Swagger 2.0 文档导入。

把 swagger.json 里 `paths` 下的**每个操作**拆成一个请求：URL、Query
参数、Header 参数、Body 都按文档填好，名字用 summary（没有就 operationId）。

这个模块**只做解析**（文件文本 -> 请求字段字典），不碰数据库，方便单测；
建目录、写库在 views/main_window.py 的 `_apply_swagger_import()` 里。

格式不合规一律抛 `SwaggerFormatError`，异常文本就是给用户看的提示 ——
所以每条都要说清「哪里不对」，不要写 traceback 式的话。
"""

import json

# 支持的方法：不在这四个里的（PATCH / HEAD / OPTIONS / TRACE）一律按 POST 导
ALLOWED_METHODS = ("GET", "POST", "PUT", "DELETE")
FALLBACK_METHOD = "POST"

# Swagger 2.0 里 path item 下可能出现的操作键
_HTTP_METHODS = ("get", "post", "put", "delete", "patch", "head", "options",
                 "trace")

# 由 schema 生成示例 JSON 时最多递归几层（definition 之间可能循环引用）
_MAX_SCHEMA_DEPTH = 4


class SwaggerFormatError(ValueError):
    """文件不是可用的 Swagger 2.0 文档。文本直接展示给用户。"""


# ---------------------------------------------------------------- 校验

def load_swagger2(text):
    """校验并返回解析后的文档（dict）；格式不对抛 SwaggerFormatError。"""
    if not (text or "").strip():
        raise SwaggerFormatError("文件是空的。")

    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise SwaggerFormatError(
            "不是合法的 JSON 文件：%s" % exc)

    if not isinstance(doc, dict):
        raise SwaggerFormatError("JSON 顶层应该是一个对象（{...}）。")

    # 先单独认一下 OpenAPI 3：这种情况最常见，提示要具体
    if "swagger" not in doc and "openapi" in doc:
        raise SwaggerFormatError(
            "这是 OpenAPI %s 文件，本工具只支持 Swagger 2.0"
            "（顶层要有 \"swagger\": \"2.0\"）。" % doc.get("openapi"))

    version = doc.get("swagger")
    if version is None:
        raise SwaggerFormatError(
            "缺少 swagger 版本字段，不像是 Swagger 2.0 导出的文件"
            "（顶层应有 \"swagger\": \"2.0\"）。")
    if not str(version).strip().startswith("2"):
        raise SwaggerFormatError(
            "swagger 版本是 %s，本工具只支持 2.0。" % version)

    paths = doc.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise SwaggerFormatError(
            "缺少 paths 定义（或 paths 是空的），没有可导入的接口。")

    if not any(True for _ in iter_operations(doc)):
        raise SwaggerFormatError(
            "paths 里没有找到任何接口（get / post / put / delete 等都没出现）。")

    return doc


def iter_operations(doc):
    """逐个产出 (path, http_method 小写, operation 字典, path 级公共参数)。"""
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        shared = item.get("parameters") or []
        for method in _HTTP_METHODS:
            op = item.get(method)
            if isinstance(op, dict):
                yield path, method, op, shared


# ---------------------------------------------------------------- 解析

def build_requests(doc):
    """把整份文档拆成请求字段列表（每项可直接喂给 repo.update_request）。"""
    return [build_request(doc, *args) for args in iter_operations(doc)]


def build_request(doc, path, http_method, op, shared_params=()):
    """单个操作 -> 请求字段字典（键名与 repo._COLMAP 一致）。"""
    method = http_method.upper()
    if method not in ALLOWED_METHODS:
        method = FALLBACK_METHOD

    params = _merge_params(doc, shared_params, op.get("parameters") or [])
    query, headers, path_params, body_param, form_params = _split_params(params)
    body_type, body_content = _build_body(doc, op, body_param, form_params)

    return {
        "name": _request_name(path, http_method, op),
        "method": method,
        "url": build_url(doc, path),
        "query_params": query,
        "headers": headers,
        "cookies": [],
        "body_type": body_type,
        "body_content": body_content,
        "auth_type": "none",
        "auth_config": {"username": "", "password": "", "token": ""},
        "remark": _remark(doc, path, http_method, op, path_params),
        "response_example": _response_example(doc, op),
    }


def build_url(doc, path):
    """schemes + host + basePath + path 拼出完整地址。

    文档没写 host 时返回 basePath + path（相对地址）：这时只能靠用户自己
    补域名，**不要**瞎猜个 localhost 出来 —— 猜错了发出去更误导。
    """
    schemes = [str(s).lower() for s in (doc.get("schemes") or [])]
    scheme = "https" if "https" in schemes else (schemes[0] if schemes else "http")

    host = str(doc.get("host") or "").strip()
    base = str(doc.get("basePath") or "").strip()
    if base == "/":
        base = ""
    elif base and not base.startswith("/"):
        base = "/" + base

    if host:
        return "%s://%s%s%s" % (scheme, host, base, path)
    return "%s%s" % (base, path)


def _request_name(path, http_method, op):
    summary = str(op.get("summary") or "").strip()
    if summary:
        return summary
    operation_id = str(op.get("operationId") or "").strip()
    if operation_id:
        return operation_id
    return "%s %s" % (http_method.upper(), path)


def _resolve_ref(doc, obj):
    """展开 $ref（只处理文档内部引用 #/...）。解析不了就给空字典。"""
    hops = 0
    while isinstance(obj, dict) and "$ref" in obj and hops < 10:
        ref = str(obj.get("$ref") or "")
        if not ref.startswith("#"):
            return {}
        target = doc
        for part in ref.lstrip("#/").split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            target = target.get(part) if isinstance(target, dict) else None
        if not isinstance(target, dict):
            return {}
        obj = target
        hops += 1
    return obj or {}


def _merge_params(doc, shared, own):
    """path 级公共参数 + 操作自己的参数，同名（name+in）以操作为准。"""
    merged = {}
    for raw in list(shared or []) + list(own or []):
        param = _resolve_ref(doc, raw)
        name = str(param.get("name") or "").strip()
        if not name:
            continue
        merged[(name, str(param.get("in") or "").lower())] = param
    return list(merged.values())


def _param_example(param):
    """参数示例值：example / x-example / default / enum 第一项 / 空。"""
    for key in ("x-example", "example", "default"):
        if param.get(key) not in (None, ""):
            return param[key]
    enum = param.get("enum") or []
    if enum:
        return enum[0]
    return ""


def _split_params(params):
    """按 in 分类：query 行、header 行、path 参数、body 参数、formData 参数。"""
    query, headers, path_params, form_params = [], [], [], []
    body_param = None
    for param in params:
        where = str(param.get("in") or "").lower()
        name = str(param.get("name") or "")
        if where == "query":
            example = _param_example(param)
            query.append({
                "key": name,
                "value": "" if example == "" else str(example),
                "enabled": True,
                "required": bool(param.get("required")),
                "desc": str(param.get("description") or ""),
                "example": "" if example == "" else str(example),
            })
        elif where == "header":
            example = _param_example(param)
            headers.append({
                "key": name,
                "value": "" if example == "" else str(example),
                "enabled": True,
            })
        elif where == "path":
            path_params.append(param)
        elif where == "body":
            body_param = param
        elif where == "formdata":
            form_params.append(param)
    return query, headers, path_params, body_param, form_params


def _form_type(param):
    """formData 参数类型 -> 表单表认的英文类型值。"""
    kind = str(param.get("type") or "string").lower()
    if kind == "file":
        return "file"
    if kind in ("integer", "number"):
        return "number"
    if kind == "boolean":
        return "boolean"
    return "string"


def _build_body(doc, op, body_param, form_params):
    """返回 (body_type, body_content)。

    - 有 in=body 的参数：按 schema 生成示例 JSON，存成 json 文本
    - 有 formData 参数：按 consumes 决定 form-data / urlencode（行 JSON 文本）
    - 都没有：none
    """
    if body_param is not None:
        schema = _resolve_ref(doc, body_param.get("schema") or {})
        example = _example_value(schema, doc)
        if isinstance(example, (dict, list)):
            return "json", json.dumps(example, ensure_ascii=False, indent=2)
        # schema 解析不出来：留空体，把参数说明写进去当提示
        return "json", ""

    if form_params:
        rows = []
        for param in form_params:
            example = _param_example(param)
            rows.append({
                "key": str(param.get("name") or ""),
                "value": "" if param.get("type") == "file" else (
                    "" if example == "" else str(example)),
                "type": _form_type(param),
                "file": "",
                "required": bool(param.get("required")),
                "desc": str(param.get("description") or ""),
                "example": "" if example == "" else str(example),
            })
        consumes = [str(c).lower() for c in
                    (op.get("consumes") or doc.get("consumes") or [])]
        multipart = any("multipart/form-data" in c for c in consumes)
        return ("form-data" if multipart else "urlencode",
                json.dumps(rows, ensure_ascii=False))

    return "none", ""


def _example_value(schema, doc, depth=0):
    """按 schema 造一个示例值（对象/数组递归，标量给类型默认值）。"""
    schema = _resolve_ref(doc, schema)
    if not isinstance(schema, dict) or not schema:
        return ""

    for key in ("example", "x-example", "default"):
        if schema.get(key) not in (None, ""):
            return schema[key]
    enum = schema.get("enum") or []
    if enum:
        return enum[0]

    kind = str(schema.get("type") or "").lower()
    if kind == "array":
        # 和 object 一样要限深：数组 items $ref 指回自己的定义
        # （循环引用文档很常见）会把递归打到 Python 递归上限直接崩
        if depth >= _MAX_SCHEMA_DEPTH:
            return []
        return [_example_value(schema.get("items"), doc, depth + 1)]
    if kind == "object" or "properties" in schema:
        if depth >= _MAX_SCHEMA_DEPTH:
            return {}
        return {name: _example_value(sub, doc, depth + 1)
                for name, sub in (schema.get("properties") or {}).items()}
    if kind in ("integer", "number"):
        return 0
    if kind == "boolean":
        return False
    return ""


def _remark(doc, path, http_method, op, path_params):
    """功能说明页的内容：分类、来源、operationId、路径参数提示。"""
    lines = []
    tags = [t for t in (op.get("tags") or []) if t]
    if tags:
        lines.append("分类：%s" % "、".join(str(t) for t in tags))
    description = str(op.get("description") or "").strip()
    if description:
        lines.append(description)
    if op.get("operationId"):
        lines.append("operationId：%s" % op["operationId"])
    lines.append("来源：Swagger 2.0  %s %s" % (http_method.upper(), path))
    if path_params:
        parts = []
        for param in path_params:
            desc = str(param.get("description") or "").strip()
            parts.append("{%s}%s" % (param.get("name"),
                                     "（%s）" % desc if desc else ""))
        lines.append("路径参数需要在 URL 里替换：%s" % "、".join(parts))
    return "\n".join(lines)


def _response_example(doc, op):
    """从响应的 schema 生成示例（填到「响应示例」页，发送时不会被覆盖）。"""
    responses = op.get("responses") or {}
    if not isinstance(responses, dict):
        return ""

    picked = None
    for code in ("200", "201", "0", "default"):
        if code in responses:
            picked = responses[code]
            break
    if picked is None:
        for code, response in responses.items():
            if str(code).startswith("2"):
                picked = response
                break
    if not isinstance(picked, dict):
        return ""

    schema = _resolve_ref(doc, picked.get("schema") or {})
    if not schema:
        return ""
    example = _example_value(schema, doc)
    if not isinstance(example, (dict, list)):
        return ""
    return json.dumps(example, ensure_ascii=False, indent=2)
