#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTTP 状态码配色。

响应头页的状态徽章、请求信息页的重定向链都要按 2xx/3xx/4xx/5xx 上色，
放在一处免得两边各写一份、以后改色还得找两遍。
"""

_OK = "#2E9E5B"        # 2xx 成功
_REDIRECT = "#2F6FD0"  # 3xx 跳转
_WARN = "#E08A2B"      # 4xx 客户端错误
_ERROR = "#D64545"     # 5xx 服务端错误
_MUTED = "#7C8DA6"     # 无状态码 / 未知


def status_color(code):
    try:
        code = int(code)
    except (TypeError, ValueError):
        return _MUTED
    if 200 <= code < 300:
        return _OK
    if 300 <= code < 400:
        return _REDIRECT
    if 400 <= code < 500:
        return _WARN
    if code >= 500:
        return _ERROR
    return _MUTED
