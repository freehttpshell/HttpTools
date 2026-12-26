# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""文件校验值：一次读盘算出 MD5 / SHA1 / SHA256 / SHA512 / CRC32 / SM3。

为什么要单独一个模块： 「文件信息检测」工具除了看文件"是什么"，还要看
"是不是同一份" —— 下载校验、比对两个包是否一致、给别人一个可核对的指纹，
都要这些摘要值。六个算法共用**一遍**读盘（每块数据同时喂给所有 hasher），
比逐个算快好几倍。

实现要点：
  · 分块读（默认 1MB），几个 G 的文件也不会把内存吃爆；
  · SM3 走 OpenSSL 的 hashlib（OpenSSL 1.1.1+ 才有）；环境不支持时值为
    空字符串，由界面显示"不支持"，绝不抛异常 —— 其余算法照常出结果；
  · CRC32 用 zlib，补前导 0 到 8 位（和 7-Zip / WinRAR 显示的一致）；
  · should_stop 回调返回 True 时提前收工（窗口被关掉 / 重新选了文件），
    返回已算出的部分（未算完的为空字符串）。
"""
import hashlib
import os
import zlib

# 界面展示顺序（也是计算顺序）
ALGOS = ("MD5", "SHA1", "SHA256", "SHA512", "CRC32", "SM3")

# 展示名 -> hashlib 算法名（CRC32 不是 hashlib 的，单独处理）
_HASHLIB_NAMES = {
    "MD5": "md5",
    "SHA1": "sha1",
    "SHA256": "sha256",
    "SHA512": "sha512",
    "SM3": "sm3",
}

CHUNK_SIZE = 1024 * 1024        # 1MB 一块：读盘次数和内存占用都合适


def supported(algos=ALGOS):
    """当前环境算得出来的算法（SM3 依赖 OpenSSL 3，个别老环境没有）。"""
    out = []
    for name in algos:
        if name == "CRC32":
            out.append(name)
            continue
        try:
            hashlib.new(_HASHLIB_NAMES[name])
        except (ValueError, TypeError):
            continue
        out.append(name)
    return out


def compute_digests(path, algos=ALGOS, chunk_size=CHUNK_SIZE,
                    should_stop=None):
    """算出文件的各项校验值，返回 {算法名: 十六进制小写字符串}。

    环境不支持的算法、以及 should_stop 提前中止时没算完的算法，值为 ""。
    文件读不了会抛 OSError（交给调用方决定怎么提示）。
    """
    hashers = {}
    for name in algos:
        if name == "CRC32":
            continue
        try:
            hashers[name] = hashlib.new(_HASHLIB_NAMES[name])
        except (ValueError, TypeError):
            hashers[name] = None            # 环境不支持，值为空
    crc = 0 if "CRC32" in algos else None

    stopped = False
    with open(path, "rb") as fp:
        while True:
            if should_stop is not None and should_stop():
                stopped = True
                break
            block = fp.read(chunk_size)
            if not block:
                break
            for hasher in hashers.values():
                if hasher is not None:
                    hasher.update(block)
            if crc is not None:
                crc = zlib.crc32(block, crc)

    values = {}
    for name in algos:
        if name == "CRC32":
            values[name] = "" if (crc is None or stopped) else \
                format(crc & 0xFFFFFFFF, "08x")
            continue
        hasher = hashers.get(name)
        if hasher is None or stopped:
            values[name] = ""
        else:
            values[name] = hasher.hexdigest()
    return values


def stat_size(path):
    """文件字节数（读不到就返回 0，只用于界面展示，不抛）。"""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0
