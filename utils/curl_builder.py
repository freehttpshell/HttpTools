#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把一次请求生成成可直接粘贴执行的 cURL 命令。

两个平台的差异（这是 Windows 版本存在的唯一理由）：

- **续行符**：Linux/macOS 用 `\\` + 换行；Windows cmd 用 `^` + 换行，
  PowerShell 用反引号。这里 Windows 版按 cmd + PowerShell 都认的
  单行输出（最保险，粘哪都能跑）。
- **引号**：Linux 用单引号包参数（内部单引号写成 '\''）；
  Windows cmd 用双引号包（内部 " 写成 \"，% 转义成 %%）；
  PowerShell 单引号会把内容原样输出，但 `$` 会不转义——所以 Windows
  版统一用双引号 + `\"`，cmd 与 PowerShell 都能正确处理。
- **换行拼接**：Windows 用 `^` 续行时 cmd 会吃掉缩进空格，容易出错，
  所以 Windows 版直接用单行（用 ^ 也是单行逻辑，这里选择不加续行符
  更稳），Linux 版按惯例每行一个参数。

生成时能带上的都带上：方法、全部请求头（含 Cookie / Content-Type）、
请求体、超时、重定向、跳过证书校验；表单里的文件用 `-F name=@path`。
"""

import json


# ---------------------------------------------------------------- 工具


def _quote_linux(text):
    """POSIX shell 单引号：内部单引号写成 '\\''。"""
    return "'" + str(text).replace("'", "'\\''") + "'"


def _quote_windows(text):
    """Windows：双引号包裹，只转义内部的双引号。

    **不要**把 % 转成 %%：双引号里 cmd 不展开变量，多出来的 % 会被
    原样交给 curl，URL 里带百分号编码（%E4%B8%AD）就废了。
    """
    s = str(text).replace('"', '\\"')
    return '"' + s + '"'


def _is_json(content_type, body_text):
    if "json" in (content_type or "").lower():
        return True
    t = (body_text or "").strip()
    if t[:1] in ("{", "["):
        try:
            json.loads(t)
            return True
        except (ValueError, TypeError):
            return False
    return False


def _pretty_json(text):
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        return text


# ---------------------------------------------------------------- 主体


def _emit_json(text):
    """cURL 里的 JSON 一律压成单行。

    为什么不用格式化后的多行：
    - Linux：单引号里带真实换行虽然 bash 能接受，但粘到某些终端/编辑器
      会被转成字面 \\n，服务端就可能收到坏 JSON；
    - Windows：多行必须靠 \\" 续接，而 cmd 会把 \\ 原样传给程序，
      服务端拿到的是 \\"name\\" 这种带反斜杠的坏数据。
    单行 + 转义最小，两个平台都稳。
    """
    try:
        return json.dumps(json.loads(text), ensure_ascii=False,
                          separators=(", ", ": "))
    except (ValueError, TypeError):
        return text.replace("\r", " ").replace("\n", " ")


def build_curl(result, platform="linux", pretty=False):
    """生成 cURL 命令。

    platform: 'linux' 或 'windows'，只影响换行/引号风格。
    pretty:  JSON 请求体是否格式化（格式化后更易读，但字节会变——
             只在 JSON 时生效，对绝大多数接口没影响）。
    """
    win = platform == "windows"
    url = getattr(result, "request_url", "") or ""
    method = (getattr(result, "request_method", "") or "GET").upper()
    headers = [(k, v) for k, v in (getattr(result, "request_headers", []) or [])
               if not str(k).startswith("__")]
    body = getattr(result, "request_body", b"") or b""
    form = list(getattr(result, "request_form", []) or [])

    # 从头的字典里取几个控制标志
    hmap = {}
    for k, v in headers:
        hmap.setdefault(str(k).lower(), v)
    ctype = hmap.get("content-type", "")

    tokens = ["curl"]

    # 方法：GET 是默认值，不写；HEAD 用 -I 更地道
    if method != "GET":
        tokens.append("-X %s" % method)

    # 重定向 / 跳过证书校验：按请求的实际设置生成，别无条件加 -L ——
    # 用户关了「跟随重定向」时工具返回 3xx 本体，复制的 curl 却跟到 200，
    # 命令行为和工具行为不一致会误导调试
    if getattr(result, "request_follow_redirects", True):
        tokens.append("-L")
    if url.lower().startswith("https") and not getattr(
            result, "request_verify_ssl", True):
        tokens.append("-k")                  # 与工具默认「不校验」一致
    timeout = getattr(result, "request_timeout", 0)
    if timeout:
        tokens.append("--max-time %s" % timeout)

    # 请求体：表单 vs 原始
    use_form = bool(form) and ctype and "multipart/form-data" in ctype.lower()
    if use_form:
        for row in form:
            key = str(row.get("key", ""))
            if not key:
                continue
            kind = str(row.get("type", "") or "string")
            if kind == "file":
                path = row.get("file") or ""
                if path:
                    tokens.append("-F %s=@%s" % (key, path))
            else:
                val = row.get("value", "")
                # http_client._coerce_value 同时认 boolean 和 bool，
                # 这里也一样（Swagger 导入的 formData 产出 "boolean"）
                if kind in ("bool", "boolean"):
                    val = "true" if str(val).lower() in ("1", "true") else "false"
                tokens.append("-F %s=%s" % (key, val))
    elif body:
        text = body
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = body.decode("utf-8", errors="replace")
        if _is_json(ctype, text):
            text = _emit_json(text)
        tokens.append("--data-raw %s" % text)

    # 请求头：Content-Length 由 curl 自己算，别再传；Host 也交给 curl
    for k, v in headers:
        lk = str(k).lower()
        if lk in ("content-length", "host", "accept-encoding"):
            continue
        # multipart 的 Content-Type 带 boundary，curl 会自己生成，
        # 硬塞一个不匹配的 boundary 反而会让服务端解析失败
        if use_form and lk == "content-type":
            continue
        tokens.append("-H %s: %s" % (k, v))

    tokens.append(url)

    if win:
        return _join_windows(tokens)
    return _join_linux(tokens)


def _join_linux(tokens):
    """Linux/macOS：首行 curl，其余每行一个参数，用 \\ 续行。"""
    out = []
    for i, t in enumerate(tokens):
        if " " not in t and not _needs_quote_linux(t):
            piece = t
        else:
            piece = _quote_token_linux(t)
        if i == 0:
            out.append(piece)
        else:
            out.append("  " + piece)
    return " \\\n".join(out)


def _join_windows(tokens):
    """Windows：单行输出，粘进 cmd / PowerShell 都能直接跑。

    不加 ^ 续行——cmd 在续行时会吃掉行首缩进，多行写法经常玄学报错，
    单行最稳（想看换行的用户可以自己断）。
    """
    parts = []
    for t in tokens:
        parts.append(_quote_token_windows(t))
    return " ".join(parts)


def _needs_quote_linux(tok):
    return any(ch in tok for ch in " \t\"'$`\\&|;<>()*?[]{}~!#")


def _quote_token_linux(tok):
    """只有「参数值」需要包引号，`-X POST` 这种要拆开处理。"""
    parts = tok.split(" ", 1)
    if len(parts) == 1:
        return tok if not _needs_quote_linux(tok) else _quote_linux(tok)
    head, rest = parts
    return head + " " + _quote_linux(rest)


def _quote_token_windows(tok):
    parts = tok.split(" ", 1)
    if len(parts) == 1:
        return tok if not _needs_quote_windows(tok) else _quote_windows(tok)
    head, rest = parts
    return head + " " + _quote_windows(rest)


def _needs_quote_windows(tok):
    return any(ch in tok for ch in ' \t"&|<>^%')
