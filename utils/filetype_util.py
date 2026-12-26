# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""文件真实格式探测：按**内容**认格式，而不是看扩展名。

为什么需要它：扩展名是用户或程序随手起的，改名、下载被截断、恶意伪装都能
让扩展名说谎 —— 拿不准"这个文件到底是什么"时，只能看字节本身。

判据优先级（返回值里的 evidence 会写明用的是哪一条）：
  1. 文件头魔数 / 容器结构 —— 最可靠：PNG 的 89 50 4E 47、ZIP 的 PK\\x03\\x04；
  2. 容器内部的成员名 —— ZIP 家族（docx/xlsx/pptx/apk/jar/epub/odt）全是
     ZIP，只能靠内部目录名区分；
  3. 没有魔数时的文本尝试 —— BOM / UTF-8 / GB18030 解码，再按 JSON、XML、
     HTML、SVG、shebang 这类结构特征细分。

少数格式的魔数不在文件开头（ISO9660 / UDF 的标识在第 16 扇区 32KB 处、VHD 的
conectix 与 DMG 的 koly 在文件末尾 512 字节、TGA 2.0 的签名在最后 26 字节），
只读 8KB 头永远碰不到 —— 这类走"按需多读一次"的分支（见 _disc_hit / _tail_hit），
不会为了它们把每份文件的读取量都抬到 32KB。

还有一批格式**根本没有魔数**，只能靠结构关系反推，也各有专门分支：
  · STL 二进制版 —— "80 字节头 + 4 字节三角形数 × 50 字节"要正好等于文件大小；
  · MPEG-TS —— 偏移 0 / 188 / 376 三处都是同步字节 0x47（188 字节定长包）；
  · BSON / Safetensors —— 头部长度字段 + 首个元素的类型/结构要自洽；
  · 裸文件系统镜像 —— 引导扇区里的 NTFS / exFAT / FAT 标识、ext 的超级块魔数。

对外只有 read_head() / detect_file() / hex_dump() 三个函数。
"""
import json
import os
import zipfile

from PIL import Image

# 读这么多字节足够认出绝大多数格式（关键字段都在文件前部）
HEAD_BYTES = 8192

# 光盘镜像的特殊位置：ISO9660 / UDF 的"卷结构标识"从第 16 个扇区（2048 字节/扇区）
# 开始，即 32768（0x8000）处的描述符类型字节之后 —— 标识串本体在 32769（0x8001）。
# 只给这两种格式按需多读这一次，不抬高 HEAD_BYTES（否则每份文件都要多读 24KB）。
DISC_DESC_OFFSET = 32769
# VHD 的魔数 conectix 在文件**末尾** 512 字节的 footer 里（固定盘没有头部副本）
VHD_FOOTER_BYTES = 512

# hex dump 展示多少字节
HEX_DUMP_BYTES = 32
HEX_DUMP_WIDTH = 16

# JSON 想验"能不能完整解析"时，最大读全文的阈值
JSON_FULL_LIMIT = 8 * 1024 * 1024

# 文本类格式可能用到的扩展名：用来判断"扩展名与真实格式是否对得上"
TEXT_EXTS = (
    "txt", "text", "md", "markdown", "log", "ini", "cfg", "conf", "toml", "yaml",
    "yml", "json", "json5", "xml", "html", "htm", "xhtml", "svg", "csv", "tsv",
    "py", "pyw", "js", "mjs", "cjs", "ts", "tsx", "jsx", "java", "c", "h", "cpp",
    "hpp", "cs", "go", "rs", "rb", "php", "pl", "lua", "sh", "bash", "zsh", "bat",
    "cmd", "ps1", "sql", "css", "scss", "less", "vue", "kt", "swift", "dart", "m",
    "dockerfile", "gitignore", "properties", "env", "rst", "tex", "vtt", "srt",
)

# 简单签名表：(偏移, 魔数, 格式名, 类别, MIME, 常见扩展名, 判定依据的说明)
SIMPLE_SIGNATURES = [
    # ⚠ Access 的 MDB / ACCDB 要排在最前面：它们的头 4 字节是 00 01 00 00，和
    #   TrueType 字体撞在同一个偏移上，只能靠偏移 4 处的 "Standard Jet DB" 抢下来。
    (4, b"Standard Jet DB", "Microsoft Access 数据库（MDB）", "数据", "application/x-msaccess",
     ("mdb",), "偏移 4 处 Standard Jet DB"),
    (4, b"Standard ACE DB", "Microsoft Access 数据库（ACCDB）", "数据", "application/x-msaccess",
     ("accdb",), "偏移 4 处 Standard ACE DB"),
    (0, b"\x89PNG\r\n\x1a\n", "PNG 图片", "图片", "image/png", ("png",), "PNG 文件头"),
    (0, b"\xff\xd8\xff", "JPEG 图片", "图片", "image/jpeg",("jpg", "jpeg", "jpe", "jfif"), "JPEG (SOI) 文件头"),
    (0, b"GIF87a", "GIF 图片", "图片", "image/gif", ("gif",), "GIF87a 文件头"),
    (0, b"GIF89a", "GIF 图片", "图片", "image/gif", ("gif",), "GIF89a 文件头"),
    (0, b"BM", "BMP 位图", "图片", "image/bmp",("bmp", "dib"), "BMP 文件头"),
    (0, b"II*\x00", "TIFF 图片（小端）", "图片", "image/tiff",("tif", "tiff"), "TIFF 文件头"),
    (0, b"MM\x00*", "TIFF 图片（大端）", "图片", "image/tiff",("tif", "tiff"), "TIFF 文件头"),
    (0, b"\x00\x00\x01\x00", "Windows 图标（ICO）", "图片", "image/x-icon",("ico",), "ICO 文件头"),
    (0, b"\x00\x00\x02\x00", "Windows 光标（CUR）", "图片", "image/x-icon",("cur",), "CUR 文件头"),
    (0, b"\x00\x00\x00\x0cjP  ", "JPEG 2000 图片（JP2）", "图片", "image/jp2",("jp2", "j2k", "jpx"), "JP2 文件头"),
    (0, b"8BPS", "Photoshop 文档（PSD）", "图片", "image/vnd.adobe.photoshop",("psd",), "PSD 文件头"),
    (0, b"#?RADIANCE", "Radiance HDR 图像", "图片", "image/vnd.radiance",("hdr",), "HDR 文件头"),
    (0, b"%PDF-", "PDF 文档", "文档", "application/pdf", ("pdf",), "PDF 文件头"),
    (0, b"%!PS", "PostScript 文档", "文档", "application/postscript",("ps", "eps"), "PostScript 文件头"),
    (0, b"{\\rtf", "RTF 富文本文档", "文档", "application/rtf",("rtf",), "RTF 文件头"),
    (0, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "旧版 Office 复合文档（DOC/XLS/PPT/MSI）","文档", "application/x-ole-storage", ("doc", "xls", "ppt", "msi", "msg"),"OLE2 复合文档文件头"),
    (0, b"SQLite format 3\x00", "SQLite 数据库", "数据", "application/vnd.sqlite3",("sqlite", "sqlite3", "db"), "SQLite 文件头"),
    (0, b"\x1f\x8b", "GZIP 压缩数据", "压缩包", "application/gzip",("gz", "tgz"), "GZIP 文件头"),
    (0, b"BZh", "BZIP2 压缩数据", "压缩包", "application/x-bzip2",("bz2", "tbz2"), "BZIP2 文件头"),
    (0, b"\xfd7zXZ\x00", "XZ 压缩数据", "压缩包", "application/x-xz",("xz", "txz"), "XZ 文件头"),
    (0, b"(\xb5/\xfd", "Zstandard 压缩数据", "压缩包", "application/zstd",("zst",), "ZSTD 文件头"),
    (0, b"7z\xbc\xaf\x27\x1c", "7-Zip 压缩包", "压缩包", "application/x-7z-compressed",("7z",), "7Z 文件头"),
    (0, b"Rar!\x1a\x07\x00", "RAR 压缩包（v4）", "压缩包", "application/vnd.rar",("rar",), "RAR 文件头"),
    (0, b"Rar!\x1a\x07\x01\x00", "RAR 压缩包（v5）", "压缩包", "application/vnd.rar",("rar",), "RAR5 文件头"),
    (0, b"\x04\x22\x4d\x18", "LZ4 压缩数据", "压缩包", "application/x-lz4",("lz4",), "LZ4 文件头"),
    (0, b"\x7fELF", "Linux 可执行文件（ELF）", "可执行文件","application/x-executable", ("elf", "so", "o", "bin"), "ELF 文件头"),
    (0, b"\xfe\xed\xfa\xce", "Mach-O 可执行文件（32 位）", "可执行文件","application/x-mach-binary", ("macho",), "Mach-O 文件头"),
    (0, b"\xce\xfa\xed\xfe", "Mach-O 可执行文件（32 位，小端）", "可执行文件","application/x-mach-binary", ("macho",), "Mach-O 文件头"),
    (0, b"\xfe\xed\xfa\xcf", "Mach-O 可执行文件（64 位）", "可执行文件","application/x-mach-binary", ("macho",), "Mach-O 文件头"),
    (0, b"\xcf\xfa\xed\xfe", "Mach-O 可执行文件（64 位，小端）", "可执行文件","application/x-mach-binary", ("macho",), "Mach-O 文件头"),
    (0, b"dex\n", "Android DEX 字节码", "可执行文件","application/x-dex", ("dex",), "DEX 文件头"),
    (0, b"\x00asm", "WebAssembly 模块（WASM）", "可执行文件","application/wasm", ("wasm",), "WASM 文件头"),
    (0, b"ttcf", "字体集合（TTC）", "字体", "font/collection", ("ttc",), "TTC 文件头"),
    (0, b"\x00\x01\x00\x00", "TrueType 字体（TTF）", "字体","font/ttf", ("ttf",), "TTF 文件头"),
    (0, b"OTTO", "OpenType 字体（OTF）", "字体", "font/otf", ("otf",), "OTF 文件头"),
    (0, b"wOFF", "Web 字体（WOFF）", "字体", "font/woff", ("woff",), "WOFF 文件头"),
    (0, b"wOF2", "Web 字体（WOFF2）", "字体", "font/woff2", ("woff2",), "WOFF2 文件头"),
    (0, b"ID3", "MP3 音频（含 ID3 标签）", "音频", "audio/mpeg",("mp3",), "ID3 标签头"),
    (0, b"fLaC", "FLAC 无损音频", "音频", "audio/flac", ("flac",), "FLAC 文件头"),
    (0, b"OggS", "Ogg 音频/视频（OGG/OPUS）", "音频", "audio/ogg",("ogg", "oga", "opus"), "OggS 文件头"),
    (0, b"MThd", "MIDI 音频", "音频", "audio/midi", ("mid", "midi"), "MIDI 文件头"),
    # FORM（IFF 容器，子类型 AIFF / ILBM / 8SVX …）走 _form_hit 分支看偏移 8 的子类型
    (0, b"\x00\x00\x01\xba", "MPEG 视频（PS）", "视频", "video/mpeg",("mpg", "mpeg"), "MPEG 起始码"),
    (0, b"\x00\x00\x01\xb3", "MPEG 视频（ES）", "视频", "video/mpeg",("mpg", "mpeg"), "MPEG 起始码"),
    (0, b"FLV\x01", "Flash 视频（FLV）", "视频", "video/x-flv", ("flv",), "FLV 文件头"),
    (0, b"\x30\x26\xb2\x75", "Windows Media 媒体（ASF/WMV/WMA）", "视频", "video/x-ms-asf", ("wmv", "wma", "asf"), "ASF 文件头"),
    (0, b"regf", "Windows 注册表配置单元", "数据", "application/x-windows-registry",("dat",), "REGF 文件头"),
    (0, b"L\x00\x00\x00\x01\x14\x02\x00", "Windows 快捷方式（LNK）", "数据", "",("lnk",), "LNK 文件头"),

    # ---- 虚拟磁盘镜像（运维 / 虚拟化常见，都是头部固定魔数） ----
    # VHDX：头部 8 字节签名 vhdxfile（VHD 的 conectix 在文件尾部，见 _vhdfooter_hit）
    (0, b"vhdxfile", "VHDX 虚拟磁盘（Hyper-V）", "磁盘镜像", "application/x-vhd",("vhdx",), "VHDX 头部签名 vhdxfile"),
    # VMDK：稀疏盘 / 单文件盘的头部魔数 KDMV（描述符文本盘不适用）
    (0, b"KDMV", "VMDK 虚拟磁盘（VMware）", "磁盘镜像", "application/x-vmdk",("vmdk",), "VMDK 稀疏盘头 KDMV"),
    # QCOW2：QEMU/KVM 的默认磁盘格式
    (0, b"QFI\xfb", "QCOW2 虚拟磁盘（QEMU/KVM）", "磁盘镜像", "application/x-qcow2",("qcow2",), "QCOW2 头部魔数 QFI\\xFB"),
    # SquashFS：只读压缩文件系统镜像。Ubuntu 的 snap 包**就是** squashfs，
    # 所以认它等于认 snap —— 注意没有 "snap" 这种头部魔数，.snap 的头部是 hsqs
    (0, b"hsqs", "SquashFS 只读文件系统镜像（snap / sqfs）", "磁盘镜像",
     "application/x-squashfs", ("snap", "sqfs", "squashfs", "sfs"), "SquashFS v4 超级块 hsqs（小端）"),

    # ---- 归档类补充 ----
    # CPIO：Linux initramfs / rpm 内部用的老归档。三种 ASCII 头都是 6 字节魔数：
    # 070701 = newc（最常见）、070702 = newc 带校验和、070707 = odc（老 ASCII）
    (0, b"070701", "CPIO 归档（newc，如 initramfs）", "压缩包", "application/x-cpio",("cpio",), "CPIO newc 魔数 070701"),
    (0, b"070702", "CPIO 归档（newc 带 CRC）", "压缩包", "application/x-cpio",("cpio",), "CPIO CRC 魔数 070702"),
    (0, b"070707", "CPIO 归档（odc 老格式）", "压缩包", "application/x-cpio",("cpio",), "CPIO odc 魔数 070707"),

    # ---- 数据类补充 ----
    # Parquet：文件头与文件尾都是 PAR1（尾部那份不读，头部这份足够）
    (0, b"PAR1", "Apache Parquet 列存文件", "数据", "application/x-parquet",("parquet",), "Parquet 头部魔数 PAR1"),

    # ---- 证书 / 密钥类（PEM 是 ASCII 文本，但头部装甲串本身就是可靠的魔数） ----
    # ⚠ PEM 必须排在文本兜底之前（这里就是），否则会被判成"纯文本"。
    #   文件带 BOM 或开头有空行的 PEM 认不出来（少数情况），会退回纯文本。
    (0, b"-----BEGIN CERTIFICATE-----", "PEM 证书（X.509）", "证书",
     "application/x-pem-file", ("crt", "cer", "pem"), "PEM 装甲头 -----BEGIN CERTIFICATE-----"),
    (0, b"-----BEGIN CERTIFICATE REQUEST-----", "PEM 证书签名请求（CSR）", "证书",
     "application/x-pem-file", ("csr", "pem"), "PEM 装甲头 -----BEGIN CERTIFICATE REQUEST-----"),
    (0, b"-----BEGIN PRIVATE KEY-----", "PEM 私钥（PKCS#8）", "证书",
     "application/x-pem-file", ("key", "pem"), "PEM 装甲头 -----BEGIN PRIVATE KEY-----"),
    (0, b"-----BEGIN RSA PRIVATE KEY-----", "PEM RSA 私钥（PKCS#1）", "证书",
     "application/x-pem-file", ("key", "pem"), "PEM 装甲头 -----BEGIN RSA PRIVATE KEY-----"),
    (0, b"-----BEGIN OPENSSH PRIVATE KEY-----", "OpenSSH 私钥（PEM 装甲）", "证书",
     "application/x-pem-file", ("key", "pem"), "OpenSSH 私钥装甲头"),
    (0, b"-----BEGIN EC PRIVATE KEY-----", "PEM EC 私钥", "证书",
     "application/x-pem-file", ("key", "pem"), "PEM 装甲头 -----BEGIN EC PRIVATE KEY-----"),
    (0, b"-----BEGIN DSA PRIVATE KEY-----", "PEM DSA 私钥", "证书",
     "application/x-pem-file", ("key", "pem"), "PEM 装甲头 -----BEGIN DSA PRIVATE KEY-----"),
    (0, b"-----BEGIN ENCRYPTED PRIVATE KEY-----", "PEM 加密私钥（PKCS#8）", "证书",
     "application/x-pem-file", ("key", "pem"), "PEM 装甲头 -----BEGIN ENCRYPTED PRIVATE KEY-----"),
    (0, b"-----BEGIN PUBLIC KEY-----", "PEM 公钥（SubjectPublicKeyInfo）", "证书",
     "application/x-pem-file", ("pub", "pem"), "PEM 装甲头 -----BEGIN PUBLIC KEY-----"),
    (0, b"-----BEGIN PGP PUBLIC KEY BLOCK-----", "PGP 公钥块", "证书",
     "application/pgp-keys", ("asc", "pgp", "pub"), "PGP 装甲头 -----BEGIN PGP PUBLIC KEY BLOCK-----"),
    (0, b"-----BEGIN PGP PRIVATE KEY BLOCK-----", "PGP 私钥块", "证书",
     "application/pgp-keys", ("asc", "pgp", "key"), "PGP 装甲头 -----BEGIN PGP PRIVATE KEY BLOCK-----"),
    (0, b"-----BEGIN PGP MESSAGE-----", "PGP 加密消息", "证书",
     "application/pgp-encrypted", ("asc", "pgp", "gpg"), "PGP 装甲头 -----BEGIN PGP MESSAGE-----"),
    (0, b"-----BEGIN PGP SIGNATURE-----", "PGP 签名", "证书",
     "application/pgp-signature", ("asc", "sig", "gpg"), "PGP 装甲头 -----BEGIN PGP SIGNATURE-----"),
    (0, b"---- BEGIN SSH2 PUBLIC KEY ----", "SSH2 公钥文件", "证书",
     "application/x-ssh-key", ("pub",), "SSH2 公钥装甲头"),
    (0, b"PuTTY-User-Key-File-", "PuTTY 私钥（PPK）", "证书",
     "application/x-putty-key", ("ppk",), "PuTTY 私钥文件头"),
    (0, b"\xfe\xed\xfe\xed", "Java 密钥库（JKS）", "证书",
     "application/x-java-keystore", ("jks",), "JKS 文件头 FE ED FE ED"),

    # ---- 图片：专业 / 无损 / 游戏贴图 / 科研（PIL 打不开，但魔数很确定） ----
    (0, b"qoif", "QOI 图片", "图片", "image/qoi", ("qoi",), "QOI 文件头 qoif"),
    (0, b"farbfeld", "Farbfeld 无损图片", "图片", "image/x-farbfeld", ("ff",), "Farbfeld 文件头"),
    (0, b"FLIF", "FLIF 无损图片", "图片", "image/flif", ("flif",), "FLIF 文件头"),
    (0, b"gimp xcf ", "GIMP 工程文件（XCF）", "图片", "image/x-xcf", ("xcf",), "XCF 文件头 gimp xcf"),
    (0, b"\x76\x2f\x31\x01", "OpenEXR 高动态范围图像", "图片", "image/x-exr", ("exr",), "OpenEXR 魔数 76 2F 31 01"),
    (0, b"DDS ", "DirectDraw 表面贴图（DDS）", "图片", "image/vnd-ms.dds", ("dds",), "DDS 标识 + 头部长度 124 核对"),
    (0, b"\xabKTX 11\xbb\r\n\x1a\n", "Khronos 纹理（KTX 1）", "图片", "image/ktx", ("ktx",), "KTX1 标识"),
    (0, b"\xabKTX 20\xbb\r\n\x1a\n", "Khronos 纹理（KTX 2）", "图片", "image/ktx2", ("ktx2",), "KTX2 标识"),
    (0, b"\x00\x00\x00\x0cJXL \r\n\x87\n", "JPEG XL 图片（容器格式）", "图片", "image/jxl", ("jxl",), "JXL 容器签名盒"),
    (0, b"\xff\x0a", "JPEG XL 图片（裸码流）", "图片", "image/jxl", ("jxl",), "JXL 裸码流头 FF 0A"),

    # ---- 音频：无损 / 语音 / 模块音乐（魔数都在文件头） ----
    # APE 的标识是 "MAC "（带尾空格），英文文本里会出现 —— 要核对版本与描述符长度
    (0, b"MAC ", "Monkey's Audio 无损音频（APE）", "音频", "audio/x-ape", ("ape",),
     "APE 标识 MAC 空格 + 版本号与描述符长度核对"),
    (0, b"wvpk", "WavPack 无损音频", "音频", "audio/x-wavpack", ("wv",), "WavPack 文件头"),
    (0, b"MPCK", "Musepack 音频（SV8）", "音频", "audio/x-musepack", ("mpc",), "Musepack SV8 头 MPCK"),
    (0, b"MP+\x07", "Musepack 音频（SV7）", "音频", "audio/x-musepack", ("mpc",), "Musepack SV7 头 MP+ 07"),
    (0, b"#!AMR", "AMR 语音音频", "音频", "audio/amr", ("amr",), "AMR 标识 #!AMR"),
    (0, b"Speex   ", "Speex 语音音频", "音频", "audio/x-speex", ("spx",), "Speex 文件头"),
    (0, b"caff", "Apple Core Audio（CAF）", "音频", "audio/x-caf", ("caf",), "CAF 文件头"),
    # AU 的 4 字节标识太短（".snd" 在文档里也可能出现），要核对 24 字节数据偏移与编码号
    (0, b".snd", "Sun/NeXT 音频（AU，大端）", "音频", "audio/basic", ("au", "snd"),
     "AU 大端头 .snd + 24 字节数据偏移核对"),
    (0, b"dns.", "Sun/NeXT 音频（AU，小端）", "音频", "audio/basic", ("au", "snd"),
     "AU 小端头 dns. + 24 字节数据偏移核对"),
    (0, b"IMPM", "Impulse Tracker 模块（IT）", "音频", "audio/x-it", ("it",), "IT 模块头 IMPM"),
    (0, b"Extended Module: ", "FastTracker 模块（XM）", "音频", "audio/x-xm", ("xm",), "XM 模块头"),
    (44, b"SCRM", "Scream Tracker 3 模块（S3M）", "音频", "audio/x-s3m", ("s3m",), "偏移 44 处的 S3M 标记 SCRM"),
    (1080, b"M.K.", "ProTracker 模块（MOD）", "音频", "audio/x-mod", ("mod",), "偏移 1080 处的 MOD 子类型标记"),

    # ---- 视频：容器 / 传输流 ----
    (0, b"DKIF", "AV1 / VP8 IVF 视频", "视频", "video/x-ivf", ("ivf",), "IVF 文件头 DKIF"),
    (0, b".RMF", "RealMedia 视频（RM / RMVB）", "视频", "application/vnd.rn-realmedia",
     ("rm", "rmvb"), "RealMedia 文件头 .RMF"),
    (0, b"\x06\x0e\x2b\x34\x02\x05\x01\x01\x0d\x01\x02", "MXF 专业媒体容器", "视频",
     "application/mxf", ("mxf",), "MXF 分区包 KLV key"),

    # ---- 文档 / 电子书 ----
    (0, b"AT&TFORM", "DjVu 扫描文档", "文档", "image/vnd.djvu", ("djvu", "djv"), "DjVu 标识 AT&TFORM"),
    (0, b"ITSF", "Windows 帮助文档（CHM）", "文档", "application/vnd.ms-htmlhelp", ("chm",), "CHM 文件头 ITSF"),
    (0, b"ITOLITLS", "Microsoft Reader 电子书（LIT）", "文档", "application/x-ms-reader", ("lit",), "LIT 文件头 ITOLITLS"),
    (60, b"BOOKMOBI", "Kindle 电子书（MOBI / AZW3）", "文档", "application/x-mobipocket-ebook",
     ("mobi", "azw", "azw3", "prc"), "偏移 60 处的 BOOKMOBI 标识"),
    (0, b"bplist00", "Apple 二进制属性列表（plist）", "数据", "application/x-plist", ("plist",), "bplist 文件头"),
    (0, b"bplist01", "Apple 二进制属性列表（plist）", "数据", "application/x-plist", ("plist",), "bplist 文件头"),

    # ---- 可执行 / 字节码补充 ----
    (0, b"BC\xc0\xde", "LLVM 位码（Bitcode）", "可执行文件", "application/x-llvm-bitcode", ("bc", "ll"), "LLVM 位码魔数 BC C0 DE"),
    (0, b"\x1bLua", "Lua 字节码", "可执行文件", "application/x-lua-bytecode", ("luac",), "Lua 字节码魔数"),

    # ---- 数据：科研 / 大数据 / 运维（很多是直读文件头就能定的） ----
    (0, b"\x89HDF\r\n\x1a\n", "HDF5 科学数据", "数据", "application/x-hdf5", ("h5", "hdf5", "hdf"), "HDF5 文件头"),
    (0, b"CDF\x01", "NetCDF 科学数据（经典格式）", "数据", "application/x-netcdf", ("nc", "cdf"), "NetCDF 标识 CDF 01"),
    (0, b"CDF\x02", "NetCDF 科学数据（64 位偏移）", "数据", "application/x-netcdf", ("nc", "cdf"), "NetCDF 标识 CDF 02"),
    (0, b"CDF\x05", "NetCDF 科学数据（CDF-5）", "数据", "application/x-netcdf", ("nc", "cdf"), "NetCDF 标识 CDF 05"),
    (0, b"\x93NUMPY", "NumPy 数组（NPY）", "数据", "application/x-numpy", ("npy",), "NumPy 魔数 93 NUMPY"),
    (0, b"GGUF", "GGUF 大模型权重", "数据", "application/x-gguf", ("gguf",), "GGUF 文件头"),
    (0, b"MATLAB 5.0 MAT-file", "MATLAB 数据文件", "数据", "application/x-matlab-data", ("mat",), "MATLAB MAT 文件头"),
    (0, b"ARROW1", "Apache Arrow IPC 数据", "数据", "application/vnd.apache.arrow.file",
     ("arrow", "feather"), "Arrow 文件头 ARROW1"),
    (0, b"Obj\x01", "Apache Avro 数据", "数据", "application/avro", ("avro",), "Avro 文件头 Obj 01"),
    # ORC 只有 3 个字母，英文句首也能出现 → 要求第 4 字节是不可打印字符
    (0, b"ORC", "Apache ORC 列存文件", "数据", "application/x-orc", ("orc",), "ORC 文件头 + 第 4 字节非可打印"),
    (0, b"SIMPLE  =", "FITS 天文数据", "数据", "application/fits", ("fits", "fit", "fts"), "FITS 头卡标识 SIMPLE  ="),
    (0, b"\xd4\xc3\xb2\xa1", "PCAP 网络抓包（小端，微秒）", "数据", "application/vnd.tcpdump.pcap",
     ("pcap", "cap"), "PCAP 魔数 D4 C3 B2 A1"),
    (0, b"\xa1\xb2\xc3\xd4", "PCAP 网络抓包（大端，微秒）", "数据", "application/vnd.tcpdump.pcap",
     ("pcap", "cap"), "PCAP 魔数 A1 B2 C3 D4"),
    (0, b"\x4d\x3c\xb2\xa1", "PCAP 网络抓包（小端，纳秒）", "数据", "application/vnd.tcpdump.pcap",
     ("pcap", "cap"), "PCAP 魔数 4D 3C B2 A1"),
    (0, b"\xa1\xb2\x3c\x4d", "PCAP 网络抓包（大端，纳秒）", "数据", "application/vnd.tcpdump.pcap",
     ("pcap", "cap"), "PCAP 魔数 A1 B2 3C 4D"),
    (0, b"\x0a\x0d\x0d\x0a", "PCAPNG 网络抓包", "数据", "application/x-pcapng", ("pcapng",), "PCAPNG 块类型 0A 0D 0D 0A"),
    # Redis RDB 头是 "REDIS" + 4 位十进制版本号
    (0, b"REDIS", "Redis 数据库快照（RDB）", "数据", "application/x-redis-rdb", ("rdb",),
     "REDIS 标识 + 4 位版本号核对"),
    (0, b"ElfFile\x00", "Windows 事件日志（EVTX）", "数据", "application/x-evtx", ("evtx",), "EVTX 文件头 ElfFile"),
    (0, b"MDMP", "Windows 内存转储（minidump）", "数据", "application/x-minidump", ("dmp", "mdmp"), "minidump 文件头 MDMP"),
    # Prefetch 的 SCCA 后面跟 uint32 版本号（17 / 23 / 26 / 30…）
    (0, b"SCCA", "Windows 预读文件（Prefetch）", "数据", "application/x-prefetch", ("pf",),
     "Prefetch 头 SCCA + 版本号核对"),
    (0, b"MAM\x04", "Windows 预读文件（Prefetch，已压缩）", "数据", "application/x-prefetch", ("pf",),
     "Prefetch XPRESS 压缩头 MAM 04"),
    (0, b"Microsoft C/C++ MSF 7.00", "Windows 调试符号（PDB）", "数据", "application/x-pdb", ("pdb",), "PDB 文件头"),
    (0, b"!BDN", "Outlook 数据文件（PST）", "数据", "application/vnd.ms-outlook", ("pst",), "PST 文件头 !BDN"),
    (0, b"\x03\xd9\xa2\x9a", "KeePass 数据库（KDBX）", "数据", "application/x-keepass", ("kdbx",), "KDBX 签名 03 D9 A2 9A"),
    (0, b"\x00\x00\x27\x0a", "ESRI Shapefile 矢量数据", "数据", "application/x-esri-shapefile",
     ("shp", "shx"), "Shapefile 魔数 00 00 27 0A"),

    # ---- 压缩 / 归档补充 ----
    (0, b"MSCF", "Microsoft 压缩包（CAB）", "压缩包", "application/vnd.ms-cab-compressed", ("cab",), "CAB 文件头 MSCF"),
    (0, b"\xed\xab\xee\xdb", "RPM 软件包", "压缩包", "application/x-rpm", ("rpm",), "RPM 魔数 ED AB EE DB"),
    (0, b"xar!", "XAR 归档（macOS PKG 内层）", "压缩包", "application/x-xar", ("xar", "pkg"), "XAR 文件头 xar!"),
    (0, b"Cr24", "Chrome 扩展包（CRX）", "压缩包", "application/x-chrome-extension", ("crx",), "CRX 文件头 Cr24"),
    (0, b"\x1f\x9d", "Unix compress 压缩数据（Z）", "压缩包", "application/x-compress", ("z", "taz"), "compress 魔数 1F 9D"),
    (0, b"LZIP", "lzip 压缩数据", "压缩包", "application/x-lzip", ("lz",), "lzip 文件头 LZIP"),
    # ACE 的标识在偏移 7（前面是 0x60EA 头 + CRC + 头长度），不是偏移 0
    (7, b"**ACE**", "ACE 压缩包", "压缩包", "application/x-ace-compressed", ("ace",),
     "偏移 7 处的 **ACE** 标识（前 2 字节 60 EA）"),

    # ---- 磁盘镜像 / 固件 ----
    (0, b"ANDROID!", "Android boot 镜像", "磁盘镜像", "application/x-android-bootimg", ("img",),
     "Android boot 头 ANDROID!"),
    (0, b"\x3a\xff\x26\xed", "Android 稀疏镜像", "磁盘镜像", "application/x-android-sparse", ("img",),
     "稀疏镜像魔数 3A FF 26 ED"),
    (0, b"\x27\x05\x19\x56", "U-Boot 固件镜像（uImage）", "磁盘镜像", "application/x-uboot",
     ("img", "uimg"), "U-Boot 魔数 27 05 19 56"),
    (0, b"<<< Oracle VM VirtualBox Disk Image >>>", "VDI 虚拟磁盘（VirtualBox）", "磁盘镜像",
     "application/x-vdi", ("vdi",), "VDI 头部签名字符串"),
    (0, b"MSWIM\x00\x00\x00", "Windows 映像（WIM / ESD）", "磁盘镜像", "application/x-ms-wim",
     ("wim", "swm", "esd"), "WIM 文件头 MSWIM"),
    (0, b"sqsh", "SquashFS 只读文件系统镜像（大端）", "磁盘镜像", "application/x-squashfs",
     ("sqfs", "squashfs"), "SquashFS 超级块 sqsh（大端）"),

    # ---- 3D 模型 / CAD ----
    (0, b"glTF", "glTF 3D 模型（GLB 二进制）", "3D 模型", "model/gltf-binary", ("glb",), "GLB 魔数 glTF"),
    (0, b"ply\n", "Stanford PLY 3D 模型", "3D 模型", "application/x-ply", ("ply",), "PLY 文件头 ply"),
    (0, b"ply\r\n", "Stanford PLY 3D 模型", "3D 模型", "application/x-ply", ("ply",), "PLY 文件头 ply（CRLF）"),
    (0, b"Kaydara FBX Binary  \x00", "Autodesk FBX 3D 模型（二进制）", "3D 模型", "application/x-fbx",
     ("fbx",), "FBX 二进制文件头"),
    (0, b"PXR-USDC", "Pixar USD 场景（USDC 二进制）", "3D 模型", "application/x-usd", ("usdc",), "USDC 魔数 PXR-USDC"),
    (0, b"BLENDER", "Blender 工程文件", "3D 模型", "application/x-blender", ("blend",), "Blender 文件头"),
    # DWG 头是 "AC" + 4 位数字版本号（AC1015 / AC1027 / AC1032…）
    (0, b"AC10", "AutoCAD 图纸（DWG）", "3D 模型", "image/vnd.dwg", ("dwg",),
     "DWG 版本号 AC10xx 核对"),
]

# ===================== 弱签名的合理性核对 =====================
# 有几种格式的"魔数"只有 2~4 字节，日常文本里也可能出现（"MAC " / "ORC" / "BM" /
# ".snd"），光比前几字节必然误判 —— 这类签名要再过一道结构核对才敢认。键是魔数本身。

# dBase / FoxPro 的版本字节（0x03 = dBASE III 最常见）
DBF_VERSION_BYTES = frozenset(
    (0x02, 0x03, 0x04, 0x05, 0x30, 0x31, 0x32, 0x43, 0x63,
     0x83, 0x8B, 0x8E, 0xCB, 0xE5, 0xF5))


def _bmp_plausible(head, size):
    """BMP 只看 2 字节 "BM" 太容易误判（文本里也能出现），加个体积字段核对。"""
    if len(head) < 6:
        return False
    declared = int.from_bytes(head[2:6], "little")
    return 26 <= declared <= max(size, len(head)) + 4096


def _dds_plausible(head, size):
    """DDS 的 "DDS " 4 字节偏短，核对头长度字段（规范固定 124）与宽高。"""
    if len(head) < 20:
        return False
    if int.from_bytes(head[4:8], "little") != 124:
        return False
    height = int.from_bytes(head[12:16], "little")
    width = int.from_bytes(head[16:20], "little")
    return 0 < width <= 1 << 16 and 0 < height <= 1 << 16


def _ape_plausible(head, size):
    """APE 标识是 "MAC "（带尾空格），英文文本里很容易出现，所以要核对版本号
    区间与描述符长度（APE 3.98+ 规范里固定 52 字节）。"""
    if len(head) < 12:
        return False
    version = int.from_bytes(head[4:6], "little")
    descriptor = int.from_bytes(head[8:12], "little")
    return 1000 <= version <= 6000 and 8 <= descriptor <= 4096


def _au_plausible(head, size):
    """AU（.snd）的 4 字节标识太短，配后面两个字段一起看：数据偏移不小于 24，
    编码编号落在规范里的 1~27。大小端各一套。"""
    if len(head) < 16:
        return False
    order = "big" if head[:4] == b".snd" else "little"
    offset = int.from_bytes(head[4:8], order)
    encoding = int.from_bytes(head[12:16], order)
    return offset >= 24 and 1 <= encoding <= 27


def _redis_plausible(head, size):
    """Redis RDB 头是 "REDIS" + 4 位十进制版本号（例如 REDIS0011）。"""
    return len(head) >= 9 and head[5:9].isdigit()


def _orc_plausible(head, size):
    """"ORC" 只有 3 个字母（英文句首就能出现），要求第 4 字节是不可打印字符。"""
    return len(head) > 3 and not (0x20 <= head[3] < 0x7F)


def _dwg_plausible(head, size):
    """DWG 头是 "AC" + 4 位数字版本号（AC1015 / AC1027 / AC1032…）。"""
    return len(head) >= 6 and head[2:6].isdigit()


def _prefetch_plausible(head, size):
    """SCCA 后面是 uint32 版本号（实测落在 17 / 23 / 26 / 30 一带）。"""
    return len(head) >= 8 and 15 <= int.from_bytes(head[4:8], "little") <= 40


def _ace_plausible(head, size):
    """ACE 的老壳是 0x60EA（与 ARJ 同源），**ACE** 落在它后面的偏移 7。"""
    return head[:2] == b"\x60\xea"


SIGNATURE_CHECKS = {
    b"BM": _bmp_plausible,
    b"DDS ": _dds_plausible,
    b"MAC ": _ape_plausible,
    b".snd": _au_plausible,
    b"dns.": _au_plausible,
    b"REDIS": _redis_plausible,
    b"ORC": _orc_plausible,
    b"AC10": _dwg_plausible,
    b"SCCA": _prefetch_plausible,
    b"**ACE**": _ace_plausible,
}


def read_head(path, size=HEAD_BYTES):
    """读文件开头 size 字节（文件更短就有多少读多少）。"""
    with open(path, "rb") as f:
        return f.read(size)


def hex_dump(data, limit=HEX_DUMP_BYTES, width=HEX_DUMP_WIDTH):
    """把字节排成经典的 hex + ASCII 视图（多行）。"""
    rows = []
    for off in range(0, min(len(data), limit), width):
        chunk = data[off:off + width]
        hexs = " ".join("%02X" % b for b in chunk).ljust(width * 3 - 1)
        text = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in chunk)
        rows.append("%08X  %s  |%s|" % (off, hexs, text))
    return "\n".join(rows)


def _hex_of(data, count=None):
    """前若干字节的十六进制串，用于 evidence。"""
    chunk = data if count is None else data[:count]
    return " ".join("%02X" % b for b in chunk)


def _hit(name, category, mime, exts, evidence, extra=None):
    return {"name": name, "category": category, "mime": mime,
            "exts": tuple(exts), "evidence": evidence, "extra": list(extra or [])}


def declared_ext(path):
    """路径上写的扩展名（小写、不含点；没有则空串）。"""
    return os.path.splitext(path)[1].lower().lstrip(".")


# ===================== 格式判定 =====================

def _looks_like_text(text):
    """可打印字符占比够高才算文本（二进制里那堆控制字符会把它刷下去）。"""
    if not text:
        return False
    bad = sum(1 for ch in text
              if ord(ch) < 32 and ch not in "\r\n\t\f\b")
    return bad <= max(1, len(text) // 100)


def _guess_utf16(head):
    """没 BOM 的 UTF-16：隔位大量 0x00 是它的典型特征。"""
    if len(head) < 16:
        return None
    half = len(head) // 2
    even_nul = head[0::2].count(0)
    odd_nul = head[1::2].count(0)
    if odd_nul > half * 0.6 and even_nul < half * 0.1:
        return "utf-16-le"
    if even_nul > half * 0.6 and odd_nul < half * 0.1:
        return "utf-16-be"
    return None


def _decode_head(head, enc):
    """按编码解码文件头；头正好切在多字节字符中间时回退几个字节再试。

    这一步必须有：我们只读前 8KB，中文/emoji 这类多字节字符很容易被切一半，
    严格解码会直接抛 UnicodeDecodeError —— 之前"一个 30KB 的中文 JSON
    被判成未识别二进制"就是栽在这里。
    """
    for cut in (0, 1, 2, 3):
        if cut >= len(head):
            break
        chunk = head if cut == 0 else head[:-cut]
        try:
            return chunk.decode(enc)
        except UnicodeDecodeError:
            continue
        except LookupError:
            return None
    return None


def _text_hit(text, enc, enc_label, path, size):
    """已经确认是文本了，再看结构特征细分（JSON/XML/HTML/SVG/shell 脚本…）。"""
    stripped = text.lstrip("\ufeff \t\r\n")
    lower = stripped[:512].lower()

    if stripped[:1] in "{[":
        # 头部只有 8KB，大一点的 JSON 会被截断成"解析失败"——文件不大就
        # 读全文再判，免得把好好的 JSON 说成"疑似"
        for cand in _json_candidates(text, enc, path, size):
            try:
                json.loads(cand.lstrip("\ufeff \t\r\n"))
                return _hit("JSON 数据", "文本", "application/json", ("json",),
                            "内容可完整解析为 JSON（%s 编码）" % enc_label)
            except (ValueError, TypeError):
                continue
        return _hit("疑似 JSON 数据（解析失败，可能不完整）", "文本",
                    "application/json", ("json",),
                    "以 { 或 [ 开头但无法完整解析（%s 编码）" % enc_label)
    if lower.startswith("<?xml"):
        if "<svg" in lower[:400]:
            return _hit("SVG 矢量图", "图片", "image/svg+xml", ("svg",),
                        "XML 声明 + <svg> 根节点（%s 编码）" % enc_label)
        return _hit("XML 文档", "文本", "application/xml", ("xml",),
                    "以 <?xml 声明开头（%s 编码）" % enc_label)
    if lower.startswith("<!doctype html") or "<html" in lower[:200]:
        return _hit("HTML 网页", "文本", "text/html", ("html", "htm", "xhtml"),
                    "含 HTML 文档结构（%s 编码）" % enc_label)
    if stripped.startswith("#!"):
        first = stripped.splitlines()[0][:80]
        return _hit("Shell / 脚本文件", "文本", "text/x-shellscript", (),
                    "以 shebang 开头：%s" % first)
    if stripped.startswith("ISO-10303-21"):
        return _hit("STEP 三维模型（ISO 10303-21）", "3D 模型", "model/step",
                    ("step", "stp"), "以 ISO-10303-21 头开始（STEP / P21 交换文件）")
    if _looks_like_delimited(stripped):
        return _hit("分隔符文本（表格类，疑似 CSV/TSV）", "文本", "text/csv",
                    ("csv", "tsv"), "多行都由同一种分隔符切出多个字段（%s 编码）" % enc_label)
    return _hit("纯文本", "文本", "text/plain", TEXT_EXTS,
                "内容可解码为 %s 文本，无已知魔数" % enc_label)


def _json_candidates(text, enc, path, size):
    """JSON 判定用的文本候选：先给头部，文件不大（<= 8MB）再补一份全文。"""
    yield text
    if size and HEAD_BYTES < size <= JSON_FULL_LIMIT:
        try:
            with open(path, "rb") as f:
                yield f.read().decode(enc, "ignore")
        except (OSError, UnicodeDecodeError):
            pass


def _looks_like_delimited(text, min_rows=3, min_cols=2):
    """粗略判断是不是 CSV/TSV：前几行都能切出同样多的字段。"""
    lines = [ln for ln in text.splitlines()[:6] if ln.strip()]
    if len(lines) < min_rows:
        return False
    for sep in (",", "\t", ";"):
        counts = [len(ln.split(sep)) for ln in lines]
        if min(counts) >= min_cols and len(set(counts)) <= 2:
            return True
    return False


# BSON 的合法"元素类型"字节（规范里的全部取值，外加空文档的 0x00 终止符）
BSON_ELEMENT_TYPES = frozenset(
    list(range(0x01, 0x14)) + [0x7F, 0xFF, 0x00])


def _bson_hit(head, size):
    """BSON（MongoDB 导出）没有魔数，只能整个文档头一起核对：

      1. 头 4 字节是**小端**总长度，要落在 [5, 文件大小] 之内；
         （⚠ 有人把魔数写成 b"\\x00\\x00\\x00" —— 小端下那意味着长度是 16MB 的
          整数倍，正常文档永远匹配不上，别照抄）
      2. 第 5 字节是合法元素类型（0x01~0x13 / 0x7F / 0xFF；空文档是 0x00 终止符）；
      3. 紧接着是元素的 C 字符串名字（1~64 个可打印 ASCII 字节，以 NUL 收尾）。

    三条都过才认。随机二进制能同时凑齐三条的概率极低，所以放在简单签名表后面
    当兜底也不会把别的格式抢走。
    """
    if len(head) < 6:
        return None
    declared = int.from_bytes(head[:4], "little")
    if declared < 5 or declared > max(size, len(head)):
        return None
    etype = head[4]
    if etype not in BSON_ELEMENT_TYPES:
        return None
    if etype == 0x00:                       # 空文档：长度必须是 5，第 5 字节是终止符
        if declared == 5 and head[5] == 0x00:
            return _hit("BSON 数据（MongoDB）", "数据", "application/bson", ("bson",),
                        "BSON 空文档头（总长度 5 字节）")
        return None
    end = head.find(b"\x00", 5)
    if end < 0 or not (1 <= end - 5 <= 64):
        return None
    name = head[5:end]
    if not all(0x20 <= b < 0x7F for b in name):
        return None
    return _hit("BSON 数据（MongoDB）", "数据", "application/bson", ("bson",),
                "BSON 文档头（总长度 %d 字节 + 元素类型 0x%02X + 元素名 %r）"
                % (declared, etype, name.decode("ascii")),
                ["第一个元素的类型编号：0x%02X" % etype])


# ASN.1 DER 里用来区分"到底是哪种 ASN.1 文件"的 OID 片段
ASN1_SEQUENCE_PREFIX = b"\x30\x82"                 # SEQUENCE + 2 字节长度
PKCS12_OID = b"\x2a\x86\x48\x86\xf7\x0d\x01\x0c"   # 1.2.840.113549.1.12（PKCS#12）
X509_COMMON_NAME_OID = b"\x06\x03\x55\x04\x03"     # id-at-commonName（X.509 证书必有）


def _asn1_hit(head, size):
    """`30 82` 开头的 ASN.1 DER：证书 / 私钥 / PKCS#12 包**共用这个前缀**，
    光看两个字节分不出谁是谁 —— 只看前缀就报 "PKCS#12" 会把 .der 证书说错。

    所以这里：先核对长度字段（SEQUENCE 声明的内容长度 + 4 应当等于文件大小），
    再在文件头里找特征 OID 细分；什么特征都没有、长度也对不上就**返回 None**，
    交给后面的判定（最后老实说"未识别"），不硬猜。
    """
    if len(head) < 8:
        return None
    declared = int.from_bytes(head[2:4], "big")
    if declared < 16:
        return None
    exact = bool(size) and declared + 4 == size
    truncated = bool(size) and declared + 4 > size
    tail = "（DER 长度 %d，与文件大小%s）" % (
        declared, "吻合" if exact else ("不符，文件被截断" if truncated else "不一致"))
    extra = ["ASN.1 SEQUENCE 声明长度 %d 字节" % declared]

    if PKCS12_OID in head[:4096]:
        return _hit("PKCS#12 证书包（PFX/P12）", "证书", "application/x-pkcs12",
                    ("pfx", "p12"), "ASN.1 DER 序列 + PKCS#12 OID" + tail, extra)
    if X509_COMMON_NAME_OID in head[:4096]:
        return _hit("X.509 证书（DER 编码）", "证书", "application/x-x509-ca-cert",
                    ("der", "cer", "crt"), "ASN.1 DER 序列 + X.509 主题 OID" + tail, extra)
    if exact:
        # 长度严丝合缝但不认识里面的 OID：至少能确定"这是一份完整的 DER 数据"
        return _hit("ASN.1 DER 编码数据（证书 / 密钥 / PKCS#12 之一）", "数据",
                    "application/pkcs7-mime", ("der",),
                    "ASN.1 DER 序列，长度与文件大小吻合" + tail, extra)
    return None


def _disc_hit(path, size):
    """光盘镜像：卷结构标识在第 16 扇区（偏移 0x8001），不在文件开头。

    只做一次 seek + 读 5 字节（不做整块读取）。ISO9660 是 CD001；UDF（DVD /
    蓝光 / 大容量 ISO）是 BEA01 / NSR0x —— 两者常同时出现在同一张混合盘上。
    """
    if size < DISC_DESC_OFFSET + 5:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(DISC_DESC_OFFSET)
            ident = f.read(5)
    except OSError:
        return None
    table = {
        b"CD001": ("ISO 9660 光盘镜像", "application/x-iso9660-image", ("iso",),
                   "偏移 0x8001（第 16 扇区）的主卷描述符标识 CD001"),
        b"BEA01": ("UDF 光盘镜像", "application/x-udf", ("iso", "udf"),
                   "偏移 0x8001 的 UDF 卷识别序列 BEA01"),
        b"NSR02": ("UDF 光盘镜像", "application/x-udf", ("iso", "udf"),
                   "偏移 0x8001 的 UDF 卷识别序列 NSR02"),
        b"NSR03": ("UDF 光盘镜像", "application/x-udf", ("iso", "udf"),
                   "偏移 0x8001 的 UDF 卷识别序列 NSR03"),
    }
    if ident not in table:
        return None
    name, mime, exts, why = table[ident]
    return _hit(name, "磁盘镜像", mime, exts, why)


def _tail_hit(path, size):
    """魔数在**文件尾部**的格式，一次尾部读取一起判（不为它们单独多读几遍）：

      · VHD —— 末尾 512 字节 footer 开头的 conectix（固定盘只有这一份）；
      · DMG —— 末尾 512 字节 UDIF trailer 开头的 koly；
      · TGA —— 末尾 26 字节里的 TRUEVISION-XFILE 签名（Targa 2.0 才写）。

    顺带提一句 VHDX：它是新格式且签名 vhdxfile 在文件开头，已由签名表覆盖。
    """
    if size < 26:
        return None
    want = min(size, VHD_FOOTER_BYTES)
    try:
        with open(path, "rb") as f:
            f.seek(-want, os.SEEK_END)
            tail = f.read(want)
    except OSError:
        return None
    if len(tail) >= VHD_FOOTER_BYTES and tail[:8] == b"conectix":
        return _hit("VHD 虚拟磁盘（Hyper-V）", "磁盘镜像", "application/x-vhd", ("vhd",),
                    "文件末尾 512 字节 footer 的 conectix 魔数")
    if len(tail) >= VHD_FOOTER_BYTES and tail[:4] == b"koly":
        return _hit("Apple 磁盘映像（DMG）", "磁盘镜像", "application/x-apple-diskimage",
                    ("dmg",), "文件末尾 512 字节 UDIF trailer 的 koly 魔数")
    # TGA footer 的最后 26 字节：4 字节扩展区偏移 + 4 字节开发者区偏移 +
    # 16 字节签名 TRUEVISION-XFILE + '.' + NUL
    if len(tail) >= 26 and tail[-18:-2] == b"TRUEVISION-XFILE" and tail[-2:] == b".\x00":
        return _hit("Targa 图片（TGA 2.0）", "图片", "image/x-tga", ("tga",),
                    "文件末尾 26 字节的 TRUEVISION-XFILE 签名")
    return None


def _ar_hit(head, size):
    """ar 归档（`!<arch>`）：Unix 静态库 .a 与 Debian 包 .deb 共用一个头，
    deb 的首个成员一定叫 debian-binary —— 靠成员名分开。"""
    if head[:8] != b"!<arch>\n":
        return None
    if b"debian-binary" in head[:128]:
        return _hit("Debian 软件包（DEB）", "压缩包",
                    "application/vnd.debian.binary-package", ("deb",),
                    "ar 归档 + 首个成员 debian-binary")
    return _hit("Unix ar 归档（静态库 .a）", "压缩包", "application/x-archive",
                ("a", "ar"), "ar 归档标识 !<arch>")


def _form_hit(head):
    """IFF 家族的 FORM 容器：子类型在偏移 8（AIFF / AIFC / ILBM / 8SVX / ANIM）。"""
    kind = head[8:12].decode("latin-1").strip()
    table = {
        "AIFF": ("AIFF 音频", "音频", "audio/aiff", ("aiff", "aif")),
        "AIFC": ("AIFF-C 压缩音频", "音频", "audio/aiff", ("aifc", "aif")),
        "ILBM": ("IFF ILBM 图像", "图片", "image/x-ilbm", ("iff", "ilbm", "lbm")),
        "8SVX": ("IFF 8SVX 音频", "音频", "audio/x-8svx", ("8svx", "iff")),
        "ANIM": ("IFF ANIM 动画", "视频", "video/x-anim", ("anim", "iff")),
    }
    name, cat, mime, exts = table.get(
        kind, ("IFF 容器（未知子类型 %s）" % (kind or "?"), "未知", "", ()))
    return _hit(name, cat, mime, exts, "FORM 文件头，子类型 %s" % (kind or "?"))


def _stl_hit(head, size):
    """STL 有两种，都没有可用的头部魔数：

      · ASCII 版以 "solid" 开头，正文里必有 facet 关键字；
      · 二进制版是"80 字节任意头 + 4 字节三角形数 + 每个三角形 50 字节"，
        只能靠体积关系反推：文件大小 == 84 + 50 × 三角形数。
    """
    if head[:5].lower() == b"solid" and b"facet" in head[:2048].lower():
        return _hit("STL 3D 模型（ASCII）", "3D 模型", "model/stl", ("stl",),
                    "以 solid 开头且正文含 facet 关键字")
    if size >= 84 and (size - 84) % 50 == 0:
        count = int.from_bytes(head[80:84], "little")
        if count and count == (size - 84) // 50:
            return _hit("STL 3D 模型（二进制）", "3D 模型", "model/stl", ("stl",),
                        "80 字节文件头 + 三角形数 %d，与文件体积严丝合缝" % count)
    return None


def _netpbm_hit(head, size):
    """Netpbm（PBM / PGM / PPM / PAM）：头是 ASCII 的 P1~P7，后面跟尺寸。
    单看 "P6" 两个字符太短，所以要确认"魔数 + 空白 + 尺寸数字"这个结构。"""
    if len(head) < 4 or head[0:1] != b"P" or head[1:2] not in b"1234567":
        return None
    if head[:2] == b"P7":                       # PAM 头是 P7 + WIDTH/HEIGHT/DEPTH
        if b"WIDTH" in head[:64]:
            return _hit("PAM 通用像素图（Netpbm）", "图片",
                        "image/x-portable-anymap", ("pam",),
                        "Netpbm PAM 头（P7 + WIDTH 字段）")
        return None
    i = 2
    while i < len(head) and head[i:i + 1] in (b" ", b"\t", b"\n", b"\r"):
        i += 1
    start = i
    while i < len(head) and 0x30 <= head[i] <= 0x39:
        i += 1
    if not 1 <= i - start <= 5:                 # 宽度必须是 1~5 位十进制
        return None
    if head[i:i + 1] not in (b" ", b"\t", b"\n", b"\r"):
        return None
    table = {"1": ("PBM 位图（Netpbm，ASCII）", ("pbm",)),
             "2": ("PGM 灰度图（Netpbm，ASCII）", ("pgm",)),
             "3": ("PPM 像素图（Netpbm，ASCII）", ("ppm",)),
             "4": ("PBM 位图（Netpbm，二进制）", ("pbm",)),
             "5": ("PGM 灰度图（Netpbm，二进制）", ("pgm",)),
             "6": ("PPM 像素图（Netpbm，二进制）", ("ppm",))}
    name, exts = table[head[1:2].decode()]
    return _hit(name, "图片", "image/x-portable-anymap", exts,
                "Netpbm 头 %s + 空白 + 尺寸数字" % head[:2].decode())


def _ts_hit(head, size):
    """MPEG-TS 没有魔数，靠"188 字节定长包、每包都以同步字节 0x47 开头"这个
    规律：偏移 0 / 188 / 376 三处都必须是 0x47（随机数据撞上的概率约 6e-8）。"""
    if len(head) < 377:
        return None
    if head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47:
        return _hit("MPEG 传输流（TS / M2TS）", "视频", "video/mp2t",
                    ("ts", "m2ts", "mts", "tp"),
                    "偏移 0 / 188 / 376 处均为同步字节 0x47（188 字节包结构）")
    return None


def _beam_hit(head, size):
    """Erlang BEAM 字节码：IFF 风格的 FOR1 容器，偏移 8 处是 "BEAM"。"""
    if head[:4] == b"FOR1" and head[8:12] == b"BEAM":
        return _hit("Erlang VM 字节码（BEAM）", "可执行文件",
                    "application/x-erlang-beam", ("beam",),
                    "FOR1 容器 + 偏移 8 处的 BEAM 标识")
    return None


def _safetensors_hit(head, size):
    """safetensors 没有魔数：头 8 字节是**小端**的 JSON 头长度 N，第 9 字节必须
    是 JSON 对象的起始 '{'，且 8 + N 不能超过文件大小 —— 三条都过才认。

    （纯 JSON 文件在偏移 0 就是 '{'，这里要求的是偏移 8，不会撞上。）
    """
    if len(head) < 9:
        return None
    n = int.from_bytes(head[:8], "little")
    if not (2 <= n <= 100 * 1024 * 1024):
        return None
    if head[8] != 0x7B:                          # '{'
        return None
    if size and 8 + n > size:
        return None
    return _hit("Safetensors 模型权重", "数据", "application/x-safetensors",
                ("safetensors",),
                "8 字节小端头长度 %d + 偏移 8 处的 '{' 起始 JSON 头" % n)


def _dbf_hit(head, size):
    """dBase / FoxPro 表（DBF）没有魔数，只有"版本字节 + 表头长度"这一对结构：
    表头长度必须是 32 × 字段数 + 33（32 字节表头 + 每字段 32 字节 + 0x0D 结束符），
    再配上 YY MM DD 的更新日期。随机数据很难同时凑齐。"""
    if len(head) < 32 or head[0] not in DBF_VERSION_BYTES:
        return None
    year, month, day = head[1], head[2], head[3]
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    header_len = int.from_bytes(head[8:10], "little")
    if header_len < 33 or (header_len - 33) % 32:
        return None
    fields = (header_len - 33) // 32
    return _hit("dBase 数据表（DBF）", "数据", "application/x-dbf", ("dbf",),
                "版本字节 0x%02X + 表头长度 %d（%d 个字段）+ 更新日期 %04d-%02d-%02d"
                % (head[0], header_len, fields, year + 1900, month, day))


def _boot_sector_hit(head, size):
    """裸文件系统镜像（分区镜像 / 磁盘直读）没有统一魔数，靠引导扇区结构：
    NTFS 与 exFAT 在偏移 3、FAT 在偏移 54 / 82、ext2/3/4 的超级块在偏移 1080。"""
    if len(head) >= 512 and head[510:512] == b"\x55\xaa":
        if head[3:11] == b"NTFS    ":
            return _hit("NTFS 分区镜像 / 引导扇区", "磁盘镜像", "application/x-ntfs",
                        ("img", "ntfs"), "引导扇区偏移 3 处 NTFS 标识（结尾 0x55AA）")
        if head[3:11] == b"EXFAT   ":
            return _hit("exFAT 文件系统镜像", "磁盘镜像", "application/x-exfat",
                        ("img", "exfat"), "引导扇区偏移 3 处 EXFAT 标识（结尾 0x55AA）")
        if head[54:62] in (b"FAT12   ", b"FAT16   ") or head[82:90] == b"FAT32   ":
            # 取真正命中的那一处：偏移 54 是 FAT12/16 的类型串，偏移 82 是 FAT32 的
            fat = head[54:62] if head[54:62] in (b"FAT12   ", b"FAT16   ") else head[82:90]
            kind = fat.decode("latin-1").strip()
            return _hit("%s 文件系统镜像" % kind, "磁盘镜像", "application/x-fat",
                        ("img", "fat"), "引导扇区里的 %s 类型标识（结尾 0x55AA）" % kind)
    if len(head) >= 1082 and head[1080:1082] == b"\x53\xef":
        return _hit("Linux ext2/ext3/ext4 文件系统镜像", "磁盘镜像",
                    "application/x-ext", ("img", "ext4"),
                    "偏移 1080 处的 ext 超级块魔数 53 EF")
    return None


def _pe_hit(head):
    """MZ 开头的再往后看 e_lfanew 处有没有 PE 签名，顺便给出位数/DLL。"""
    if len(head) < 0x40:
        return _hit("DOS 可执行文件（MZ）", "可执行文件", "application/x-dosexec",
                    ("exe", "com"), "MZ 文件头（文件太短，看不到 PE 头）")
    lfanew = int.from_bytes(head[0x3C:0x40], "little")
    if not (0 < lfanew < len(head) - 24) or head[lfanew:lfanew + 4] != b"PE\x00\x00":
        return _hit("DOS 可执行文件（MZ）", "可执行文件", "application/x-dosexec",
                    ("exe", "com"), "MZ 文件头，未找到 PE 签名")
    opt_magic = int.from_bytes(head[lfanew + 24:lfanew + 26], "little")
    bits = {0x10B: "32 位", 0x20B: "64 位"}.get(opt_magic, "位数未知")
    is_dll = bool(int.from_bytes(head[lfanew + 22:lfanew + 24], "little") & 0x2000)
    name = ("Windows 动态链接库（PE %s，DLL）" if is_dll
            else "Windows 可执行文件（PE %s）") % bits
    mime = "application/vnd.microsoft.portable-executable"
    # 常见扩展名按"是不是 DLL"分两份：.ocx（ActiveX 控件）、.cpl（控制面板项）、
    # .scr（屏保）本质上都是 PE 动态库，不给它们就会被误报成"扩展名与真实格式不符"
    exts = (("dll", "ocx", "cpl", "scr", "mui", "ax") if is_dll
            else ("exe", "com", "sys", "efi"))
    return _hit(name, "可执行文件", mime, exts,
                "MZ 文件头 + 偏移 0x%X 处 PE\\0\\0 签名" % lfanew)


def _riff_hit(head):
    """RIFF 是个容器：真正格式在偏移 8 的 4 字节里。"""
    kind = head[8:12]
    table = {
        b"WAVE": ("WAV 音频", "音频", "audio/wav", ("wav",)),
        b"AVI ": ("AVI 视频", "视频", "video/x-msvideo", ("avi",)),
        b"WEBP": ("WEBP 图片", "图片", "image/webp", ("webp",)),
        b"ACON": ("Windows 动画光标（ANI）", "图片", "", ("ani",)),
        b"CDDA": ("CD 音轨（CDA）", "音频", "", ("cda",)),
    }
    name, cat, mime, exts = table.get(
        kind, ("RIFF 容器（未知子类型）", "未知", "", ()))
    ev = "RIFF 文件头，子类型 %s" % (kind.decode("latin-1").strip() or "?")
    return _hit(name, cat, mime, exts, ev)


def _ftyp_hit(head):
    """ISO-BMFF：偏移 4 是 'ftyp'，紧接着的 4 字节 brand 说明具体是什么。"""
    brand = head[8:12].decode("latin-1", "replace").strip()
    table = {
        "isom": ("MP4 视频", "视频", "video/mp4", ("mp4",)),
        "mp42": ("MP4 视频", "视频", "video/mp4", ("mp4",)),
        "iso2": ("MP4 视频", "视频", "video/mp4", ("mp4",)),
        "avc1": ("MP4 视频（H.264）", "视频", "video/mp4", ("mp4",)),
        "M4V ": ("M4V 视频", "视频", "video/x-m4v", ("m4v",)),
        "M4A ": ("M4A 音频", "音频", "audio/mp4", ("m4a",)),
        "qt  ": ("QuickTime 影片（MOV）", "视频", "video/quicktime", ("mov", "qt")),
        "3gp4": ("3GP 视频", "视频", "video/3gpp", ("3gp",)),
        "3gp5": ("3GP 视频", "视频", "video/3gpp", ("3gp",)),
        "heic": ("HEIC 图片（HEIF）", "图片", "image/heic", ("heic", "heif")),
        "heix": ("HEIC 图片（HEIF）", "图片", "image/heic", ("heic", "heif")),
        "mif1": ("HEIF 图片", "图片", "image/heif", ("heif",)),
        "avif": ("AVIF 图片", "图片", "image/avif", ("avif",)),
        "crx ": ("CR3 相机 RAW", "图片", "", ("cr3",)),
    }
    name, cat, mime, exts = table.get(
        brand, ("ISO-BMFF 媒体容器（brand %s）" % (brand or "?"), "视频", "", ()))
    return _hit(name, cat, mime, exts, "ISO-BMFF 文件头（ftyp brand = %s）" % brand)


def _zip_hit(path):
    """ZIP 家族：docx/xlsx/pptx/apk/jar/epub/odt 都是 ZIP，靠内部成员名区分。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if "mimetype" in names:                 # ODF / EPUB
                try:
                    mt = zf.read("mimetype").decode("ascii", "replace").strip()
                except (KeyError, OSError, zipfile.BadZipFile):
                    mt = ""
                odf = {
                    "application/vnd.oasis.opendocument.text":
                        ("OpenDocument 文本文档（ODT）", ("odt",)),
                    "application/vnd.oasis.opendocument.spreadsheet":
                        ("OpenDocument 电子表格（ODS）", ("ods",)),
                    "application/vnd.oasis.opendocument.presentation":
                        ("OpenDocument 演示文稿（ODP）", ("odp",)),
                    "application/epub+zip": ("EPUB 电子书", ("epub",)),
                }
                if mt in odf:
                    name, exts = odf[mt]
                    return _hit(name, "文档", mt, exts,
                                "ZIP 容器 + mimetype 条目 = %s" % mt,
                                ["压缩包内共 %d 个条目" % len(names)])
            if any(n.startswith("word/") for n in names) and "[Content_Types].xml" in names:
                return _hit("Word 文档（DOCX）", "文档",
                            "application/vnd.openxmlformats-officedocument."
                            "wordprocessingml.document", ("docx",),
                            "ZIP 容器 + word/ 目录 + [Content_Types].xml",
                            ["压缩包内共 %d 个条目" % len(names)])
            if any(n.startswith("xl/") for n in names) and "[Content_Types].xml" in names:
                return _hit("Excel 工作簿（XLSX）", "文档",
                            "application/vnd.openxmlformats-officedocument."
                            "spreadsheetml.sheet", ("xlsx", "xlsm"),
                            "ZIP 容器 + xl/ 目录 + [Content_Types].xml",
                            ["压缩包内共 %d 个条目" % len(names)])
            if any(n.startswith("ppt/") for n in names) and "[Content_Types].xml" in names:
                return _hit("PowerPoint 演示文稿（PPTX）", "文档",
                            "application/vnd.openxmlformats-officedocument."
                            "presentationml.presentation", ("pptx",),
                            "ZIP 容器 + ppt/ 目录 + [Content_Types].xml",
                            ["压缩包内共 %d 个条目" % len(names)])
            if "AndroidManifest.xml" in names and any(
                    n.endswith(".dex") for n in names):
                return _hit("Android 应用包（APK）", "压缩包",
                            "application/vnd.android.package-archive", ("apk",),
                            "ZIP 容器 + AndroidManifest.xml + .dex",
                            ["压缩包内共 %d 个条目" % len(names)])
            if any(n.startswith("WEB-INF/") for n in names):
                return _hit("Java Web 应用包（WAR）", "压缩包",
                            "application/java-archive", ("war",),
                            "ZIP 容器 + WEB-INF/ 目录",
                            ["压缩包内共 %d 个条目" % len(names)])
            if "META-INF/MANIFEST.MF" in names or (
                    any(n.startswith("META-INF/") for n in names)
                    and any(n.endswith(".class") for n in names)):
                return _hit("Java 归档（JAR）", "压缩包",
                            "application/java-archive", ("jar",),
                            "ZIP 容器 + META-INF 清单（JAR）",
                            ["压缩包内共 %d 个条目" % len(names)])
            extra = ["压缩包内共 %d 个条目" % len(names)]
            if names:
                extra.append("第一个条目：%s" % names[0])
            return _hit("ZIP 压缩包", "压缩包", "application/zip", ("zip",),
                        "ZIP 文件头（PK\\x03\\x04）", extra)
    except (zipfile.BadZipFile, OSError, ValueError):
        # 头是 PK 但结构坏了：可能是下载被截断的伪 ZIP
        return _hit("损坏或不完整的 ZIP（头部是 PK 但中央目录读不出来）", "压缩包",
                    "application/zip", ("zip",),
                    "ZIP 文件头（PK\\x03\\x04），但结构校验失败")


def _gzip_hit(head):
    """gzip 头里可能带着原始文件名，顺手读出来给用户看。"""
    extra = []
    if len(head) > 10 and head[3] & 0x08:              # FLG.FNAME
        end = head.find(b"\x00", 10)
        if end > 10:
            name = head[10:end].decode("latin-1", "replace")
            extra.append("压缩前的文件名：%s" % name)
    return _hit("GZIP 压缩数据", "压缩包", "application/gzip", ("gz", "tgz"),
                "GZIP 文件头（1F 8B）", extra)


def _tar_hit():
    return _hit("TAR 归档", "压缩包", "application/x-tar", ("tar",),
                "偏移 257 处有 ustar 标记")


def _cafebabe_hit(head):
    """CAFEBABE 是 Java class 和 Mach-O 通用二进制的共用魔数，得看后续字节。"""
    if len(head) >= 8:
        minor = int.from_bytes(head[4:6], "big")
        major = int.from_bytes(head[6:8], "big")
        if minor == 0 and 40 <= major <= 80:           # Java class 大版本号
            return _hit("Java 字节码（CLASS）", "可执行文件", "application/java-vm",
                        ("class",), "CAFEBABE + 版本号 %d.%d（Java class）" % (major, minor))
    return _hit("Mach-O 通用二进制（FAT）", "可执行文件", "application/x-mach-binary",
                ("macho",), "CAFEBABE 通用二进制文件头")


def _ebml_hit(head):
    text = head[:128].lower()
    if b"webm" in text:
        return _hit("WebM 视频", "视频", "video/webm", ("webm",),
                    "EBML 文件头 + DocType=webm")
    if b"matroska" in text:
        return _hit("Matroska 视频（MKV）", "视频", "video/x-matroska", ("mkv", "mka"),
                    "EBML 文件头 + DocType=matroska")
    return _hit("EBML 容器（未知子类型）", "视频", "", (),
                "EBML 文件头（1A 45 DF A3）")


def _is_torrent(head):
    return head[:1] == b"d" and b"announce" in head[:256]


def _match_head(head, size, path):
    """按内容判定格式；认不出来返回 None（交给文本兜底）。"""
    # ---- 需要多看几个字段的容器类，优先判 ----
    if head[:4] == b"RIFF" and len(head) >= 12:
        return _riff_hit(head)
    if head[:4] == b"FORM" and len(head) >= 12:
        return _form_hit(head)
    if head[4:8] == b"ftyp" and len(head) >= 12:
        return _ftyp_hit(head)
    if head[:2] == b"MZ":
        return _pe_hit(head)
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return _ebml_hit(head)
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return _zip_hit(path)
    if head[:2] == b"\x1f\x8b":
        return _gzip_hit(head)
    if len(head) > 262 and head[257:262] == b"ustar":
        return _tar_hit()
    if head[:4] == b"\xca\xfe\xba\xbe":
        return _cafebabe_hit(head)
    if head[:2] == ASN1_SEQUENCE_PREFIX:
        # 证书 / 私钥 / PKCS#12 共用 30 82 前缀，分辨不出来时它会返回 None
        hit = _asn1_hit(head, size)
        if hit:
            return hit
    if _is_torrent(head):
        return _hit("BitTorrent 种子文件", "数据", "application/x-bittorrent",
                    ("torrent",), "bencode 字典 + announce 键")

    # ---- 简单签名表（魔数都在文件开头这几 KB 里） ----
    found = _scan_simple(head, size)
    if found:
        return found

    # ---- 没有魔数、只能按结构反推的格式 ----
    # 都放在签名表后面：它们靠"多处自洽"而不是单一魔数，先让确凿的签名把话说死。
    for probe in (_ar_hit, _stl_hit, _netpbm_hit, _ts_hit, _beam_hit,
                  _boot_sector_hit, _bson_hit, _safetensors_hit, _dbf_hit):
        hit = probe(head, size)
        if hit:
            return hit

    # ---- 魔数不在开头的格式：按需多读一次，别让所有文件都陪读 ----
    # ISO9660 / UDF 的标识在第 16 扇区；VHD / DMG / TGA 的签名在文件尾部。
    # 别的格式都没认出来才走这里，代价是 5 字节 / 512 字节的额外读取。
    hit = _disc_hit(path, size)
    if hit:
        return hit
    return _tail_hit(path, size)


def _scan_simple(head, size):
    """扫一遍简单签名表；没命中返回 None。

    表里有几个 2~4 字节的短魔数（"BM" / "DDS " / "MAC " / "ORC"…），光比前几
    字节会误判，要再过 SIGNATURE_CHECKS 里的合理性核对。
    """
    for off, magic, name, cat, mime, exts, why in SIMPLE_SIGNATURES:
        if head[off:off + len(magic)] != magic:
            continue
        verify = SIGNATURE_CHECKS.get(magic)
        if verify is not None and not verify(head, size):
            continue
        return _hit(name, cat, mime, exts,
                    "%s（%s）" % (why, _hex_of(head, off + len(magic))))
    return None


def _match_text(head, path, size):
    """没有魔数时的文本兜底：BOM -> 无 BOM 的 UTF-16 -> UTF-8 / GB18030。"""
    bom = ((b"\xef\xbb\xbf", "utf-8-sig", "UTF-8（带 BOM）"),
           (b"\xff\xfe\x00\x00", "utf-32-le", "UTF-32 LE（带 BOM）"),
           (b"\x00\x00\xfe\xff", "utf-32-be", "UTF-32 BE（带 BOM）"),
           (b"\xff\xfe", "utf-16-le", "UTF-16 LE（带 BOM）"),
           (b"\xfe\xff", "utf-16-be", "UTF-16 BE（带 BOM）"))
    for sig, enc, label in bom:
        if head.startswith(sig):
            return _text_hit(head.decode(enc, "ignore"), enc, label, path, size)

    guessed = _guess_utf16(head)
    if guessed:
        text = head.decode(guessed, "ignore")
        if _looks_like_text(text):
            label = "UTF-16 %s（无 BOM）" % guessed[-2:].upper()
            return _text_hit(text, guessed, label, path, size)

    for enc, label in (("utf-8", "UTF-8"), ("gb18030", "GB18030/GBK")):
        text = _decode_head(head, enc)
        if text is not None and _looks_like_text(text):
            return _text_hit(text, enc, label, path, size)
    return None


def detect_file(path):
    """探测文件的真实格式，返回 dict：

    {ok, name, category, mime, exts, evidence, extra[], head, size, declared_ext}

    失败（文件不存在 / 是目录 / 读不了）时 ok=False、name 里是失败原因。
    文件名后缀参与判断，但**只用于最后核对"扩展名与真实格式是否一致"**，
    不参与"这是什么格式"的结论。
    """
    info = {"ok": False, "name": "", "category": "", "mime": "", "exts": (),
            "evidence": "", "extra": [], "head": b"", "size": 0,
            "declared_ext": declared_ext(path)}
    if os.path.isdir(path):
        # 拖进来的可能是文件夹：说清楚，别报个"权限不足"让人摸不着头脑
        info["name"] = "这是一个目录，不是文件"
        return info
    try:
        info["size"] = os.path.getsize(path)
        head = read_head(path)
    except OSError as exc:
        info["name"] = "无法读取：%s" % exc
        return info

    info["head"] = head
    if not head:
        info.update(ok=True, name="空文件（0 字节）", category="未知",
                    evidence="文件长度为 0，没有任何内容可判定")
        return info

    found = _match_head(head, info["size"], path) or _match_text(head, path, info["size"])
    if not found:
        found = _hit("未识别的二进制数据", "未知", "", (),
                     "文件头与已知格式都不匹配（可能是加密、自定义或损坏的文件）",
                     ["前 8 字节：%s" % _hex_of(head, 8)])
    info.update(found)
    info["ok"] = True
    _probe_image(info, path)
    return info


def _probe_image(info, path):
    """识别成图片就顺手把尺寸读出来（PIL 只读头部，很快；失败不影响结论）。"""
    if info["category"] != "图片" or "SVG" in info["name"]:
        return
    try:
        with Image.open(path) as im:
            info["extra"].append("图像尺寸：%d × %d 像素，色彩模式 %s"
                                 % (im.width, im.height, im.mode))
            frames = getattr(im, "n_frames", 1)
            if frames > 1:
                info["extra"].append("含 %d 帧（动图或多页）" % frames)
    except Exception:      # noqa: BLE001 —— 扩展信息拿不到就算了
        pass


def check_extension(info):
    """核对"扩展名 vs 真实格式"，返回 (状态文本, 是否一致)。

    一致 -> ("扩展名一致", True)；不一致 -> 带 ⚠ 的说明 + False；
    无法比对（自定义格式、没扩展名）-> 说明文字 + None。
    """
    ext = info.get("declared_ext") or ""
    exts = info.get("exts") or ()
    if not info.get("ok"):
        return "无法判定（读取失败）", None
    if not info.get("size"):
        return "文件长度为 0，没有内容可比对", None
    if not ext:
        return "文件没有扩展名，无法比对（结论完全按内容判定）", None
    if not exts:
        return "该格式没有公认扩展名可比对（结论按内容判定）", None
    if ext in exts:
        return "扩展名一致（.%s）" % ext, True
    return ("⚠ 扩展名与真实格式不符：文件名写着 .%s，内容是%s（常见扩展名：%s）"
            % (ext, info["name"], " / ".join("." + e for e in exts[:6]))), False
