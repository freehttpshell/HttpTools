#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""纯正 Patience diff 算法（Bram Cohen 版）。

算法思路来自 Bram Cohen 的 bzrlib.patiencediff（GPL），这里按同样的
Patience Sorting 原理用纯 Python 重新实现，去掉 bzrlib 等外部依赖：
先在两侧找「各自唯一出现」的行作为锚点，用最长递增子序列串起来，
再在锚点之间的区间递归，直到没有锚点，退化为首尾相等行匹配。

与 ``utils.diff_engine`` 里那套「前后缀 + 相似度」的 LineSequenceMatcher
不同，这里就是教科书式的 Patience，供 CodeReview 风格对比窗口使用，
方便和现有文件对比效果做直观对比。

公开接口：
    matching_blocks(a, b) -> [(i, j, n), ...]   # 末尾带 (len(a), len(b), 0)
    opcodes(a, b)         -> [(tag, i0, i1, j0, j1), ...]
"""
from bisect import bisect_left

__all__ = ["unique_lcs", "matching_blocks", "opcodes"]


def unique_lcs(a, b):
    """两侧都唯一出现的行里，求最长递增子序列作为锚点。

    返回 ``[(a_pos, b_pos), ...]``，按 a、b 位置都递增排序。
    """
    # 只在 a 中恰好出现一次的行才建索引，重复行一律视为 None。
    index = {}
    for i, line in enumerate(a):
        if line in index:
            index[line] = None
        else:
            index[line] = i

    # btoa[pos] = a 中对应位置，行在任一侧不唯一则为 None。
    btoa = [None] * len(b)
    seen = {}
    for pos, line in enumerate(b):
        apos = index.get(line)
        if apos is not None:
            if line in seen:
                btoa[seen[line]] = None
                del index[line]
            else:
                seen[line] = pos
                btoa[pos] = apos

    # Patience sorting：把 apos 序列拆成若干递增堆，backpointers 回溯出 LIS。
    backpointers = [None] * len(b)
    stacks = []
    lasts = []
    for bpos, apos in enumerate(btoa):
        if apos is None:
            continue
        if stacks and stacks[-1] < apos:
            k = len(stacks)
        elif stacks and stacks[k] < apos and (
                k == len(stacks) - 1 or stacks[k + 1] > apos):
            k += 1
        else:
            k = bisect_left(stacks, apos)
        if k > 0:
            backpointers[bpos] = lasts[k - 1]
        if k < len(stacks):
            stacks[k] = apos
            lasts[k] = bpos
        else:
            stacks.append(apos)
            lasts.append(bpos)

    if not lasts:
        return []

    result = []
    k = lasts[-1]
    while k is not None:
        result.append((btoa[k], k))
        k = backpointers[k]
    result.reverse()
    return result


def _recurse(a, b, alo, blo, ahi, bhi, answer, depth):
    """在 [alo,ahi) × [blo,bhi) 区间内递归找所有匹配行对。"""
    if depth < 0 or alo >= ahi or blo >= bhi:
        return

    anchors = unique_lcs(a[alo:ahi], b[blo:bhi])
    if anchors:
        last_a = alo - 1
        last_b = blo - 1
        for rel_a, rel_b in anchors:
            apos = alo + rel_a
            bpos = blo + rel_b
            if last_a + 1 != apos or last_b + 1 != bpos:
                _recurse(a, b, last_a + 1, last_b + 1,
                         apos, bpos, answer, depth - 1)
            answer.append((apos, bpos))
            last_a, last_b = apos, bpos
        _recurse(a, b, last_a + 1, last_b + 1,
                 ahi, bhi, answer, depth - 1)
    elif a[alo] == b[blo]:
        while alo < ahi and blo < bhi and a[alo] == b[blo]:
            answer.append((alo, blo))
            alo += 1
            blo += 1
        _recurse(a, b, alo, blo, ahi, bhi, answer, depth - 1)
    elif a[ahi - 1] == b[bhi - 1]:
        nahi, nbhi = ahi - 1, bhi - 1
        while nahi > alo and nbhi > blo and a[nahi - 1] == b[nbhi - 1]:
            nahi -= 1
            nbhi -= 1
        _recurse(a, b, alo, blo, nahi, nbhi, answer, depth - 1)
        for i in range(ahi - nahi):
            answer.append((nahi + i, nbhi + i))


def _collapse(matches):
    """把逐行匹配对压成连续的 (i, j, length) 块。"""
    answer = []
    start_a = start_b = None
    length = 0
    for i, j in matches:
        if (start_a is not None and i == start_a + length
                and j == start_b + length):
            length += 1
        else:
            if start_a is not None:
                answer.append((start_a, start_b, length))
            start_a, start_b, length = i, j, 1
    if length:
        answer.append((start_a, start_b, length))
    return answer


def matching_blocks(a, b):
    """返回单调递增的匹配块 ``[(i, j, n), ...]``，末尾带哨兵。"""
    matches = []
    _recurse(a, b, 0, 0, len(a), len(b), matches, 10)
    blocks = _collapse(matches)
    blocks.append((len(a), len(b), 0))
    return blocks


def opcodes(a, b):
    """返回差异操作码 ``[(tag, i0, i1, j0, j1), ...]``。

    tag 取 ``equal`` / ``replace`` / ``delete`` / ``insert``。
    """
    result = []
    i = j = 0
    for ai, bj, size in matching_blocks(a, b):
        tag = "equal"
        if i < ai and j < bj:
            tag = "replace"
        elif i < ai:
            tag = "delete"
        elif j < bj:
            tag = "insert"
        if tag != "equal":
            result.append((tag, i, ai, j, bj))
        if size:
            result.append(("equal", ai, ai + size, bj, bj + size))
        i, j = ai + size, bj + size
    return result
