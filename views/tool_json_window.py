# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""JSON 格式化工具窗口。

四件事：JSON 格式化 / 压缩 / 校验（出错给出行列位置），输出带语法高亮；
外加「Python格式转JSON」——把 Python 打印出来的字面量转成合法 JSON；
外加「JSON转JavaBean」——按 JSON 结构生成 JavaBean 类（含嵌套类）。

为什么要有 Python 转换：Python 的 repr 和 JSON 有四类肉眼可见的差异 ——
    1. 字符串用单引号（JSON 必须是双引号）；
    2. 常量写作 None / True / False（JSON 是 null / true / false）；
    3. 最后一个元素后面允许留逗号（JSON 不允许）；
    4. 还会有 JSON 里根本没有的东西：(元组)、{集合}、datetime(...)、Decimal('1.2')。
直接从控制台/调试器复制一段 Python 输出，是粘不进 JSON 解析器的；这个按钮负责抹平。
"""
import ast
import datetime
import decimal
import json
import math
import re

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import (
    QIcon, QFontDatabase, QSyntaxHighlighter, QTextCharFormat, QColor, QGuiApplication
)
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QGridLayout, QHBoxLayout,
    QPlainTextEdit, QPushButton, QGroupBox
)

# ===================== 可自行修改的配置 =====================

# 格式化后的缩进空格数
INDENT = 4

# ============================================================

# 高亮规则：按顺序应用，靠后的规则可覆盖前面的（数字/字面量先于字符串，
# 避免字符串内部的数字被误染色；键名规则最后应用，覆盖普通字符串色）
_RULES = [
    (r"-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b", "#164BC7"),          # 数字
    (r"\b(?:true|false|null)\b", "#AA22FF"),                        # 字面量
    (r'"(?:[^"\\]|\\.)*"', "#1C7E33"),                              # 字符串
    (r'"(?:[^"\\]|\\.)*"(?=\s*:)', "#C41A16"),                      # 键名（冒号前）
    (r"[{}\[\]]", "#7F5A1E"),                                       # 括号
]


class JsonHighlighter(QSyntaxHighlighter):
    """JSON 语法高亮（按行应用；JSON 的字符串不会跨行，逐行规则足够）。"""

    def __init__(self, doc):
        super().__init__(doc)
        self._formats = []
        for pattern, color in _RULES:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            self._formats.append((QRegularExpression(pattern), fmt))

    def highlightBlock(self, text):
        for rx, fmt in self._formats:
            it = rx.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)


# ===================== Python 字面量 -> JSON =====================

# 「没解析出结果」的哨兵：和合法的 JSON null（Python None）区分开
_MISSING = object()

# 输入可能是 `data = {...}`（从代码里直接复制过来的），把左边的赋值前缀摘掉
_RE_ASSIGN_PREFIX = re.compile(r"^\s*[A-Za-z_]\w*\s*(?::\s*[^=\n]+)?\s*=(?!=)")

# 允许出现在 Python repr 里的构造调用。字典序的名字 -> 真正的构造函数。
# 白名单之外的一律拒绝（输入里写 __import__("os").system(...) 只会报"不支持"）。
_ALLOWED_CALLS = {
    "datetime.datetime": datetime.datetime,
    "datetime.date": datetime.date,
    "datetime.time": datetime.time,
    "datetime.timedelta": datetime.timedelta,
    "Decimal": decimal.Decimal,
    "decimal.Decimal": decimal.Decimal,
    "bytes": bytes,
    "bytearray": bytearray,
    "set": set,
    "frozenset": frozenset,
}

# JSON / JS 风格的裸名字（Python 里它们是 Name 节点，不是字面量）。
# nan / inf 也在这里：Python 打印出来就是裸的 `nan`、`inf`（repr(float('nan'))）。
_JSON_STYLE_NAMES = {
    "true": True, "false": False, "null": None,
    "NaN": float("nan"), "Infinity": float("inf"),
    "nan": float("nan"), "inf": float("inf"),
}


def _sorted_or_as_is(items):
    """集合转数组：能排序就排序（结果稳定可复现），类型混着排不了就保持原顺序。"""
    try:
        return sorted(items)
    except TypeError:
        return list(items)


def _json_default(obj):
    """json.dumps 的兜底：正常路径用不到（转换器已经处理干净了），防漏网。"""
    if isinstance(obj, (set, frozenset)):
        return _sorted_or_as_is(obj)
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj).decode("utf-8", "replace")
    if isinstance(obj, (datetime.datetime, datetime.date, datetime.time)):
        return str(obj)
    if isinstance(obj, datetime.timedelta):
        return obj.total_seconds()
    if isinstance(obj, decimal.Decimal):
        return float(obj) if obj.is_finite() else str(obj)
    return str(obj)


def _position_note(node):
    """ast 节点的行列（列 0 基 -> 1 基，和编辑器里的说法一致）。"""
    return "第 %d 行 第 %d 列" % (getattr(node, "lineno", 1),
                                  getattr(node, "col_offset", 0) + 1)


class _PythonLiteralConverter:
    """把 ast 表达式树转成能 json.dumps 的 Python 对象。

    只认白名单节点，**不做任何求值** —— 输入里写 `__import__("os").system(...)`
    只会得到一句"不支持这种写法"，绝不会被执行。
    """

    def __init__(self):
        self.used_calls = False        # 用过 datetime / Decimal 之类调用
        self.json_style_names = False  # 出现过 true / false / null
        self.saw_nonfinite = False     # 出现过 NaN / Infinity

    # ---- 各类节点 ----

    def convert(self, node):
        if isinstance(node, ast.Constant):
            return self._constant(node)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return self._unary(node)
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self.convert(x) for x in node.elts]
        if isinstance(node, ast.Set):
            # 集合语义上无序，这里排一下序让同样的输入得到同样的输出
            return _sorted_or_as_is([self.convert(x) for x in node.elts])
        if isinstance(node, ast.Dict):
            return self._dict(node)
        if isinstance(node, ast.Name):
            return self._name(node)
        if isinstance(node, ast.Call):
            return self._call(node)
        raise self._fail(node, "不支持的写法（%s）" % type(node).__name__)

    def _constant(self, node):
        value = node.value
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        if isinstance(value, complex):
            return str(value)
        if isinstance(value, float) and not math.isfinite(value):
            self.saw_nonfinite = True
        if value is Ellipsis:
            return None
        return value

    def _unary(self, node):
        number = self.convert(node.operand)
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise self._fail(node, "正负号只能用在数字前面")
        return -number if isinstance(node.op, ast.USub) else number

    def _dict(self, node):
        out = {}
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:                      # {**other} 这种展开
                raise self._fail(node, "不支持字典展开（**xxx）")
            key = self.convert(key_node)
            # JSON 的键只能是字符串；str/int/float/bool/None 交给 json.dumps 自己转
            if not (isinstance(key, (str, int, float)) or key is None):
                key = str(key)
            out[key] = self.convert(value_node)
        return out

    def _name(self, node):
        if node.id in _JSON_STYLE_NAMES:
            value = _JSON_STYLE_NAMES[node.id]
            if isinstance(value, float) and not math.isfinite(value):
                self.saw_nonfinite = True
            if node.id in ("true", "false", "null"):
                self.json_style_names = True
            return value
        raise self._fail(
            node, "认不出的名字 %r（只处理字面量，变量 / 函数名不会被求值；"
                  "字符串请加引号）" % node.id)

    def _call(self, node):
        name = self._callable_name(node.func)
        func = _ALLOWED_CALLS.get(name or "")
        if func is None:
            raise self._fail(node, "不支持的调用 %s()（只认 datetime / Decimal 这几个）"
                             % (name or "该表达式"))
        if any(kw.arg is None for kw in node.keywords):
            raise self._fail(node, "不支持参数展开（**xxx）")
        args = [self.convert(a) for a in node.args]
        kwargs = {kw.arg: self.convert(kw.value) for kw in node.keywords}
        try:
            value = func(*args, **kwargs)
        except Exception as exc:
            raise self._fail(node, "%s() 的参数不对：%s" % (name, exc))
        self.used_calls = True
        return self._to_json_value(value)

    # ---- 小工具 ----

    @staticmethod
    def _callable_name(node):
        """把 `datetime.datetime` 这种属性链还原成字符串；不是名字就返回 None。"""
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if not isinstance(node, ast.Name):
            return None
        parts.append(node.id)
        return ".".join(reversed(parts))

    @classmethod
    def _to_json_value(cls, value):
        """把白名单调用得到的对象变成 JSON 认识的类型。"""
        if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
            return str(value)                 # 与 Python 打印出来的样子一致
        if isinstance(value, datetime.timedelta):
            return value.total_seconds()
        if isinstance(value, decimal.Decimal):
            return float(value) if value.is_finite() else str(value)
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("utf-8", "replace")
        if isinstance(value, (set, frozenset)):
            return _sorted_or_as_is([cls._to_json_value(x) for x in value])
        if isinstance(value, list):
            return [cls._to_json_value(x) for x in value]
        return value

    @staticmethod
    def _fail(node, message):
        return ValueError("%s %s" % (_position_note(node), message))


def _syntax_message(exc, src):
    """把 SyntaxError 说成人话（带行列 + 出错行原文）。"""
    line = exc.lineno or 1
    col = exc.offset or 1
    msg = "第 %d 行 第 %d 列 语法错误：%s" % (line, col, exc.msg)
    lines = src.splitlines()
    if 1 <= line <= len(lines):
        bad = lines[line - 1]
        show = bad[:80] + ("..." if len(bad) > 80 else "")
        msg += " ｜ 出错行：%s" % show
    return msg


def _parse_expression(src):
    """解析成一个表达式节点，返回 (node, 被摘掉的赋值前缀或 None)。"""
    try:
        return ast.parse(src, mode="eval").body, None
    except SyntaxError as first:
        match = _RE_ASSIGN_PREFIX.match(src)
        if match:
            rest = src[match.end():].lstrip()      # 左边可能有空格，去掉再试
            try:
                node = ast.parse(rest, mode="eval").body
                return node, src[:match.end()].strip()
            except SyntaxError:
                pass
        raise ValueError(_syntax_message(first, src))


def convert_python_to_json(text, indent=INDENT):
    """把 Python 字面量（也接受合法 JSON）转成格式化好的 JSON 文本。

    返回 (json 文本, 说明列表)；解析不了时抛 ValueError，消息里带出错位置。
    说明列表第一条是"识别成了什么"，后面是处理细节，直接拼给用户看。
    """
    src = text.strip()
    if not src:
        raise ValueError("输入是空的，请先粘贴 Python 字面量或 JSON")

    notes = []
    try:
        obj = json.loads(src)
    except ValueError:
        obj = _MISSING

    if obj is not _MISSING:
        notes.append("输入本身就是合法 JSON，按 JSON 处理")
    else:
        converter = _PythonLiteralConverter()
        node, dropped = _parse_expression(src)
        obj = converter.convert(node)
        notes.append("按 Python 字面量解析"
                     + ("（已忽略左边的 %s）" % dropped if dropped else ""))
        if converter.json_style_names:
            notes.append("true / false / null 这类 JSON 写法已按字面值处理")
        if converter.used_calls:
            notes.append("datetime / Decimal 之类的调用已转成字符串或数字")
        if converter.saw_nonfinite:
            notes.append("输出含 NaN / Infinity，严格 JSON 不允许（按需手改）")

    return json.dumps(obj, ensure_ascii=False, indent=indent,
                      default=_json_default), notes


# ===================== JSON -> JavaBean =====================

# Java 保留字 / 关键字（含 var、record、yield 这些新关键字和 true/false/null）
_JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch",
    "char", "class", "const", "continue", "default", "do", "double",
    "else", "enum", "extends", "final", "finally", "float", "for",
    "goto", "if", "implements", "import", "instanceof", "int",
    "interface", "long", "native", "new", "package", "private",
    "protected", "public", "return", "short", "static", "strictfp",
    "super", "switch", "synchronized", "this", "throw", "throws",
    "transient", "try", "void", "volatile", "while", "var", "record",
    "yield", "true", "false", "null",
}

# 嵌套类撞上这些 JDK 常用名会遮蔽同名类型（类叫 List 的话，
# 字段里的 java.util.List 就用不了了），统一追加 Bean 后缀
_JDK_NAME_CLASH = {
    "List", "Map", "Set", "String", "Object", "Integer", "Long",
    "Double", "Boolean", "Float", "Byte", "Short", "Character",
    "Number", "Date", "Class", "System", "Thread", "Exception",
    "Record", "Optional", "Scanner", "Runtime", "Math", "BigDecimal",
}

_INT_MIN, _INT_MAX = -(2 ** 31), 2 ** 31 - 1
_LONG_MIN, _LONG_MAX = -(2 ** 63), 2 ** 63 - 1

# 字典合并时的类型冲突哨兵（None 是合法的合并结果，不能拿来当哨兵）
_CONFLICT = object()


def _scalar_type(value):
    """JSON 标量 -> Java 包装类型。

    null / 认不出类型的都按 String 处理（用户要求：不要在 Bean 里出现
    Object 字段，用的时候还得强转）。
    """
    if value is None:
        return "String"
    if isinstance(value, bool):                    # ⚠️ bool 是 int 子类，先判
        return "Boolean"
    if isinstance(value, int):
        if _INT_MIN <= value <= _INT_MAX:
            return "Integer"
        if _LONG_MIN <= value <= _LONG_MAX:
            return "Long"
        return "BigInteger"                        # 超出 long 范围不能硬塞
    if isinstance(value, float):
        return "BigDecimal"                        # 小数统一 BigDecimal，避免精度丢
    return "String"


def _widen(types):
    """数组元素类型归并：统一返回一种，统一不了按 String（不用 Object）。"""
    uniq = set(types)
    if len(uniq) == 1:
        return uniq.pop()
    numeric = {"Integer", "Long", "BigDecimal"}
    if uniq <= {"Integer", "Long"}:
        return "Long"
    if uniq <= numeric:                            # 有小数就升到 BigDecimal
        return "BigDecimal"
    return "String"


def _java_safe_name(key):
    """JSON 键 -> 合法 Java 标识符（尽量保留原文，方便和序列化框架对上）。"""
    name = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_]", "_", str(key))
    if not name:
        name = "field"
    if not re.match(r"^[A-Za-z_\u4e00-\u9fff]", name):
        name = "_" + name
    if name in _JAVA_KEYWORDS:
        name += "_"
    return name


def _pascal(name):
    """user_name / userName -> UserName（类名 / getter 名用）。"""
    parts = [p for p in re.split(r"[_\-\s]+", str(name).strip()) if p]
    out = "".join(p[:1].upper() + p[1:] for p in parts)
    if not out:
        return "Field"
    if not re.match(r"^[A-Za-z\u4e00-\u9fff]", out):     # 类名不能以数字开头
        out = "Bean" + out
    return out


class _JavaBeanGenerator:
    """把一个 JSON 值转成 JavaBean 类源码。

    * 嵌套对象各生成一个类，根对象叫 RootBean，嵌套类名取字段名的
      PascalCase（撞 JDK 常用名或同类名重复时自动改）；
    * 数组元素类型靠「合并样本」推断：全是对象就合并所有对象的键生成
      一个类，全是同一种标量就用它，混着放按 String（不用 Object）；
    * 小数一律 BigDecimal，null / 类型不确定的字段一律 String；
    * 输出按「根类 public、其余类包级私有」渲染——整段贴进一个
      .java 文件就能编译；要拆成多文件时给其余类补上 public 即可。
    """

    def __init__(self):
        self._pending = []           # [(类名, [(字段名, 类型, 原始键)])]
        self._taken = set()

    # ---- 类名 / 字段名 ----

    def _new_class_name(self, base):
        name = _pascal(base or "NestedBean")
        if name in _JDK_NAME_CLASH:
            name += "Bean"
        candidate, i = name, 2
        while candidate in self._taken:
            candidate = "%s%d" % (name, i)
            i += 1
        self._taken.add(candidate)
        return candidate

    # ---- 类型推断 ----

    def _type_for(self, value, base):
        """值的 Java 类型；dict 会顺手注册一个类，返回类名。"""
        if isinstance(value, dict):
            if not value:
                return "Map<String, String>"      # 空对象生成空类没意义
            return self._register(value, self._new_class_name(base))
        if isinstance(value, list):
            return self._list_type(value, base)
        return _scalar_type(value)

    def _list_type(self, items, base):
        if not items:
            return "List<String>"                 # 空数组没法推断，按 String
        dicts = [x for x in items if isinstance(x, dict)]
        if dicts and len(dicts) == len(items):
            merged = self._merge_dicts(dicts)
            if merged is not None:
                return "List<%s>" % self._type_for(merged, base)
            return "List<String>"                 # 对象结构冲突，没法合
        if all(isinstance(x, list) for x in items):
            # 嵌套数组：元素类型一致才能合成 List<List<T>>
            inner = self._list_type(sum(items, []), base) \
                if sum(len(x) for x in items) else "String"
            return "List<%s>" % inner         # inner 已带 List<...>，只包一层
        scalar = [None if isinstance(x, (dict, list)) else _scalar_type(x)
                  for x in items]
        if all(t is not None for t in scalar):
            return "List<%s>" % _widen(scalar)
        return "List<String>"                     # 对象/数组混着放，按 String

    def _merge_dicts(self, dicts):
        """数组合并成一类：取所有键的并集；类型冲突返回 None。"""
        out = {}
        for d in dicts:
            for k, v in d.items():
                if k not in out:
                    out[k] = v
                    continue
                merged = self._merge_value(out[k], v)
                if merged is _CONFLICT:
                    return None
                out[k] = merged
        return out

    def _merge_value(self, a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            return self._merge_dicts([a, b])
        if isinstance(a, list) and isinstance(b, list):
            return a + b                          # 合并两个样本继续推断
        if a is None:
            return b
        if b is None:
            return a
        if isinstance(a, bool) or isinstance(b, bool):
            return a if type(a) is type(b) else _CONFLICT
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return (a if isinstance(b, int) else b)   # 有小数就用小数
        if type(a) is type(b):
            return a
        return _CONFLICT

    # ---- 注册 / 渲染 ----

    def _register(self, obj, class_name):
        self._taken.add(class_name)
        # 先占位：字段扫描会递归注册嵌套类，父类要排在它们前面
        idx = len(self._pending)
        self._pending.append((class_name, None))
        fields, used = [], set()
        for key, value in obj.items():
            fname = _java_safe_name(key)
            base, i = fname, 2
            while fname in used:                  # 两个键洗成同一个名字
                fname = "%s%d" % (base, i)
                i += 1
            used.add(fname)
            ftype = self._type_for(value, _pascal(key))
            fields.append((fname, ftype, str(key)))
        self._pending[idx] = (class_name, fields)
        return class_name

    def _render(self, class_name, fields, public=True):
        lines = ["%sclass %s {" % ("public " if public else "", class_name)]
        for fname, ftype, orig in fields:
            if fname != orig:
                # 原样写进行注释会让含换行/引号的 JSON key 变成可执行代码
                safe = (orig.replace("\\", "\\\\").replace('"', '\\"')
                        .replace("\r", " ").replace("\n", " ")
                        .replace("\u2028", " ").replace("\u2029", " "))
                lines.append('    // JSON 字段名: "%s"' % safe)
            lines.append("    private %s %s;" % (ftype, fname))
        lines.append("")
        for i, (fname, ftype, _orig) in enumerate(fields):
            if i:
                lines.append("")
            getter = _pascal(fname)
            if getter == "Class":     # getClass() 是 Object 的方法，不能覆盖
                getter += "_"
            lines.append("    public %s get%s() {" % (ftype, getter))
            lines.append("        return %s;" % fname)
            lines.append("    }")
            lines.append("")
            lines.append("    public void set%s(%s %s) {" % (getter, ftype, fname))
            lines.append("        this.%s = %s;" % (fname, fname))
            lines.append("    }")
        lines.append("}")
        return "\n".join(lines)

    @staticmethod
    def _add_imports(out):
        """按实际用到的类型补 import —— 否则生成的代码贴进 .java 编译不过。"""
        imports = []
        if "BigDecimal" in out:
            imports.append("import java.math.BigDecimal;")
        if "BigInteger" in out:
            imports.append("import java.math.BigInteger;")
        if "List<" in out:
            imports.append("import java.util.List;")
        if "Map<" in out:
            imports.append("import java.util.Map;")
        if not imports:
            return out
        return "\n".join(imports) + "\n\n" + out

    def generate(self, obj):
        """入口：返回 JavaBean 源码文本。"""
        if isinstance(obj, list):
            elem = self._list_type(obj, "ItemBean")
            out = "// 根节点是 JSON 数组，对应的 Java 类型：\n%s" % elem
            blocks = [self._render(n, f, public=(i == 0))
                      for i, (n, f) in enumerate(self._pending)]
            if blocks:
                out += "\n\n" + "\n\n".join(blocks)
            return self._add_imports(out)

        if not isinstance(obj, dict):
            obj = {"value": obj}                  # 根是标量：包一个字段
        root_name = self._new_class_name("RootBean")
        self._register(obj, root_name)
        blocks = [self._render(n, f, public=(i == 0))
                  for i, (n, f) in enumerate(self._pending)]
        out = "\n\n".join(blocks)
        if len(self._pending) > 1:
            out += ("\n\n// 注：嵌套类也可以拆成单独的 .java 文件，"
                    "拆开时把对应类加上 public 即可")
        return self._add_imports(out)


class ToolJsonWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("JSON 格式化工具")
        self.setGeometry(200, 100, 860, 700)
        self._init_ui()
        self._center_on_screen()

    def _center_on_screen(self):
        """打开时居中显示到主屏幕可用区域。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)
    # ===================== 界面 =====================

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setSpacing(10)
        main.setContentsMargins(16, 16, 16, 16)

        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        mono.setPointSize(10)

        # ---- 上：输入区 + 五个按钮 ----
        input_group = QGroupBox("JSON 输入（也支持 Python 字面量）")
        input_grid = QGridLayout(input_group)
        input_grid.setHorizontalSpacing(10)
        input_grid.setVerticalSpacing(8)

        self.src_edit = QPlainTextEdit()
        self.src_edit.setPlaceholderText(
            "在此粘贴 JSON，或 Python 打印出来的字面量"
            "（如 {'a': 1, 'b': None, 'c': True}）...")
        self.src_edit.setFont(mono)
        self.src_edit.setMinimumHeight(180)

        self.fmt_btn = QPushButton("JSON格式化")
        self.fmt_btn.setFixedWidth(120)
        self.fmt_btn.setMinimumHeight(36)
        self.fmt_btn.clicked.connect(self._do_format)

        self.compress_btn = QPushButton("压缩JSON")
        self.compress_btn.setFixedWidth(120)
        self.compress_btn.setMinimumHeight(36)
        self.compress_btn.clicked.connect(self._do_compress)

        self.validate_btn = QPushButton("验证JSON格式")
        self.validate_btn.setFixedWidth(130)
        self.validate_btn.setMinimumHeight(36)
        self.validate_btn.clicked.connect(self._do_validate)

        # Python 字面量 -> JSON。中文标签比其它按钮长，按字体实际宽度定宽，
        # 免得被省略号截断（不同机器字体不一样，写死宽度不保险）。
        py2json_text = "Python格式转JSON"
        self.py2json_btn = QPushButton(py2json_text)
        self.py2json_btn.setFixedWidth(
            max(160, self.py2json_btn.fontMetrics().horizontalAdvance(py2json_text) + 28))
        self.py2json_btn.setMinimumHeight(36)
        self.py2json_btn.setToolTip(
            "把 Python 打印出来的字面量转成 JSON：\n"
            "单引号 → 双引号，None/True/False → null/true/false，\n"
            "去掉结尾多余的逗号，元组/集合转数组，datetime(...) 转字符串")
        self.py2json_btn.clicked.connect(self._do_python_to_json)

        # JSON -> JavaBean。宽度和 py2json 一样按字体实际宽度定。
        jb_text = "JSON转JavaBean"
        self.javabean_btn = QPushButton(jb_text)
        self.javabean_btn.setFixedWidth(
            max(160, self.javabean_btn.fontMetrics().horizontalAdvance(jb_text) + 28))
        self.javabean_btn.setMinimumHeight(36)
        self.javabean_btn.setToolTip(
            "把输入框里的 JSON 生成 JavaBean 类（含 getter/setter）：\n"
            "嵌套对象各生成一个类（RootBean / 字段名 PascalCase），\n"
            "数组元素类型自动推断，多个类都输出在下方结果框里；\n"
            "小数用 BigDecimal，null 或类型不确定的字段用 String")
        self.javabean_btn.clicked.connect(self._do_json_to_javabean)

        self.clear_btn = QPushButton("清理")
        self.clear_btn.setFixedWidth(110)
        self.clear_btn.setMinimumHeight(36)
        self.clear_btn.clicked.connect(self._do_clear)

        # 复制结果：把输出框内容整段复制到剪贴板（放「清理」后面）
        self.copy_btn = QPushButton("复制结果")
        self.copy_btn.setFixedWidth(110)
        self.copy_btn.setMinimumHeight(36)
        self.copy_btn.clicked.connect(self._do_copy_result)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addWidget(self.fmt_btn)
        btn_row.addWidget(self.compress_btn)
        btn_row.addWidget(self.validate_btn)
        btn_row.addWidget(self.py2json_btn)
        btn_row.addWidget(self.javabean_btn)
        btn_row.addWidget(self.clear_btn)
        btn_row.addWidget(self.copy_btn)
        btn_row.addStretch()

        input_grid.addWidget(self.src_edit, 0, 0)
        input_grid.addLayout(btn_row, 1, 0)
        self.input_group = input_group
        main.addWidget(input_group)

        # ---- 下：输出区（带 JSON 高亮） ----
        out_group = QGroupBox("格式化结果（语法高亮）")
        out_layout = QVBoxLayout(out_group)

        self.out_edit = QPlainTextEdit()
        self.out_edit.setReadOnly(True)
        self.out_edit.setFont(mono)
        self.out_edit.setMinimumHeight(320)
        self.out_edit.setPlaceholderText("点击上方按钮后，结果显示在这里...")
        out_layout.addWidget(self.out_edit)

        self._highlighter = JsonHighlighter(self.out_edit.document())
        self.out_group = out_group
        # ⚠️ stretch 因子给输出区：窗口拉大 / 最大化时它吃满剩余高度。
        # 之前底部还有个 main.addStretch()，最大化时空白全被它吃走，
        # 结果区下方一大段白。这里删掉 addStretch，输入区保持自然高度。
        main.addWidget(out_group, 1)

    # ===================== 功能逻辑 =====================

    def _parse_checked(self):
        """解析输入框内容。成功返回对象，失败在状态栏提示出错位置并返回 None。"""
        text = self.src_edit.toPlainText()
        if not text.strip():
            self.statusBar().showMessage("请先在上面的文本框输入 JSON 内容", 3000)
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            msg = "JSON 格式错误：第 %d 行 第 %d 列  %s" % (exc.lineno, exc.colno, exc.msg)
            # 附上出错行的原文，方便定位
            lines = text.splitlines()
            if 1 <= exc.lineno <= len(lines):
                bad_line = lines[exc.lineno - 1]
                show = bad_line[:80] + ("..." if len(bad_line) > 80 else "")
                msg += " ｜ 出错行：%s" % show
            self.statusBar().showMessage(msg, 8000)
            return None
        except RecursionError:
            # json.loads 对几千层以上的深嵌套抛的是 RecursionError，
            # 不是 JSONDecodeError，不接住会一路漏到 Qt 槽外
            self.statusBar().showMessage(
                "JSON 嵌套层级过深，无法解析", 8000)
            return None

    def _do_format(self):
        obj = self._parse_checked()
        if obj is None:
            return
        self.out_edit.setPlainText(json.dumps(obj, ensure_ascii=False, indent=INDENT))
        self.statusBar().showMessage("格式化完成（缩进 %d 空格）" % INDENT, 3000)

    def _do_compress(self):
        obj = self._parse_checked()
        if obj is None:
            return
        self.out_edit.setPlainText(json.dumps(obj, ensure_ascii=False,
                                              separators=(",", ":")))
        self.statusBar().showMessage("压缩完成", 3000)

    def _do_validate(self):
        obj = self._parse_checked()
        if obj is not None:
            self.statusBar().showMessage("JSON 格式正确 ✓", 5000)

    def _do_python_to_json(self):
        """把输入框里的 Python 字面量转成 JSON，结果显示在下方输出区。"""
        text = self.src_edit.toPlainText()
        if not text.strip():
            self.statusBar().showMessage(
                "请先在文本框粘贴 Python 字面量，例如 {'a': 1, 'b': None}", 4000)
            return
        try:
            out, notes = convert_python_to_json(text)
        except ValueError as exc:
            self.statusBar().showMessage("Python 转 JSON 失败：%s" % exc, 8000)
            return
        except RecursionError:
            self.statusBar().showMessage(
                "Python 转 JSON 失败：嵌套层级过深", 8000)
            return
        self.out_edit.setPlainText(out)
        self.statusBar().showMessage(
            "Python 格式已转为 JSON（%s）" % "；".join(notes), 6000)

    def _do_json_to_javabean(self):
        """把输入框里的 JSON 生成 JavaBean 类，结果显示在下方输出区。"""
        obj = self._parse_checked()
        if obj is None:
            return
        try:
            gen = _JavaBeanGenerator()
            code = gen.generate(obj)
        except RecursionError:
            self.statusBar().showMessage(
                "JSON 嵌套层级过深，无法生成 JavaBean", 8000)
            return
        self.out_edit.setPlainText(code)
        n = len(gen._pending)
        self.statusBar().showMessage(
            "已生成 %d 个 JavaBean 类" % n if n > 1 else "已生成 JavaBean 类",
            4000)

    def _do_copy_result(self):
        """把「格式化结果」整段复制到剪贴板；空结果只提示、不覆盖剪贴板。"""
        text = self.out_edit.toPlainText()
        if not text.strip():
            self.statusBar().showMessage("结果区是空的，先点上方按钮生成内容", 4000)
            return
        QGuiApplication.clipboard().setText(text)
        lines = text.count("\n") + 1
        self.statusBar().showMessage("已复制结果（%d 行）" % lines, 3000)

    def _do_clear(self):
        self.src_edit.clear()
        self.out_edit.clear()
        self.statusBar().showMessage("已清理输入和结果", 3000)
