# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""图片处理公共小工具：读图 / 体积格式化 / iCCP 清理 / 等比缩放。

工具箱里的「PNG转ICO」和「图片压缩」两个窗口都要做同一件事：把用户随便
丢进来的图读成像素。这些坑踩过一次就够了，所以统一收在这里：

  · 用户图可能是动图 / 多页 TIFF / 多尺寸 ICO —— 得选一帧；
  · 手机拍的 JPEG 带 EXIF 方向标记 —— 得摆正，否则出来的图是躺着的；
  · PS / 截图工具导出的 PNG 常带自相矛盾的 ICC 块 —— libpng 会刷警告；
  · 各种奇怪色彩模式（P / I;16 / CMYK / LA）—— 统一转 RGBA。
"""
import io
import os

from PIL import Image, ImageOps

# PNG 文件头（8 字节）
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def strip_png_iccp(data):
    """把 PNG 里的 iCCP（ICC 色彩配置）块摘掉，其余字节原样保留。

    为什么要有这一步：PS / 截图工具导出的 PNG 经常带一个自相矛盾的
    ICC 配置块（iCCP 的 cHRM 与文件里的 sRGB 声明不一致），libpng 解码
    时会往控制台打一行
        libpng warning: iCCP: cHRM chunk does not match sRGB
    看着像报错，其实图能正常解码 —— 本程序不做色彩管理，只取像素，
    这个配置块完全用不到，直接摘掉可以让控制台干净。
    非 PNG（jpg/bmp 等）或结构异常的数据原样返回，交给 Pillow 处理。
    """
    if not data.startswith(_PNG_SIGNATURE):
        return data

    out = bytearray(_PNG_SIGNATURE)
    pos = len(_PNG_SIGNATURE)
    complete = False
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        chunk_type = data[pos + 4:pos + 8]
        end = pos + 12 + length          # 4 长度 + 4 类型 + 数据 + 4 CRC
        if end > len(data):
            return data                  # 结构异常，原样交给 Pillow 去报错
        if chunk_type != b"iCCP":
            out += data[pos:end]
        pos = end
        if chunk_type == b"IEND":
            complete = True
            break
    # 只有完整走到 IEND 才认这次重写：残缺文件一律原样返回
    # （不然会把手里的半截数据当成"处理过"的文件交出去）
    return bytes(out) if complete else data


def human_size(num_bytes):
    """字节数 -> 人看的字符串（B / KB / MB / GB）。"""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if unit == "B":
            if size < 1024:
                return "%d B" % int(size)
        elif unit == "GB" or size < 1024:
            return "%.1f %s" % (size, unit)
        size /= 1024
    return "%.1f GB" % size


def frame_note(raw):
    """多帧 / 多尺寸图的说明文字（单帧图返回空串）。

    ICO 里存的是多档尺寸，Pillow 打开时给的是**最大**那一档；
    动图 / 多页 TIFF 则统一取第 1 帧。
    """
    if (raw.format or "").upper() == "ICO":
        sizes = sorted(raw.info.get("sizes", []))
        if len(sizes) > 1:
            return "原 ICO 含 %d 个尺寸，已取最大的 %d × %d" % (
                len(sizes), sizes[-1][0], sizes[-1][1])
        return ""
    frames = getattr(raw, "n_frames", 1)
    if frames > 1:
        return "动图/多页图共 %d 帧，只取第 1 帧" % frames
    return ""


def load_image(path):
    """读图 -> (RGBA 图, 格式名, 处理提示)。

    不挑格式：Pillow 能解码的位图都能读。失败（坏文件 / 不支持的格式）
    抛 OSError 或 ValueError，调用方自己兜。
    """
    with open(path, "rb") as f:
        raw_bytes = strip_png_iccp(f.read())
    with Image.open(io.BytesIO(raw_bytes)) as raw:
        fmt = (raw.format or "").upper()
        note = frame_note(raw)
        raw.seek(0)                       # 多帧图回到第 1 帧
        raw.load()
        img = ImageOps.exif_transpose(raw)   # 摆正 EXIF 方向
        img = img.convert("RGBA")
    if not fmt:
        fmt = os.path.splitext(path)[1].lstrip(".").upper()
    return img, fmt, note


def downscale_to_fit(image, max_edge):
    """等比缩到最长边不超过 max_edge（max_edge <= 0 表示不限制）。

    大图一步缩小会出现严重采样混叠（细线丢失、边缘发脏），所以先逐级减半
    到目标的两倍以内，再用 LANCZOS 缩到位。
    """
    if not max_edge or max_edge <= 0:
        return image
    w, h = image.size
    if max(w, h) <= max_edge:
        return image

    scale = max_edge / float(max(w, h))
    target = (max(int(round(w * scale)), 1), max(int(round(h * scale)), 1))
    img = image
    while img.width > target[0] * 2 and img.height > target[1] * 2:
        img = img.resize((img.width // 2, img.height // 2),
                         Image.Resampling.LANCZOS)
    return img.resize(target, Image.Resampling.LANCZOS)
