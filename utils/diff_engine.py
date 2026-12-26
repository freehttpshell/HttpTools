#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""文件内容行级对比核心。

界面（views/tool_file_compare_window.py）只负责展示，本模块只做纯计算，
可以脱离 Qt 单测。对比口径借鉴 Git / Beyond Compare：

* 以「行」为单位，保留原始文本（含行首行尾空格、空行）；
* SequenceMatcher 给出 equal / replace / delete / insert 区块；
* replace 区块里左右重叠的行标为 ``change``，多出的一侧分别为
  ``delete`` / ``insert``；
* 为了左右并排对齐，较短的一侧补空白占位行（行号为空）；
* 可选忽略空白 / 忽略大小写：只影响判定，显示的一律是原文。
"""
from dataclasses import dataclass, field
from collections import Counter
import codecs
import difflib
import os
import tempfile


# SequenceMatcher 的最坏复杂度接近 O(n²)，必须保护界面，不能无限读。
MAX_FILE_SIZE = 10 * 1024 * 1024      # 10 MiB
MAX_LINES = 50000                     # 5 万行
_BINARY_SAMPLE = 8192


class DiffError(Exception):
    """可向用户直接展示的对比失败原因。"""


@dataclass
class DiffRow:
    """左右对齐后的一行。"""

    left_no: int | None       # 原文件行号，1-based；None = 右侧占位
    right_no: int | None      # 原文件行号，1-based；None = 左侧占位
    left_text: str
    right_text: str
    kind: str                 # equal / delete / insert / change
    block: int = 0            # 所属差异块号；0 = 相同


@dataclass
class DiffBlock:
    """一个连续差异块，用于「上一个 / 下一个差异」导航。"""

    number: int
    start: int                # 对齐后的起始行（0-based，含）
    end: int                  # 对齐后的结束行（0-based，不含）
    left_start: int | None    # 原文件行号（1-based，含）
    left_end: int | None
    right_start: int | None
    right_end: int | None
    left_kind: str = ""       # change / delete / ""
    right_kind: str = ""      # change / insert / ""


@dataclass
class DiffResult:
    left_lines: list[str]
    right_lines: list[str]
    rows: list[DiffRow]
    blocks: list[DiffBlock]
    equal_count: int
    change_count: int
    delete_count: int
    insert_count: int

    @property
    def identical(self):
        return not self.blocks

    @property
    def diff_row_count(self):
        return self.change_count + self.delete_count + self.insert_count


@dataclass
class FileContent:
    path: str
    text: str
    encoding: str
    size: int
    lines: list[str] = field(default_factory=list)


def _normalize(line, ignore_whitespace, ignore_case):
    if ignore_whitespace:
        # 去掉所有空白字符：行首尾、连续空格、Tab、全角空格都忽略。
        line = "".join(line.split())
    if ignore_case:
        line = line.casefold()
    return line


def _emit_opcode(out, tag, i0, i1, j0, j1):
    if i0 == i1 and j0 == j1:
        return
    if (tag == "equal" and out and out[-1][0] == "equal"
            and out[-1][1] == i0 and out[-1][3] == j0):
        out[-1] = ("equal", out[-1][1], i1, out[-1][3], j1)
        return
    out.append((tag, i0, i1, j0, j1))


def _line_similarity(left, right):
    if left == right:
        return 1.0
    if not left or not right:
        return 0.0
    limit = min(len(left), len(right))
    prefix = 0
    while prefix < limit and left[prefix] == right[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < limit - prefix
           and left[len(left) - suffix - 1] == right[len(right) - suffix - 1]):
        suffix += 1
    return (prefix + suffix) / max(len(left), len(right))


def _similarity_opcodes(a, b):
    """小差异块内按行相似度做单调递增匹配，避免空行与注释行错配。"""
    n, m = len(a), len(b)
    gap = -0.8
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    choice = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        score[i][0] = score[i - 1][0] + gap
        choice[i][0] = 1
    for j in range(1, m + 1):
        score[0][j] = score[0][j - 1] + gap
        choice[0][j] = 2

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sim = _line_similarity(a[i - 1], b[j - 1])
            # 低于半数的偶然重合不算“同名行”，避免 old 被错配到 added。
            if sim < 0.55:
                sim = 0.0
            # 即使两行完全不同也优先配对成 change，而不是拆成 delete+insert；
            # 有更相似的行时，DP 自然会选择那条对角线。
            # 完全相同的相似度下，倾向更早的行对，保持旧版“先配对前一行”的直觉。
            diag = (score[i - 1][j - 1] + 2 * sim - 0.5
                    + 1e-6 * (n - i + m - j))
            up = score[i - 1][j] + gap
            left = score[i][j - 1] + gap
            best = diag
            move = 0
            if up > best:
                best, move = up, 1
            if left > best:
                best, move = left, 2
            score[i][j] = best
            choice[i][j] = move

    pairs = []
    i, j = n, m
    while i or j:
        move = choice[i][j]
        if move == 0:
            pairs.append(("pair", i - 1, j - 1))
            i -= 1
            j -= 1
        elif move == 1:
            pairs.append(("delete", i - 1, j))
            i -= 1
        else:
            pairs.append(("insert", i, j - 1))
            j -= 1
    pairs.reverse()

    result = []
    for kind, x, y in pairs:
        if kind == "pair":
            result.append(("equal" if a[x] == b[y] else "replace",
                           x, x + 1, y, y + 1))
        elif kind == "delete":
            result.append(("delete", x, x + 1, y, y))
        else:
            result.append(("insert", x, x, y, y + 1))
    return result


def _fallback_opcodes(a, b, i0, i1, j0, j1, out):
    left_size, right_size = i1 - i0, j1 - j0
    if (left_size <= 200 and right_size <= 200
            and left_size * right_size <= 40000):
        ops = _similarity_opcodes(a[i0:i1], b[j0:j1])
    else:
        matcher = difflib.SequenceMatcher(
            None, a[i0:i1], b[j0:j1], autojunk=False)
        ops = matcher.get_opcodes()
    for tag, x0, x1, y0, y1 in ops:
        _emit_opcode(out, tag, i0 + x0, i0 + x1, j0 + y0, j0 + y1)


def _longest_increasing(pairs):
    """在 (左行号, 右行号) 里求右行号严格递增的最长链。"""
    tails = []
    tails_k = []
    prev = [-1] * len(pairs)
    for k, (_i, j) in enumerate(pairs):
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if tails[mid] < j:
                lo = mid + 1
            else:
                hi = mid
        if lo:
            prev[k] = tails_k[lo - 1]
        if lo == len(tails):
            tails.append(j)
            tails_k.append(k)
        else:
            tails[lo] = j
            tails_k[lo] = k
    result = []
    if tails_k:
        k = tails_k[-1]
        while k != -1:
            result.append(pairs[k])
            k = prev[k]
        result.reverse()
    return result


def opcodes_for_sequences(a, b):
    """Patience 风格的 opcode：先用两侧唯一行做锚点，再递归对齐空隙。

    纯 ``SequenceMatcher`` 在空行、注释行大量重复时，会把空白行和注释行
    错配在一起（Beyond Compare 不会）。Patience 只信任在两侧都恰好出现
    一次的行，用最长递增链把它们固定住，空隙再退化到 SequenceMatcher。
    """
    out = []
    if not a or not b:
        _emit_opcode(out, "delete" if a else "insert",
                     0, len(a), 0, len(b))
        return out

    count_a, count_b = Counter(a), Counter(b)
    pos_b = {}
    for j, line in enumerate(b):
        if count_b[line] == 1:
            pos_b[line] = j
    pairs = [(i, pos_b[line]) for i, line in enumerate(a)
             if count_a[line] == 1 and line in pos_b]

    def diff_range(i0, i1, j0, j1, depth):
        if i0 >= i1 or j0 >= j1:
            if i0 < i1:
                _emit_opcode(out, "delete", i0, i1, j0, j0)
            elif j0 < j1:
                _emit_opcode(out, "insert", i0, i0, j0, j1)
            return

        # 公共后缀留到中段递归完成后再发，保证 opcode 顺序正确。
        tail_i, tail_j = i1, j1
        while i0 < tail_i and j0 < tail_j and a[tail_i - 1] == b[tail_j - 1]:
            tail_i -= 1
            tail_j -= 1
        while i0 < tail_i and j0 < tail_j and a[i0] == b[j0]:
            _emit_opcode(out, "equal", i0, i0 + 1, j0, j0 + 1)
            i0 += 1
            j0 += 1
        if i0 >= tail_i or j0 >= tail_j:
            if i0 < tail_i:
                _emit_opcode(out, "delete", i0, tail_i, j0, tail_j)
            elif j0 < tail_j:
                _emit_opcode(out, "insert", i0, tail_i, j0, tail_j)
            _emit_opcode(out, "equal", tail_i, i1, tail_j, j1)
            return

        anchors = [pair for pair in pairs
                   if i0 <= pair[0] < tail_i and j0 <= pair[1] < tail_j]
        chain = _longest_increasing(anchors) if len(anchors) >= 2 else anchors
        # 深度保护：极端交替内容不至于把递归栈打满。
        if not chain or depth >= 16 or (tail_i - i0) * (tail_j - j0) <= 64:
            _fallback_opcodes(a, b, i0, tail_i, j0, tail_j, out)
            _emit_opcode(out, "equal", tail_i, i1, tail_j, j1)
            return

        left, right = i0, j0
        for a_i, b_j in chain:
            diff_range(left, a_i, right, b_j, depth + 1)
            _emit_opcode(out, "equal", a_i, a_i + 1, b_j, b_j + 1)
            left, right = a_i + 1, b_j + 1
        diff_range(left, tail_i, right, tail_j, depth + 1)
        _emit_opcode(out, "equal", tail_i, i1, tail_j, j1)

    diff_range(0, len(a), 0, len(b), 0)
    return out


def inline_change_ranges(left_text, right_text, side, max_chars=4096):
    """返回一个差异行里真正不同的字符区间，供 Beyond Compare 式行内高亮。"""
    if side not in ("left", "right") or not left_text or not right_text:
        return []
    if len(left_text) > max_chars or len(right_text) > max_chars:
        return []
    a, b = (left_text, right_text) if side == "left" else (right_text, left_text)
    prefix = 0
    limit = min(len(a), len(b))
    while prefix < limit and a[prefix] == b[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < limit - prefix
           and a[len(a) - suffix - 1] == b[len(b) - suffix - 1]):
        suffix += 1
    if prefix == len(a) and prefix == len(b):
        return []
    mid_a = a[prefix:len(a) - suffix if suffix else len(a)]
    mid_b = b[prefix:len(b) - suffix if suffix else len(b)]
    if len(mid_a) * len(mid_b) > 2_000_000:
        return [(prefix, len(a))]
    matcher = difflib.SequenceMatcher(None, mid_a, mid_b, autojunk=False)
    ranges = []
    for tag, i0, i1, j0, j1 in matcher.get_opcodes():
        if tag == "equal":
            continue
        start, end = (i0, i1) if side == "left" else (j0, j1)
        if end > start:
            ranges.append((prefix + start, prefix + end))
    return ranges


def compare_lines(left_lines, right_lines, ignore_whitespace=False,
                  ignore_case=False):
    """返回 :class:`DiffResult`。输入是**不含换行符**的行列表。"""
    a = list(left_lines)
    b = list(right_lines)
    key_a = [_normalize(s, ignore_whitespace, ignore_case) for s in a]
    key_b = [_normalize(s, ignore_whitespace, ignore_case) for s in b]

    rows = []
    blocks = []
    equal_count = change_count = delete_count = insert_count = 0

    # 编辑通常只改动整份文件的一小段。先剥掉完全相同的前后缀，再把中间段
    # 交给 SequenceMatcher：既避免重复行在大文件里触发近 O(n²) 的匹配，也
    # 让“按一下回车”只需计算新增的一行。最终 opcode 的行号仍使用原文件坐标。
    prefix = 0
    limit = min(len(key_a), len(key_b))
    while prefix < limit and key_a[prefix] == key_b[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < limit - prefix
           and key_a[len(key_a) - suffix - 1] == key_b[len(key_b) - suffix - 1]):
        suffix += 1

    middle_a = key_a[prefix:len(key_a) - suffix if suffix else len(key_a)]
    middle_b = key_b[prefix:len(key_b) - suffix if suffix else len(key_b)]
    middle_opcodes = opcodes_for_sequences(middle_a, middle_b)
    if not middle_a and not middle_b:
        opcodes = [("equal", 0, len(key_a), 0, len(key_b))]
    else:
        opcodes = [("equal", 0, prefix, 0, prefix)]
        opcodes.extend(
            (tag, prefix + i0, prefix + i1, prefix + j0, prefix + j1)
            for tag, i0, i1, j0, j1 in middle_opcodes
        )
        if suffix:
            opcodes.append(("equal", len(key_a) - suffix, len(key_a),
                            len(key_b) - suffix, len(key_b)))

    for tag, i0, i1, j0, j1 in opcodes:
        if tag == "equal":
            for off in range(i1 - i0):
                rows.append(DiffRow(i0 + off + 1, j0 + off + 1,
                                    a[i0 + off], b[j0 + off], "equal", 0))
                equal_count += 1
            continue

        block_no = len(blocks) + 1
        n_left = i1 - i0
        n_right = j1 - j0
        paired = min(n_left, n_right) if tag == "replace" else 0
        start = len(rows)

        if tag == "replace":
            left_kind = right_kind = "change"
        elif tag == "delete":
            left_kind, right_kind = "delete", ""
        else:  # insert
            left_kind, right_kind = "", "insert"

        # replace 的重叠部分：左右都标为修改行
        for off in range(paired):
            rows.append(DiffRow(i0 + off + 1, j0 + off + 1,
                                a[i0 + off], b[j0 + off], "change", block_no))
            change_count += 1

        # 左侧多出的行
        for off in range(paired, n_left):
            rows.append(DiffRow(i0 + off + 1, None,
                                a[i0 + off], "", "delete", block_no))
            delete_count += 1

        # 右侧多出的行
        for off in range(paired, n_right):
            rows.append(DiffRow(None, j0 + off + 1,
                                "", b[j0 + off], "insert", block_no))
            insert_count += 1

        blocks.append(DiffBlock(
            number=block_no,
            start=start,
            end=len(rows),
            left_start=i0 + 1 if n_left else None,
            left_end=i1 if n_left else None,
            right_start=j0 + 1 if n_right else None,
            right_end=j1 if n_right else None,
            left_kind=left_kind,
            right_kind=right_kind,
        ))

    # 相邻的不同 opcode（例如 delete + replace）在界面上仍是一块连续差异，
    # 这里合并块并保留每行自己的 kind，避免导航被拆成多块。
    merged = []
    for block in blocks:
        if merged and merged[-1].end == block.start:
            previous = merged[-1]
            previous.end = block.end
            if block.left_end is not None:
                previous.left_end = block.left_end
            if block.right_end is not None:
                previous.right_end = block.right_end
        else:
            merged.append(block)
    for number, block in enumerate(merged, 1):
        block.number = number
        for row in rows[block.start:block.end]:
            row.block = number
    blocks = merged

    return DiffResult(a, b, rows, blocks, equal_count,
                      change_count, delete_count, insert_count)


def compare_text(left_text, right_text, ignore_whitespace=False,
                 ignore_case=False):
    return compare_lines(left_text.splitlines(), right_text.splitlines(),
                         ignore_whitespace, ignore_case)


# ---------------------------------------------------------------- 文件读取

_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le", "UTF-32 LE（带 BOM）"),
    (codecs.BOM_UTF32_BE, "utf-32-be", "UTF-32 BE（带 BOM）"),
    (codecs.BOM_UTF8, "utf-8-sig", "UTF-8（带 BOM）"),
    (codecs.BOM_UTF16_LE, "utf-16-le", "UTF-16 LE（带 BOM）"),
    (codecs.BOM_UTF16_BE, "utf-16-be", "UTF-16 BE（带 BOM）"),
)


def _has_bom(data):
    return any(data.startswith(sig) for sig, _enc, _label in _BOMS)


def _guess_utf16(data):
    """无 BOM 的 UTF-16：看前 512 字节里 0x00 的奇偶分布。"""
    head = data[:512]
    if len(head) < 4:
        return None
    even_zeros = head[0::2].count(0)
    odd_zeros = head[1::2].count(0)
    pairs = len(head) // 2
    # 文本型 UTF-16 通常一侧几乎全是 0，另一侧几乎没有。
    if odd_zeros >= pairs * 0.6 and even_zeros < pairs * 0.1:
        return "utf-16-le"
    if even_zeros >= pairs * 0.6 and odd_zeros < pairs * 0.1:
        return "utf-16-be"
    return None


def decode_text(data):
    """bytes -> (text, encoding_label)。BOM 优先，再 UTF-8 / GB18030。"""
    for sig, enc, label in _BOMS:
        if data.startswith(sig):
            # utf-16-le / utf-32-le 不会自动吃掉 BOM，手动去掉首个字符。
            text = data[len(sig):].decode(enc, errors="replace")
            return text, label

    guessed = _guess_utf16(data)
    if guessed:
        return data.decode(guessed, errors="replace"), guessed[-2:].upper() + "（无 BOM）"

    try:
        return data.decode("utf-8"), "UTF-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("gb18030"), "GB18030/GBK"
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), "UTF-8（含非法字节，已替换）"


def read_text_file(path, max_size=MAX_FILE_SIZE, max_lines=MAX_LINES):
    """读取一个文本文件；二进制 / 超大 / 不存在都抛 :class:`DiffError`。"""
    if not path:
        raise DiffError("请先选择文件")
    if not os.path.isfile(path):
        raise DiffError("文件不存在或不是普通文件：%s" % path)
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise DiffError("无法读取文件信息：%s" % exc) from exc
    if size > max_size:
        raise DiffError("文件超过 %d MiB 上限，暂不支持对比" % (max_size // 1024 // 1024))
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise DiffError("无法读取文件：%s" % exc) from exc

    # 先看 BOM：UTF-16/32 文本本身含大量 0x00，不能当二进制拒掉。
    sample = data[:_BINARY_SAMPLE]
    if b"\x00" in sample and not _has_bom(data):
        guessed = _guess_utf16(sample)
        if not guessed:
            raise DiffError("文件看起来是二进制内容，无法按文本对比")

    text, encoding = decode_text(data)
    lines = text.splitlines()
    if len(lines) > max_lines:
        raise DiffError("文件行数超过 %d 行上限，暂不支持对比" % max_lines)
    return FileContent(path=path, text=text, encoding=encoding,
                       size=size, lines=lines)


def write_text_file(path, text):
    """原子写回文本，保留原文件的 BOM、编码和换行风格。

    编辑器里的换行会被 Qt 统一成 ``\n``，因此写回前按原文件恢复
    CRLF / CR；原来没有末尾换行时也不擅自补上。临时文件与目标放在
    同一目录，``os.replace`` 保证不会因写入中途失败而截断原文件。
    """
    if os.path.isfile(path):
        try:
            with open(path, "rb") as fh:
                original = fh.read(10 * 1024 * 1024 + 1)
        except OSError as exc:
            raise DiffError("无法读取原文件：%s" % exc) from exc
    elif os.path.exists(path):
        raise DiffError("保存目标不是普通文件：%s" % path)
    else:
        # 手动输入内容另存为新文件：默认 UTF-8、不添加 BOM。
        original = b""

    bom = b""
    encoding = "utf-8"
    for sig, enc, _label in _BOMS:
        if original.startswith(sig):
            bom, encoding = sig, enc
            break
    else:
        if _guess_utf16(original):
            encoding = _guess_utf16(original)
        else:
            try:
                original.decode("utf-8")
            except UnicodeDecodeError:
                encoding = "gb18030"

    # UTF-16/32 的换行字节中间有 NUL，必须先解码再判断。
    original_text, _encoding_label = decode_text(original)
    trailing = original_text.endswith(("\n", "\r"))
    if trailing and not text.endswith(("\n", "\r")):
        text += "\n"
    elif original and not trailing:
        text = text.rstrip("\r\n")
    if "\r\n" in original_text:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    elif "\r" in original_text and "\n" not in original_text:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r")

    try:
        data = bom + text.encode(encoding)
    except UnicodeEncodeError as exc:
        raise DiffError("内容无法按原编码 %s 保存：%s" % (encoding, exc)) from exc

    directory = os.path.dirname(os.path.abspath(path))
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="wb", dir=directory, prefix=".httptools-save-",
                delete=False) as fh:
            temp_path = fh.name
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, path)
    except OSError as exc:
        raise DiffError("无法保存文件：%s" % exc) from exc
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def format_size(size):
    if size < 1024:
        return "%d B" % size
    if size < 1024 * 1024:
        return "%.1f KB" % (size / 1024)
    return "%.1f MB" % (size / 1024 / 1024)
