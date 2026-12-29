#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""HTTP 客户端发送器。

只依赖标准库 urllib，不引入 requests —— 保持 requirements 精简，且
Nuitka 打包时少一堆动态导入。

对外暴露 send_request()，在后台线程里跑，通过回调把结果抛回 UI 线程。
"""

import json
import gzip
import re
import socket
import ssl
import time
import zlib
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import (
    HTTPRedirectHandler, HTTPSHandler, Request, build_opener, urlopen,
)

# 需要放行 body 的方法
BODY_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# Content-Type → 下载时的默认文件扩展名（只在 URL 里拿不到文件名时兜底）
_EXT_BY_CONTENT_TYPE = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
    "image/x-icon": ".ico",
    "image/tiff": ".tiff",
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/gzip": ".gz",
    "application/x-tar": ".tar",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/json": ".json",
    "text/html": ".html",
    "text/xml": ".xml",
    "application/xml": ".xml",
    "text/csv": ".csv",
    "text/plain": ".txt",
}

# 这些类型虽然是「application/…」且名字里常带 xml，但实际是打包好的
# 二进制文件，不能当文本显示，也不该走 XML 高亮。
_BINARY_CONTENT_TYPES = {
    "application/pdf", "application/zip", "application/gzip",
    "application/x-tar", "application/x-7z-compressed",
    "application/x-rar-compressed", "application/octet-stream",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-outlook", "application/wasm",
}


class Cancelled(Exception):
    """用户主动停止请求。逐块读取时抛出，走到外层被翻译成错误信息。"""


class HTTPResult:
    """一次请求的完整结果。"""

    __slots__ = (
        "ok", "status", "reason", "headers", "body", "elapsed",
        "size", "final_url", "error", "cookies", "history", "cancelled",
        "request_headers", "request_url", "request_method", "request_body",
        "_header_case", "request_query", "request_form",
        "request_timeout", "request_verify_ssl", "request_follow_redirects",
    )

    def __init__(self):
        self.ok = False
        self.status = 0
        self.reason = ""
        self.headers = []          # [(name, value), ...] 保持顺序
        self.body = b""
        self.elapsed = 0.0
        self.size = 0
        self.final_url = ""
        self.error = ""
        self.cookies = []
        self.history = []
        self.cancelled = False     # 用户点了「停止」
        # 这次实际发出去的请求（含 urllib 自动补的 Host/Accept-Encoding 等），
        # 界面「请求头」页直接展示，方便对照调试
        self.request_headers = []
        self.request_url = ""
        self.request_method = ""
        self.request_body = b""
        self._header_case = {}
        # Query 参数与表单参数的结构化副本，界面「请求信息」页按两列展示
        self.request_query = []      # [(k, v), ...]
        self.request_form = []       # [{key, value, type, file}, ...]
        # 生成 cURL 时要用：超时秒数、是否校验证书、是否跟随重定向
        self.request_timeout = 0
        self.request_verify_ssl = True
        self.request_follow_redirects = True

    def request_headers_text(self):
        """实际发出的请求头，按「Name: Value」一行一条。

        开头一行请求行，末尾按需附请求体大小。
        """
        lines = []
        if self.request_method or self.request_url:
            lines.append("%s %s HTTP/1.1" % (self.request_method or "",
                                             self.request_url or ""))
            lines.append("")
        for k, v in self.request_headers:
            if k.startswith("__"):     # 内部标记，不展示
                continue
            lines.append("%s: %s" % (k, v))
        body_len = len(self.request_body or b"")
        if body_len:
            lines.append("")
            lines.append("请求体：%d 字节" % body_len)
        return "\n".join(lines)

    def headers_text(self):
        return "\n".join("%s: %s" % (k, v) for k, v in self.headers)

    def content_type(self):
        """响应头里的 Content-Type（小写，不含 charset 参数）。"""
        for k, v in self.headers:
            if k.lower() == "content-type":
                return v.split(";")[0].strip().lower()
        return ""

    def raw_content_type(self):
        """完整 Content-Type，含 charset 等参数。"""
        for k, v in self.headers:
            if k.lower() == "content-type":
                return v
        return ""

    def charset(self):
        ctype = self.raw_content_type().lower()
        if "charset=" in ctype:
            return ctype.split("charset=", 1)[1].split(";")[0].strip().strip('"')
        return None

    def body_kind(self):
        """响应体该按什么方式展示。

        返回 'image' / 'html' / 'json' / 'xml' / 'text' / 'binary' 之一。
        界面对应：图片直接渲染，html/json/xml 高亮，其它按纯文本，
        文件类（pdf/zip/office…）只给下载。
        """
        ct = self.content_type()
        if ct.startswith("image/"):
            if ct == "image/svg+xml":
                return "xml"      # SVG 本身是文本，可读可高亮
            return "image"
        # 先判文件类：xlsx/docx 的类型名里带 xml，不能让它被当成 XML 文本
        if ct in _EXT_BY_CONTENT_TYPE and ct in _BINARY_CONTENT_TYPES:
            return "binary"
        if "html" in ct:
            return "html"
        if "json" in ct:
            return "json"
        if "xml" in ct:
            return "xml"
        if ct.startswith("text/") or ct in (
                "application/javascript", "application/x-javascript"):
            return "text"
        if ct in ("application/x-www-form-urlencoded",):
            return "text"
        # 没有 Content-Type 或类型不认识：能当文本解就按文本，否则二进制
        if not ct:
            return "text"
        return "binary"

    def is_binary(self):
        return self.body_kind() == "binary"

    def suggested_filename(self):
        """给「下载」用的默认文件名。

        优先级：Content-Disposition 里的 filename > URL 最后一段 > 按类型猜。
        """
        from urllib.parse import unquote, urlsplit

        # 1) 服务器明确给的文件名最可信（支持 RFC 5987 的 filename*=）
        cd = ""
        for k, v in self.headers:
            if k.lower() == "content-disposition":
                cd = v
                break
        if cd:
            m = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", cd, re.I)
            if not m:
                m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd, re.I)
            if m:
                name = unquote(m.group(1).strip())
                if name and len(name) <= 120:
                    return name

        # 2) URL 最后一段
        name = ""
        try:
            path = urlsplit(self.final_url or "").path
            name = unquote(path.rstrip("/").rsplit("/", 1)[-1])
        except (ValueError, AttributeError):
            name = ""
        if not name or "." not in name or len(name) > 120:
            name = ""

        if name:
            return name

        # 3) 按 Content-Type 猜扩展名
        ext = _EXT_BY_CONTENT_TYPE.get(self.content_type(), "")
        if not ext:
            kind = self.body_kind()
            ext = {"html": ".html", "json": ".json", "xml": ".xml",
                   "image": ".png"}.get(kind, ".txt")
        return "response%s" % ext

    def body_text(self):
        """按响应头猜编码，尽量还原成可读文本。"""
        charset = self.charset()
        for enc in (charset, "utf-8", "gbk", "latin-1"):
            if not enc:
                continue
            try:
                return self.body.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return self.body.decode("utf-8", errors="replace")

    def size_text(self):
        if self.size < 1024:
            return "%d B" % self.size
        if self.size < 1024 * 1024:
            return "%.2f KB" % (self.size / 1024.0)
        return "%.2f MB" % (self.size / 1024.0 / 1024.0)


def _normalize_pairs(items):
    """把 [{'key':..,'value':..}] 或 [(k,v)] 统一成 [(k, v)]。

    界面层传的是 dict 列表，直接 for k, v in items 会去遍历 dict 的键，
    报 "too many values to unpack"。这里统一收口。

    注意：启用开关（enabled）的过滤在界面层发送前就做了（Params /
    Headers / Cookie / 全局配置都一样），到这里的数据都是要发的；
    老数据里残留的 enabled=False 也照发——否则用户明明看到有值却
    没发出去。
    """
    out = []
    for it in items or []:
        if isinstance(it, dict):
            key = it.get("key", "")
            val = it.get("value", "")
        elif isinstance(it, (list, tuple)) and len(it) == 2:
            key, val = it
        else:
            continue
        if key:
            out.append((str(key), "" if val is None else str(val)))
    return out


def _parse_cookie_header(value):
    """把 "a=1; b=2" 拆成 [("a", "1"), ("b", "2")]。"""
    out = []
    for part in (value or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            if k:
                out.append((k, v.strip()))
        else:
            out.append((part, ""))
    return out


def _has_http_scheme(url):
    """URL 是否以 http:// 或 https:// 开头（忽略大小写）。"""
    low = (url or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def apply_environment_url(url, base_url):
    """把环境默认地址直接拼到相对请求地址前面。

    只有当前请求**不是** http(s):// 开头时才拼；已经是完整地址则原样返回。
    拼接就是字符串直连（``base + url``），不自动补斜杠、也不去斜杠：
    用户怎么填就怎么拼，例如 ``http://host/api`` + ``/users`` →
    ``http://host/api/users``；``http://host/api`` + ``users`` →
    ``http://host/apiusers``。
    """
    url = (url or "").strip()
    base = (base_url or "").strip()
    if not base or not url or _has_http_scheme(url):
        return url
    return base + url


def _merge_global_headers(req_headers, req_cookies, global_headers=None,
                          global_cookies=None, env_headers=None):
    """把全局 Header / Cookie 并进请求的 Header，返回最终的 header 字典。

    **Cookie 是特殊的：所有来源的 cookie 融合成一条 `Cookie` 头。**
    其它 Header 各自独立，同名的按优先级覆盖，不融合。

    Cookie 优先级（高 → 低）：
        **请求 Header 的 Cookie > 请求 Cookie > 环境 Header 的 Cookie >
        全局 Header 的 Cookie > 全局 Cookie**
    其它 Header 优先级（高 → 低）：
        **请求 Header > 环境 Header > 全局 Header**

    落地规则：
    - **普通 Header 按名字覆盖**（不区分大小写）：请求里写了同名头就以请求的为准，
      全局的被顶掉；全局里不冲突的那些会补进来。
      ⚠️ **同名是「顶掉」不是「拼在一起」** —— 两个 `Accept` 头拼起来发出去
      服务器没法解析，那不是合并，那是制造垃圾数据。
    - **Cookie 一律拆成一个个 cookie 参与融合**，从低到高依次覆盖同名项：
      全局 Cookie 表 → 全局 Header 的 `Cookie` 行 → 请求 Cookie 表
      → 请求 Header 的 `Cookie` 行。
      所以**同名的 cookie 由优先级高的那个胜出，不同名的全都保留**，
      最后拼成一条 `Cookie: a=1; b=2`。

    ⚠️ **请求 Header 里的 `Cookie` 行也必须拆开融合**（老行为是「整条照用，
    Cookie 页的内容全丢」）：用户在 Headers 里手写 `Cookie: sid=1`，
    Cookie 页里还有 `token=2`，那应该发出 `sid=1; token=2`，
    而不是把 `token=2` 挤掉。整条照用会让「在 Headers 里加一个 Cookie」
    把 Cookie 页整个废掉，这是很坑人的行为。
    """
    req_headers = req_headers or {}
    out = {}
    # name 小写 -> 实际写入的键名（保留用户写的大小写）
    lower_index = {}

    def _put(key, value):
        key = (key or "").strip()
        if not key:
            return
        lk = key.lower()
        old = lower_index.get(lk)
        if old is not None and old != key:
            out.pop(old, None)
        out[key] = value
        lower_index[lk] = key

    def _take_cookie_rows(pairs):
        """从 (key, value) 列表里摘出**所有** `Cookie` 行。

        `Cookie` 行要单独处理（它是一整串 cookie，不是普通头）。
        全局 Header 表不做重名去重，用户可以写多行 Cookie —— 只摘第一行
        的话，剩下的会被当普通头塞回去再被整体覆盖，值就静默丢了。
        返回 (其余行, [cookie 原文, ...])。
        """
        rest = []
        raws = []
        for k, v in pairs:
            if (k or "").strip().lower() == "cookie":
                raws.append(v)
            else:
                rest.append((k, v))
        return rest, raws

    # ---- 请求 Header：拆出 Cookie 行，其余的按名字合并（最高优先级）
    req_pairs = list(req_headers.items())
    req_pairs, req_cookie_raws = _take_cookie_rows(req_pairs)

    # ---- 全局 / 环境 Header
    global_pairs = [(k, v) for k, v in (global_headers or [])]
    global_pairs, global_cookie_raws = _take_cookie_rows(global_pairs)
    env_pairs = [(k, v) for k, v in (env_headers or [])]
    env_pairs, env_cookie_raws = _take_cookie_rows(env_pairs)

    # 全局 Header 打底 → 环境 Header → 请求 Header（后者覆盖前者）
    for k, v in global_pairs:
        _put(k, v)
    for k, v in env_pairs:
        _put(k, v)
    # 请求 Header 覆盖同名（优先级最高）
    for k, v in req_pairs:
        _put(k, v)

    # ---- Cookie 融合（从低到高覆盖同名项）
    merged_cookies = []
    cookie_index = {}

    def _put_cookie(name, value):
        name = (name or "").strip()
        if not name:
            return
        lk = name.lower()
        if lk in cookie_index:
            merged_cookies[cookie_index[lk]] = (name, value)
        else:
            cookie_index[lk] = len(merged_cookies)
            merged_cookies.append((name, value))

    # 1) 全局 Cookie 表（最低）
    for k, v in _normalize_pairs(global_cookies):
        _put_cookie(k, v)
    # 2) 全局 Header 里的 Cookie 行（可能不止一行，按书写顺序覆盖）
    for raw in global_cookie_raws:
        for k, v in _parse_cookie_header(raw):
            _put_cookie(k, v)
    # 2.5) 环境 Header 里的 Cookie 行（高于全局，低于请求）
    for raw in env_cookie_raws:
        for k, v in _parse_cookie_header(raw):
            _put_cookie(k, v)
    # 3) 请求 Cookie 表
    for k, v in _normalize_pairs(req_cookies):
        _put_cookie(k, v)
    # 4) 请求 Header 里的 Cookie 行（最高）
    for raw in req_cookie_raws:
        for k, v in _parse_cookie_header(raw):
            _put_cookie(k, v)

    # ---- 定最终的 Cookie 头
    if merged_cookies:
        out["Cookie"] = "; ".join("%s=%s" % (k, v) for k, v in merged_cookies)
        lower_index["cookie"] = "Cookie"
    elif req_cookie_raws:
        # 写了 Cookie 头但一个 cookie 都解析不出来（比如值是空的）：
        # 原样保留，别把用户写的东西弄丢了
        out["Cookie"] = ("; ".join(r for r in req_cookie_raws if r)
                         or req_cookie_raws[0])
        lower_index["cookie"] = "Cookie"

    return out


def _decode_body(raw, encoding):
    """解压响应体。服务器声明了什么就解什么，解不开就原样返回。"""
    if not encoding:
        return raw
    enc = encoding.lower().strip()
    try:
        if enc == "gzip":
            return gzip.decompress(raw)
        if enc == "deflate":
            try:
                return zlib.decompress(raw)
            except zlib.error:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
        if enc in ("br", "zstd"):
            # 标准库没有 brotli/zstd 解码器，交给调用方按原始字节处理
            return raw
    except Exception:
        return raw
    return raw


def _coerce_value(row):
    """按行里的类型把 value 转成发送用的字符串。

    - number：能转就转成规范数字文本，转不动就按原样发
    - boolean -> "true" / "false"（老版本库里的 "bool" 一样认）
    - 其余（string）原样

    ⚠️ 布尔这里必须同时认 `boolean` 和 `bool`：界面的类型值已改成
    `boolean`，但老库里那些行存的还是 `bool`，只认新值会让老请求
    的布尔值按普通字符串原样发出去（`b1=1` 而不是 `b1=true`）。
    """
    t = (row.get("type") or "string").strip().lower()
    v = row.get("value") or ""
    if t in ("boolean", "bool"):
        s = str(v).strip().lower()
        return "false" if s in ("false", "0", "no", "否", "") else "true"
    if t == "number":
        s = str(v).strip()
        try:
            f = float(s)
            if f.is_integer() and "." not in s and "e" not in s.lower():
                return str(int(f))
            return str(f)
        except ValueError:
            return s
    return v


def _build_urlencoded(rows):
    """x-www-form-urlencoded：按类型转换后 urlencode。"""
    pairs = [(r["key"], _coerce_value(r)) for r in rows]
    return urlencode(pairs, doseq=True).encode("utf-8"), \
        "application/x-www-form-urlencoded; charset=utf-8"


def _build_multipart(rows):
    """form-data：手工拼 multipart/form-data，文件行读原始字节。"""
    import os
    import uuid
    boundary = "----HttpTools%s" % uuid.uuid4().hex
    buf = bytearray()
    for r in rows:
        key = r["key"]
        buf += ("--%s\r\n" % boundary).encode("utf-8")
        if r.get("type") == "file" and r.get("file"):
            fname = os.path.basename(r["file"])
            buf += ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                    % (key, fname)).encode("utf-8")
            buf += b"Content-Type: application/octet-stream\r\n\r\n"
            with open(r["file"], "rb") as f:
                buf += f.read()
            buf += b"\r\n"
        else:
            buf += ('Content-Disposition: form-data; name="%s"\r\n\r\n'
                    % key).encode("utf-8")
            buf += str(_coerce_value(r)).encode("utf-8")
            buf += b"\r\n"
    buf += ("--%s--\r\n" % boundary).encode("utf-8")
    return bytes(buf), "multipart/form-data; boundary=%s" % boundary


def _build_body(method, body_type, body_text, form_rows):
    """按 body 类型组装请求体。返回 (bytes, content_type)。

    form_rows 是 FormTable 的行数据 [{key, value, type, file}]，
    只在 body_type 是 form-data / urlencode 时使用。
    """
    method = (method or "GET").upper()
    if method not in BODY_METHODS or body_type in (None, "", "none"):
        return None, None

    text = body_text or ""

    if body_type == "form-data":
        rows = [r for r in (form_rows or [])
                if (r.get("key") or "").strip()
                and (r.get("type") != "file" or r.get("file"))]
        if not rows:
            return None, None
        return _build_multipart(rows)

    if body_type == "urlencode":
        rows = [r for r in (form_rows or []) if (r.get("key") or "").strip()]
        if not rows:
            return None, None
        return _build_urlencoded(rows)

    if body_type == "json":
        # 允许用户偷懒只写半截 JSON，尽力补齐，避免因为一个逗号发不出去
        candidate = text.strip()
        if candidate:
            try:
                json.loads(candidate)
            except ValueError:
                fixed = candidate
                # 去掉尾逗号
                while fixed.endswith(","):
                    fixed = fixed[:-1]
                try:
                    json.loads(fixed)
                    candidate = fixed
                except ValueError:
                    pass
            payload = candidate
        else:
            payload = ""
        return payload.encode("utf-8"), "application/json; charset=utf-8"

    if body_type == "xml":
        return text.encode("utf-8"), "application/xml; charset=utf-8"

    # raw：原样发出，不擅自加 content-type
    return text.encode("utf-8"), None


def _apply_auth(url, auth_type, auth_cfg):
    """按认证方式往 header / url 上打补丁。"""
    headers = {}
    cfg = auth_cfg or {}
    at = (auth_type or "none").lower()
    if at == "basic":
        import base64
        token = base64.b64encode(
            ("%s:%s" % (cfg.get("username", ""), cfg.get("password", "")))
            .encode("utf-8")
        ).decode("ascii")
        headers["Authorization"] = "Basic " + token
    elif at == "bearer":
        headers["Authorization"] = "Bearer " + cfg.get("token", "")
    return headers, url


def _request_headers_for_display(url, headers, payload):
    """拼出「实际发出」的请求头列表，供界面「请求头」页展示。

    urllib 在 do_open 里才补 Host / Accept-Encoding / Content-Length，
    header_items() 拿不到这些；这里按 urllib 的规则自己补齐，
    再把用户写的头放在前面（保持原有顺序与大小写）。
    """
    from urllib.parse import urlsplit as _split

    pairs = []
    seen = set()
    for k, v in (headers or {}).items():
        if k.startswith("__"):        # 内部标记，不展示
            continue
        pairs.append((k, v))
        seen.add(k.lower())

    try:
        host = _split(url).netloc
    except ValueError:
        host = ""
    if host and "host" not in seen:
        pairs.insert(0, ("Host", host))
    if "accept-encoding" not in seen:
        pairs.append(("Accept-Encoding", "identity"))
    if payload and "content-length" not in seen:
        pairs.append(("Content-Length", str(len(payload))))
    return pairs


def _record_request(req_or_err, result):
    """把「实际发出的请求」记到 result 上，界面「请求头」页要用。

    正常路径已经提前记好了；这里兜住 4xx/5xx 的错误分支——
    urllib 抛的 HTTPError 本身也带 Request，取出来即可。
    """
    req = getattr(req_or_err, "request", None) or getattr(req_or_err, "req", None)
    if req is None:
        return
    # 正常路径已经用 _request_headers_for_display 记过含 Host /
    # Accept-Encoding / Content-Length 的完整报文；HTTPError 分支的
    # req.header_items() 只有用户手填的几项，别把完整报文覆盖掉。
    if getattr(result, "request_headers", None):
        return
    try:
        result.request_headers = sorted(
            req.header_items(), key=lambda kv: kv[0].lower())
        result.request_url = req.full_url
        result.request_method = req.get_method()
        result.request_body = req.data or b""
    except Exception:
        pass


def _aborted(cancel_flag):
    return cancel_flag is not None and cancel_flag.get("cancel", False)


def _open_cancellable(opener, req, timeout, cancel_flag):
    """打开连接，但能被「停止」打断。

    urllib 的 open() 是阻塞的，连接阶段卡住时（DNS 慢、目标不响应）
    光靠读循环里的检查是没用的——必须从外面把 socket 关掉才能让它
    立刻返回。所以在后台线程里跑 open()，主流程按小时间片轮询：
    用户点了停止就 shutdown 那个 socket，线程抛异常退出。
    """
    import threading

    box = {}

    def work():
        try:
            box["resp"] = opener.open(req, timeout=timeout)
        except BaseException as e:      # noqa: BLE001 - 要原样转交给等待方
            box["err"] = e

    th = threading.Thread(target=work, daemon=True)
    th.start()

    while True:
        if _aborted(cancel_flag):
            _abort_socket(box.get("resp"))
            # 等线程退出，最多 0.5s，避免留下僵尸连接
            th.join(0.5)
            raise Cancelled()
        th.join(0.02)          # 20ms 一次，点停止基本是瞬时响应
        if not th.is_alive():
            break

    if "resp" in box:
        return box["resp"]
    err = box.get("err")
    if err is not None:
        raise err
    raise URLError("连接失败")


def _abort_socket(resp):
    """尽量把响应底层 socket 关掉，让阻塞中的 read 立刻返回。"""
    if resp is None:
        return
    try:
        sock = resp.fp.raw._sock
    except AttributeError:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _read_cancellable(resp, cancel_flag, chunk=65536):
    """分块读取响应体，每块之间检查一次取消标记。

    timeout=0 时 socket 没有读超时，阻塞中的 read() 不会自己返回；
    「停止」由界面回调 cancel_flag['abort'] 关掉底层 socket 唤醒它。
    """
    buf = []
    read = resp.read
    while True:
        if _aborted(cancel_flag):
            _abort_socket(resp)
            raise Cancelled()
        try:
            data = read(chunk)
        except OSError:
            # socket 已被「停止」关掉，转成取消而不是网络错误
            if _aborted(cancel_flag):
                raise Cancelled()
            raise
        if not data:
            break
        buf.append(data)
    return b"".join(buf)


def send_request(method, url, params=None, headers=None, body_type="none",
                 body_text="", form_pairs=None, auth_type="none", auth_cfg=None,
                 timeout=0, follow_redirects=True, verify_ssl=False,
                 cancel_flag=None, cookies=None,
                 global_headers=None, global_cookies=None,
                 env_base_url=None, env_headers=None):
    """同步发送一次 HTTP 请求，返回 HTTPResult。调用方应放到工作线程里。

    `global_headers` / `global_cookies` 是全局配置里的键值对列表
    （可能为 None，表示没开全局功能）；`env_base_url` / `env_headers`
    是当前选中环境的默认地址和 Header。合并优先级见
    `_merge_global_headers`。
    """
    result = HTTPResult()
    start = time.time()
    recorder = None

    def aborted():
        return cancel_flag is not None and cancel_flag.get("cancel", False)

    try:
        if aborted():
            result.cancelled = True
            result.error = "请求已取消"
            return result

        method = (method or "GET").upper()
        url = (url or "").strip()
        if url:
            url = apply_environment_url(url, env_base_url)
        elif (env_base_url or "").strip():
            # 请求只写了 query（如 ?a=123）时基础地址为空：由环境默认地址
            # 充当基础地址，query 在下面按 params 拼到 URL 后面
            url = env_base_url.strip()
        if not url:
            result.error = "URL 不能为空"
            return result
        if not re_match_scheme(url):
            url = "http://" + url

        # Query 参数拼到 URL 上
        query_pairs = _normalize_pairs(params)
        result.request_query = list(query_pairs)
        result.request_form = [dict(r) for r in (form_pairs or [])
                               if isinstance(r, dict)]
        # 生成 cURL 命令需要这三个参数（--max-time / -k / -L）
        try:
            result.request_timeout = int(timeout or 0)
        except (TypeError, ValueError):
            result.request_timeout = 0
        result.request_verify_ssl = bool(verify_ssl)
        result.request_follow_redirects = bool(follow_redirects)
        if query_pairs:
            parts = urlsplit(url)
            existing = parts.query
            encoded = urlencode(query_pairs, doseq=True)
            merged = (existing + "&" + encoded) if existing else encoded
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, merged, parts.fragment))

        req_headers = {}
        for k, v in _normalize_pairs(headers):
            req_headers[k.strip()] = v

        # 环境 / 全局 Header 与请求 Header / Cookie 并进来。
        # 优先级：请求 Header(Cookie) > 环境 Header > 全局 Header(Cookie)
        req_headers = _merge_global_headers(
            req_headers, cookies, global_headers, global_cookies,
            env_headers=env_headers)

        auth_headers, url = _apply_auth(url, auth_type, auth_cfg)
        for k, v in auth_headers.items():
            if not k.startswith("__"):
                req_headers[k] = v

        payload, ctype = _build_body(method, body_type, body_text,
                                     form_pairs)
        if ctype and not any(k.lower() == "content-type" for k in req_headers):
            req_headers["Content-Type"] = ctype

        req = Request(url, data=payload, method=method)
        for k, v in req_headers.items():
            req.add_header(k, v)

        # 记下实际要发的内容。urllib 会自动补 Host / Accept-Encoding /
        # Content-Length 等，这些只有 header_items() 才看得到；界面
        # 「请求头」页展示这个合并后的结果，才是真发出去的东西。
        result.request_method = method
        result.request_url = url
        result.request_body = payload or b""
        result.request_headers = _request_headers_for_display(
            url, req_headers, payload)

        # SSL context 要挂在 HTTPSHandler 上：
        # OpenerDirector.open() 并不接受 context 参数（那是 HTTPSHandler 的）
        ctx = None
        if url.lower().startswith("https") and not verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE

        opener, recorder = _build_opener(follow_redirects, ctx)
        # 超时 0 秒 = 永不超时：给 urllib 传 None，socket 不设读超时
        resp = _open_cancellable(
            opener, req, int(timeout or 0) or None, cancel_flag)
        # 暴露给界面「停止」按钮：timeout=0 时 read() 可能无限阻塞，
        # 只能从外面把 socket 关掉把它唤醒（不设看门线程、不改超时语义）
        if isinstance(cancel_flag, dict):
            cancel_flag["abort"] = lambda: _abort_socket(resp)

        with resp:
            result.status = getattr(resp, "status", 0) or resp.getcode()
            result.reason = getattr(resp, "reason", "") or ""
            result.headers = list(resp.headers.items())
            result.final_url = resp.geturl()
            content_encoding = resp.headers.get("Content-Encoding")
            # 分块读：一次性 resp.read() 拿到完才返回，期间点「停止」
            # 完全没反应；分块后每个块之间都能检查取消标记。
            raw = _read_cancellable(resp, cancel_flag)
            if isinstance(cancel_flag, dict):
                cancel_flag.pop("abort", None)
            result.body = _decode_body(raw, content_encoding)
            try:
                result.cookies = [f"{c.name}={c.value}" for c in resp.cookies]
            except Exception:
                result.cookies = []

        result.ok = 200 <= result.status < 400
    except Cancelled:
        # 用户主动停止：不是错误，单独标记，界面按「已停止」展示
        result.cancelled = True
        result.error = "请求已取消"
        result.ok = False
    except HTTPError as e:
        # 4xx/5xx 本身也是有效响应，要能拿到响应体
        result.status = e.code
        result.reason = e.reason or ""
        # 重定向后才 4xx 的话，e.url 就是最后一跳的地址
        result.final_url = getattr(e, "url", "") or result.final_url
        try:
            result.headers = list(e.headers.items()) if e.headers else []
            result.body = _decode_body(e.read(), e.headers.get("Content-Encoding")
                                        if e.headers else None)
        except Exception:
            result.body = b""
        result.ok = False
        _record_request(e, result)
    except URLError as e:
        result.error = "网络错误: %s" % (e.reason,)
    except TimeoutError:
        result.error = "请求超时（%ss）" % timeout
    except Exception as e:
        result.error = "%s: %s" % (type(e).__name__, e)

    # 重定向链：从「发起时那个 URL」开始，每一跳记 状态码 + 该跳的地址，
    # 末尾补上最终响应。没有发生跳转就留空，界面据此决定是否展示。
    if recorder is not None and recorder.chain:
        chain = [{"status": h["status"], "reason": h["reason"],
                  "url": h["url"]} for h in recorder.chain]
        tail = result.final_url or recorder.chain[-1].get("next") or ""
        chain.append({"status": result.status, "reason": result.reason,
                      "url": tail})
        result.history = chain

    result.elapsed = (time.time() - start) * 1000.0
    result.size = len(result.body or b"")
    return result


def re_match_scheme(url):
    # scheme 大小写不敏感（HTTPS://EXAMPLE.COM 也是合法 URL）；
    # 这里漏判会拼出 http://HTTPS://... 这种畸形地址。
    low = url.lower()
    return low.startswith("http://") or low.startswith("https://")


def _build_opener(follow_redirects, ssl_ctx=None):
    """组装 opener。

    关闭证书校验时用自建的 HTTPSHandler，否则 urllib 自带 handler 会先按
    默认 context 拒掉握手，传入的 ssl_ctx 根本轮不到。

    返回 (opener, recorder)：recorder 只在「跟随重定向」时存在，用来把
    每一跳记下来给界面展示；不跟随时为 None（此时响应头里有 Location）。
    """
    handlers = []
    recorder = None
    if follow_redirects:
        recorder = _RedirectRecorder()
        handlers.append(recorder)
    else:
        handlers.append(_NoRedirect())
    if ssl_ctx is not None:
        handlers.append(HTTPSHandler(context=ssl_ctx))
    return build_opener(*handlers), recorder


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _RedirectRecorder(HTTPRedirectHandler):
    """跟随重定向，同时把「哪一跳、什么状态、跳到哪」记下来。

    urllib 跟完重定向只留一个最终 URL，中间过程全丢了；排查 301/302 链
    的时候恰恰要看中间那条。这里在 redirect_request 里存一份，父类照常
    返回新的 Request，跟随行为不受影响。
    """

    def __init__(self):
        super().__init__()
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            self.chain.append({"status": int(code), "reason": msg or "",
                               "url": req.full_url, "next": newurl})
        except Exception:
            pass
        return super().redirect_request(req, fp, code, msg, headers, newurl)
