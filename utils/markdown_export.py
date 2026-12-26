#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""把请求导出成 Markdown 接口文档。

为什么单独放一个模块：这一整块全是纯字符串拼接，没有任何 Qt 依赖，
拆出来就能用单元测试直接验格式，不用起界面。

一份文档的结构（对应 Apifox/YApi 那种接口文档）：

    # 请求名称                       <- H1，每个请求一个
    ## 1. 接口说明                   <- H2，序号从 1 开始
    ### 1.1 接口功能                <- H3
    ### 1.2 接口请求地址
    ### 1.3 请求方式
    ## 2. 请求示例
    ## 3. 请求参数说明
    ## 4. 响应示例
    ## 5. 响应参数说明

导出的数据一律来自 `repo.row_to_fields()` 的结果（结构化字段已反序列化成
list/dict），所以这个模块不碰数据库、不碰界面。
"""

import json
import os

# 参数表 / 响应表共用的空值占位。文档里不要留空单元格，那跟没写一样。
EMPTY = "无"


# ------------------------------------------------------------ 基础工具

def _esc(text):
    """Markdown 表格里的单元格文本。

    竖线会截断表格，换行会截断行，这两种字符必须转义；
    其余原样保留（中文文档不需要转义一堆反斜杠）。
    """
    text = "" if text is None else str(text)
    return text.replace("|", "\\|").replace("\r\n", " ").replace(
        "\n", " ").replace("\r", " ").strip()


def _table(headers, rows):
    """拼一张 Markdown 表格。rows 为空时返回空串（由调用方决定写「无」）。"""
    if not rows:
        return ""
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(_esc(c) for c in row) + " |")
    return "\n".join(lines)


def _rows_with_key(pairs):
    """Params / 表单数据里只留下填了参数名的行，空行不算数。

    没勾「启用」的参数（enabled=False）也跳过 —— 与发送行为一致：
    不发送的东西写进示例 URL / 参数说明里只会误导人。
    """
    out = []
    for p in pairs or []:
        if not isinstance(p, dict):
            continue
        if not p.get("enabled", True):
            continue
        if not str(p.get("key") or "").strip():
            continue
        out.append(p)
    return out


def _type_label(vtype):
    """表单类型列的名称，用**英文**，和界面下拉、库里存的值完全一致。

    界面上显示 string/number/boolean/file，导出的文档里也是这四个，
    读者不需要在中文和英文之间来回翻译。

    `bool` 是老版本库里的旧值（现在统一叫 `boolean`），一并兼容掉，
    否则老请求导出来会写一个界面上根本不存在的类型名。
    """
    v = (vtype or "").strip().lower()
    return {"bool": "boolean"}.get(v, v) or EMPTY


def _is_get(method):
    return (method or "").strip().upper() == "GET"


# ------------------------------------------------------- 请求示例 URL

def build_request_example(fields):
    """第 2 节：URL 拼上 Query 参数。"""
    url = (fields.get("url") or "").strip()
    params = _rows_with_key(fields.get("query_params"))
    if not params:
        return url or EMPTY
    # URL 自带 ? 时要接在后面，且把结尾多余的 ? / & 收拾干净：
    # `.../y?a=1` -> `.../y?a=1&id=123`，`.../y?` -> `.../y?id=123`
    head = url.rstrip("&")
    if "?" in head:
        if head.endswith("?"):
            # `.../y?` 去掉 ? 后是新 query 的开头，分隔符必须回到 ?
            head = head[:-1]
            sep = "?"
        else:
            sep = "&"
    else:
        sep = "?"
    pairs = []
    for p in params:
        val = p.get("value")
        if val is None or str(val).strip() == "":
            val = p.get("example") or EMPTY
        pairs.append("%s=%s" % (p.get("key"), val))
    return head + sep + "&".join(pairs)


# -------------------------------------------------- 第 3 节 请求参数说明

def _params_section(fields):
    """GET 看 Query 表；其它方法看表单；JSON 体格式化后贴代码块。"""
    method = fields.get("method") or "GET"
    body_type = (fields.get("body_type") or "none").lower()
    params = _rows_with_key(fields.get("query_params"))
    form_rows = []

    # form-data / urlencode 的行存在 BodyContent 里（JSON 文本）
    if body_type in ("form-data", "urlencode"):
        form_rows = _rows_with_key(_load_form_rows(fields.get("body_content")))

    parts = []
    if _is_get(method) or (not form_rows and params):
        # GET（或非 GET 但表单为空而 Query 有内容）：4 列，示例为空取 value
        rows = [[p.get("key"),
                 "是" if p.get("required") else "否",
                 p.get("desc") or EMPTY,
                 (str(p.get("example")).strip()
                  if str(p.get("example") or "").strip()
                  else (p.get("value") or EMPTY))]
                for p in params]
        table = _table(["参数", "是否必须", "说明", "示例"], rows)
        parts.append(table or EMPTY)

    if form_rows:
        # 表单：5 列，多一个「类型」
        rows = [[r.get("key"),
                 "是" if r.get("required") else "否",
                 _type_label(r.get("type")),
                 r.get("desc") or EMPTY,
                 r.get("example") or r.get("value") or EMPTY]
                for r in form_rows]
        parts.append(_table(["参数", "是否必须", "类型", "说明", "示例"], rows))

    # JSON 体：格式化后贴代码块，再解析出参数表
    if body_type == "json":
        raw = (fields.get("body_content") or "").strip()
        if raw:
            parts.append("```json\n%s\n```" % _pretty_json(raw))
            table = _json_body_table(raw)
            if table:
                parts.append(table)

    if not parts:
        return EMPTY
    return "\n\n".join(parts)


def _json_body_table(raw):
    """JSON 请求体的参数表，5 列：参数 / 是否必须 / 类型 / 说明 / 示例。

    列和 form-data 表保持一致，填的时候不用换脑子。
    「是否必须」和「说明」两列留空 —— JSON body 里本来就没有这两个信息，
    留白才能让用户在这份文档里自己补上。

    和响应参数表一样走 `_flatten_json` / `_loads_lenient`：解析不了的
    只贴代码块，不出表（免得给出一张错的表）。
    """
    data = _loads_lenient(raw)
    if data is None:
        return ""
    pairs = _flatten_json(data)
    if not pairs:
        return ""
    rows = [[key, "", vtype, "", sample] for key, vtype, sample in pairs]
    return _table(["参数", "是否必须", "类型", "说明", "示例"], rows)


def _load_form_rows(text):
    try:
        rows = json.loads(text or "[]")
    except (ValueError, TypeError):
        return []
    if isinstance(rows, dict):
        rows = rows.get("rows", [])
    return rows if isinstance(rows, list) else []


def _pretty_json(text):
    """能解析就格式化输出，解析不了原样返回（用户可能正在写半截 JSON）。"""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except (ValueError, TypeError):
        return text


# -------------------------------------------------- 第 5 节 响应参数说明

TYPE_NAMES = {
    type(None): "null",
    bool: "boolean",
    int: "number",
    float: "number",
    str: "string",
    list: "array",
    dict: "object",
}


def json_type_name(value):
    """JSON 值的类型名。注意 Python 的 bool 是 int 的子类，必须先判 bool。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _flatten_json(obj, prefix="", out=None, arrays_left=2):
    """把嵌套 JSON 摊平成 (键路径, 类型, 示例) 列表。

    容器（对象/数组）**自己也占一行**，标出它的类型，然后展开子字段：

        | data | array |  |  |
        | data.CMId | number |  | 33 |

    ⚠️ **数组元素不带下标** —— 不写 `data[0]`、`data[1]` 这种行。
    那不是真实参数，用户没法在「定义」列里给它写注释；
    元素里的字段直接挂到数组键下面，用第一个出现的值当示例。

    ⚠️ **array 类型的「示例」列留空**。数组本身不是可以直接照抄的返回值
    （子字段已经单独列成行了），填「N 项」或一坨 JSON 都是废话，
    留空才是给「定义」列留出写注释的地方。

    合并规则：多个元素的同名字段只出一行，示例取**第一个非空**的值
    （`data[0].HandledResult` 是 1 而 `data[1]` 是 null 时，示例给 1，
    因为空值说明不了字段长什么样）。
    """
    if out is None:
        out = []
    if isinstance(obj, list):
        if prefix:
            # array 行：类型标出来，示例留空
            out.append((prefix, "array", ""))
        merged = _merge_list_items(obj)
        if merged is not None:
            # 嵌套数组也要展开（`a`里的元素本身还是数组），
            # 只是靠 arrays_left 限深，再深就只剩类型
            _flatten_json(merged, prefix, out, max(arrays_left - 1, 0))
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = "%s.%s" % (prefix, k) if prefix else str(k)
            if isinstance(v, dict) and v:
                out.append((key, "object", "%d 个字段" % len(v)))
                _flatten_json(v, key, out, arrays_left)
            elif isinstance(v, list):
                # 交给 list 分支统一处理：它会输出 array 那一行并展开
                _flatten_json(v, key, out, arrays_left)
            else:
                out.append((key, json_type_name(v), _sample_text(v)))
    return out


def _merge_list_items(items):
    """把数组里所有元素合并成一份「样本」，用于摊平成参数行。

    - 元素是对象：按字段名合并（同名字段只留一份）
    - 元素本身还是数组（如 `[[{"b":1}]]`）：先把内层数组的元素合并掉
    - 元素是标量：没有字段可展，返回 None

    返回 None 表示没什么可合并的。
    """
    merged = {}
    found_any = False
    for item in items:
        if isinstance(item, list):
            # 数组套数组：把内层也合并掉，否则下面的字段就丢了
            inner = _merge_list_items(item)
            if inner:
                found_any = True
                _merge_into(merged, inner)
            continue
        if not isinstance(item, dict):
            continue
        found_any = True
        _merge_into(merged, item)
    return merged if found_any else None


def _merge_into(target, source):
    """把 source 的字段并进 target，同名时优先保留「有内容」的那个。"""
    for k, v in source.items():
        if k not in target:
            target[k] = v
            continue
        old = target[k]
        # 旧值是 null / 空容器而新值有效 -> 换新的
        if _is_placeholder(old) and not _is_placeholder(v):
            target[k] = v
        # 两边都是数组且内层是对象 -> 继续往下合并，别丢掉深层字段
        elif isinstance(old, list) and isinstance(v, list):
            inner = _merge_list_items(old) or {}
            extra = _merge_list_items(v) or {}
            if extra:
                _merge_into(inner, extra)
                target[k] = [inner]


def _is_placeholder(value):
    """判断这个值算「没有」，用于挑选示例值时跳过它。"""
    if value is None:
        return True
    if isinstance(value, (dict, list)) and not value:
        return True
    return False


def _sample_text(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _loads_lenient(text):
    """尽量把响应示例解析成 JSON，失败再逐级放宽。

    手抄的 JSON 经常只差一两个字符就解析不了（实测最常见的是
    多一个逗号：`"msg": "ok",,`）。这种情况下直接写「无」等于什么
    都没给用户，所以逐级容错修复，尽量把表生成出来。

    依次尝试：原样 -> 去多余逗号 -> 换中文引号 -> 去行注释，
    以及三者的组合。全部失败才返回 None。
    """
    variants = [text]
    comma, quote, comment = _fix_commas(text), _fix_quotes(text), _fix_comments(text)
    for v in (comma, quote, comment):
        if v != text:
            variants.append(v)
    # 组合：注释 + 逗号、引号 + 逗号，两种笔误常一起出现
    for combo in (_fix_commas(quote), _fix_commas(comment)):
        if combo not in variants:
            variants.append(combo)
    for candidate in variants:
        try:
            return json.loads(candidate)
        except (ValueError, TypeError):
            continue
    return None


_RE_COMMAS = None


def _fix_commas(text):
    """去掉多余/悬空的逗号：`{"a":1,,}` -> `{"a":1,}`。

    只在字符串**外面**动手，所以值里本来就有的逗号（`"a,,b"`）不受影响。
    """
    out = []
    in_str = False
    quote = ""
    escaped = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                in_str = False
            i += 1
            continue
        if ch in "\"'":
            in_str = True
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            # 跳过逗号后面所有空白，看下一个非空白字符
            j = i + 1
            while j < n and text[j].isspace():
                j += 1
            nxt = text[j] if j < n else ""
            # `,}` `,]` —— 悬空逗号，删
            # `,,` —— 重复逗号，删掉第一个（后面还有内容时能救回来）
            if nxt in ("", "}", "]", ","):
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _fix_quotes(text):
    """中文引号/全角引号换成标准双引号。"""
    return (text.replace("“", '"').replace("”", '"')
                .replace("‘", '"').replace("’", '"'))


def _fix_comments(text):
    """去掉 `// ...` 行注释。

    只在「不在字符串里、且 `//` 前一个非空白字符不是 `:`」时才算注释 ——
    否则 `"u":"http://x/y"` 里的 `//` 会被误删。
    """
    lines = []
    for line in text.split("\n"):
        cut = None
        in_str = False
        quote = ""
        for i, ch in enumerate(line):
            if in_str:
                if ch == quote:
                    in_str = False
                continue
            if ch in "\"'":
                in_str = True
                quote = ch
                continue
            if ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                # 前一个非空白字符是 `:` 说明是 URL（http://），不当注释
                if not line[:i].rstrip().endswith(":"):
                    cut = i
                    break
        lines.append(line if cut is None else line[:cut])
    return "\n".join(lines)


def _response_params_section(example_text):
    """响应示例是 JSON 就解析出参数表，解析不了或为空就写「无」。"""
    text = (example_text or "").strip()
    if not text:
        return EMPTY
    data = _loads_lenient(text)
    if data is None:
        return EMPTY
    pairs = _flatten_json(data)
    if not pairs:
        return EMPTY
    rows = [[key, vtype, "", sample] for key, vtype, sample in pairs]
    return _table(["参数", "类型", "定义", "示例"], rows)


# ------------------------------------------------------ 单个请求 / 整篇

def render_request(fields, order_no=1):
    """一个请求渲染成一个 Markdown 片段（含 H1）。"""
    name = (fields.get("name") or "").strip() or EMPTY
    func = (fields.get("remark") or "").strip() or name
    method = (fields.get("method") or "GET").strip().upper() or "GET"
    example = (fields.get("response_example") or "").strip()

    # 只有「1. 接口说明」带请求序号，后面四节是固定的 2~5。
    # 这是接口文档的通用写法：一个小节内部的编号不会跟着整篇的序号跑。
    lines = ["# %s" % name, "",
             "## %d. 接口说明" % order_no, "",
             "### %d.1 接口功能" % order_no, "",
             func, "",
             "### %d.2 接口请求地址" % order_no, "",
             (fields.get("url") or "").strip() or EMPTY, "",
             "### %d.3 请求方式: %s" % (order_no, method), "",
             "## 2. 请求示例", "",
             build_request_example(fields), "",
             "## 3. 请求参数说明", "",
             _params_section(fields), "",
             "## 4. 响应示例", "",
             "```json\n%s\n```" % example if example else EMPTY, "",
             "## 5. 响应参数说明", "",
             _response_params_section(example), ""]
    return "\n".join(lines)


def render_document(fields_list):
    """多个请求拼成整篇文档，序号连续。"""
    blocks = [render_request(f, i + 1) for i, f in enumerate(fields_list)]
    return "\n".join(blocks)


# ------------------------------------------------------------ 保存文件

def safe_filename(name, fallback="接口文档"):
    """把请求/目录名转成能安全落盘的文件名。"""
    cleaned = "".join("_" if c in '\\/:*?"<>|\r\n\t' else c
                      for c in (name or "")).strip().strip(".")
    return cleaned or fallback
