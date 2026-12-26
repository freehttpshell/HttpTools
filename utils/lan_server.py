#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""「局域网文件互传」的 HTTP 服务端（纯标准库，无第三方依赖）。

结构：
* `LanShare`          —— 给界面用的启停控制器（start / stop / running）
* `_ShareServer`      —— ThreadingHTTPServer 子类，跟踪活动连接以便停止时掐断
* `_Handler`          —— 路由：GET / 文件列表页、GET /upload 上传页、
                         GET /files/<名> 下载/预览、POST /upload 收文件
* `local_ipv4_list()` —— 枚举本机局域网 IP（主出口 IP 排最前）

设计要点：
* 上传用 **流式** multipart 解析：边读边落盘（64KB 一块），2GB 的文件
  也只占 64KB 内存；先写 `<名>.httpart` 临时文件，收完 `os.replace`
  原子改名，半截文件不会污染根目录；
* 浏览器能自己显示的类型（html/js/图片/PDF/视频…）按 **inline** 发，
  其余带 `Content-Disposition: attachment` 交给浏览器下载；
  `?dl=1` 可以强制下载 inline 类型；
* 文件名安全：只取 basename、拒绝路径分隔符和 `..`，重名自动追加
  ` (1)`、` (2)`，杜绝覆盖和目录穿越；
* 事件回调 `on_event(kind, text)` 在**工作线程**里被调用，界面侧必须
  通过 Qt 信号转发，不能直接摸控件。
"""

import html
import json
import mimetypes
import errno
import os
import re
import socket
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import disk_usage
from urllib.parse import parse_qs, quote, unquote, urlparse

# 磁盘剩余空间安全边际：请求体比剩余空间还大时直接拒收（507），
# 防止把共享盘写满。除此之外**不限文件大小**——服务是流式落盘的，
# 多大的文件都只占 64KB 内存（2026-11-12 去掉原 2GB 上限，用户要传
# 3GB+ 的 ISO）。
_DISK_MARGIN = 256 * 1024 * 1024

# multipart 解析的读块大小
_CHUNK = 64 * 1024

# 浏览器能直接显示（inline）的扩展名 —— 其余一律 attachment
INLINE_EXTS = {
    ".html", ".htm", ".xhtml", ".js", ".mjs", ".css", ".txt", ".log",
    ".json", ".xml", ".svg", ".md", ".csv",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".ico",
    ".pdf", ".mp4", ".webm", ".m4v", ".mp3", ".wav", ".ogg", ".m4a",
}

# mimetypes 覆盖不到 / 覆盖不对的补一手（.js 在部分 Windows 上会判错）
_MIME_FIX = {
    ".js": "text/javascript", ".mjs": "text/javascript",
    ".json": "application/json", ".md": "text/markdown",
    ".csv": "text/csv", ".log": "text/plain",
    ".mp4": "video/mp4", ".webm": "video/webm",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
    ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".apk": "application/vnd.android.package-archive",
}

_TEXTUAL = re.compile(r"^(text/|application/(json|xml|javascript))")


def human_size(n):
    """字节数 -> 人话（1.5 KB / 23.4 MB / 2.1 GB）。"""
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            if unit == "B":
                return "%d B" % int(f)
            return "%.1f %s" % (f, unit)
        f /= 1024.0
    return "%d B" % n


def local_ipv4_list():
    """本机所有局域网 IPv4，主出口 IP 排最前；过滤回环/链路本地。

    主出口 IP 用 UDP connect 探测（不发包，只是让协议栈选路由），
    这是拿到「真正连着局域网那块网卡」最可靠的办法。

    排序：主出口 > 私网段地址（192.168/10./172.16-31）> 其它
    （VMware / VPN 虚拟网卡这类公网段地址垫底，很少是用户想用的）。
    """
    ips = []

    def _add(ip):
        if not ip or ip in ips:
            return
        if ip.startswith("127.") or ip.startswith("169.254.") or ip == "0.0.0.0":
            return
        ips.append(ip)

    primary = None
    try:                                    # 主出口 IP
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(0.5)
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            _add(primary)
        finally:
            s.close()
    except OSError:
        pass
    try:                                    # 其余网卡
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            _add(info[4][0])
    except socket.gaierror:
        pass

    def _rank(ip):
        if ip == primary:
            return 0
        try:
            import ipaddress
            if ipaddress.ip_address(ip).is_private:
                return 1
        except ValueError:
            pass
        return 2

    return sorted(ips, key=lambda ip: (_rank(ip), ip))


def _guess_mime(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in _MIME_FIX:
        mime = _MIME_FIX[ext]
    else:
        mime, _enc = mimetypes.guess_type(name)
        mime = mime or "application/octet-stream"
    if _TEXTUAL.match(mime) and "charset" not in mime:
        mime += "; charset=utf-8"
    return mime


def unique_path(folder, filename):
    """folder 里给 filename 找个不重名的落点：`a.txt` -> `a (1).txt`。"""
    base = os.path.basename(filename.replace("\\", "/")).strip()
    # 手机/浏览器可能传带 Windows 保留字符的文件名，不清洗会让 open()
    # 抛 OSError、整个上传连接断掉且前端只看到笼统的「失败」
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).rstrip(" .")
    base = base.lstrip(".") or "file"       # 防止 ".." / 隐藏名
    cand = Path(folder) / base
    if not cand.exists():
        return cand
    stem, ext = os.path.splitext(base)
    for i in range(1, 10000):
        cand = Path(folder) / ("%s (%d)%s" % (stem, i, ext))
        if not cand.exists():
            return cand
    return Path(folder) / ("%s-%d%s" % (stem, int(time.time()), ext))


# ================================================================ 页面

_PAGE_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;
     background:#F0F3F8;color:#1F2430;min-height:100vh}
.wrap{max-width:860px;margin:0 auto;padding:20px 16px 40px}
.hero{background:linear-gradient(135deg,#4A7FE0,#5B8DEF);
      border-radius:12px;padding:22px 24px;color:rgb(255,255,255);
      display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.hero .badge{width:46px;height:46px;border-radius:12px;
      background:rgba(255,255,255,.22);display:flex;align-items:center;
      justify-content:center;font-size:24px;flex:none}
.hero h1{font-size:19px;margin-bottom:4px}
.hero p{font-size:13px;opacity:.85}
.hero .spacer{flex:1}
.hero a.btn{background:rgb(255,255,255);color:#2F6FD0;text-decoration:none;
      padding:8px 16px;border-radius:6px;font-size:14px;font-weight:bold;
      white-space:nowrap}
.hero a.btn.ghost{background:rgba(255,255,255,.16);
      color:rgb(255,255,255);border:1px solid rgba(255,255,255,.5)}
.card{background:rgb(255,255,255);border-radius:10px;margin-top:16px;
      border:1px solid #E3E8EF;overflow:hidden}
.bar{display:flex;align-items:center;gap:10px;padding:12px 16px;
     border-bottom:1px solid #EDEFF4;flex-wrap:wrap}
.bar input{flex:1;min-width:180px;border:1px solid #D8DEE7;
     border-radius:6px;padding:8px 12px;font-size:14px;outline:none}
.bar input:focus{border-color:#5B8DEF}
.bar .count{font-size:13px;color:#7C8DA6;white-space:nowrap}
table{width:100%;border-collapse:collapse;font-size:14px}
th{background:#F5F7FA;color:#5A6478;font-weight:normal;text-align:left;
   padding:9px 16px;border-bottom:1px solid #EDEFF4;white-space:nowrap}
td{padding:9px 16px;border-bottom:1px solid #EDEFF4}
tr:last-child td{border-bottom:none}
tr:hover td{background:#F8FAFE}
td .ico{margin-right:8px}
td a{color:#2F6FD0;text-decoration:none;word-break:break-all}
td a:hover{text-decoration:underline}
td .sub{color:#7C8DA6;font-size:12px}
td.num{color:#5A6478;white-space:nowrap;font-variant-numeric:tabular-nums}
td.op{white-space:nowrap}
td.op a{margin-left:12px;font-size:13px}
.empty{padding:36px;text-align:center;color:#98A2B3;font-size:14px}
.crumb{padding:10px 16px;border-bottom:1px solid #EDEFF4;font-size:13px;
      color:#5A6478;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.crumb a{color:#2F6FD0;text-decoration:none}
.crumb a:hover{text-decoration:underline}
.crumb .sep{color:#C3CEDD;margin:0 4px}
.crumb a.back{margin-right:14px;color:#5A6478}
tr.dir td .ico{margin-right:8px}
tr.dir td a b{font-weight:600}
tr.dir:hover td{background:#F2F7FF}
.drop{margin:20px;border:2px dashed #B9C7DD;border-radius:10px;
      padding:44px 20px;text-align:center;color:#5A6478;cursor:pointer;
      transition:all .15s;background:#FAFBFE}
.drop:hover,.drop.on{border-color:#5B8DEF;background:#F2F7FF;color:#2F6FD0}
.drop .big{font-size:34px;margin-bottom:10px}
.drop b{color:#2F6FD0}
.item{display:flex;align-items:center;gap:12px;padding:10px 20px;
      border-bottom:1px solid #EDEFF4;flex-wrap:wrap}
.item:last-child{border-bottom:none}
.item .nm{flex:1;min-width:160px;font-size:14px;word-break:break-all}
.item .sz{color:#7C8DA6;font-size:12px;white-space:nowrap}
.item .st{font-size:12px;color:#7C8DA6;white-space:nowrap;width:64px;
          text-align:right}
.pbar{width:130px;height:7px;background:#EDF1F8;border-radius:4px;
      overflow:hidden;flex:none}
.pbar i{display:block;height:100%;width:0;background:#5B8DEF;
        border-radius:4px;transition:width .15s}
.item.ok .pbar i{background:#2E9E5B}
.item.err .st{color:#D64545}
.foot{margin-top:18px;text-align:center;color:#98A2B3;font-size:12px;
      line-height:1.8}
@media(max-width:560px){th.h-time,td.h-time,th.h-size{display:none}
  td.op a.first{margin-left:0}.hero{padding:16px}}
"""

_PAGE_HEAD = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>""" + _PAGE_CSS + """</style>
</head>
<body>
<div class="wrap">
<div class="hero">
  <div class="badge">&#128228;</div>
  <div>
    <h1>局域网文件互传</h1>
    <p>__SUBTITLE__</p>
  </div>
  <div class="spacer"></div>
  __NAV__
</div>
"""

_PAGE_FOOT = """<div class="foot">由 HttpTools &#183; 局域网文件互传 提供
<br>文件保存在共享目录，请勿传输敏感资料</div>
</div>
</body>
</html>
"""

_LIST_JS = """
<script>
var inp=document.getElementById('kw');
if(inp){inp.addEventListener('input',function(){
  var v=inp.value.toLowerCase(),n=0;
  document.querySelectorAll('tr[data-name]').forEach(function(tr){
    var hit=tr.getAttribute('data-name').indexOf(v)>=0;
    tr.style.display=hit?'':'none';if(hit)n++;});
  document.getElementById('cnt').textContent=n;});}
</script>
"""


def _file_icon(name):
    ext = os.path.splitext(name)[1].lower()
    for group, ch in ((".png .jpg .jpeg .gif .webp .bmp .svg .ico", "&#128444;"),
                      (".mp4 .webm .m4v .mp3 .wav .ogg .m4a", "&#127925;"),
                      (".pdf", "&#128213;"),
                      (".zip .rar .7z .tar .gz .apk", "&#128230;"),
                      (".py .js .mjs .json .xml .html .htm .css .md .csv "
                       ".txt .log .c .cpp .java .cs .go", "&#128220;"),
                      (".doc .docx .xls .xlsx .ppt .pptx .wps", "&#128196;")):
        if ext in group.split():
            return ch
    return "&#128196;"


def _safe_rel(rel):
    """把 URL 里的相对路径规范成 posix 形式；不合法返回 None。

    空串 = 根目录；逐段拒绝 `..` / `.` / 空段 / NUL，杜绝目录穿越。
    """
    rel = (rel or "").replace("\\", "/").strip("/")
    if not rel:
        return ""
    for part in rel.split("/"):
        if part in ("", ".", "..") or "\x00" in part:
            return None
    return rel


def _join_rel(rel, name):
    return (rel + "/" + name) if rel else name


def _breadcrumb(rel):
    """根目录 / a / b 的面包屑（每级可点）。"""
    parts = rel.split("/") if rel else []
    crumbs = ['<a href="/">&#127968; 根目录</a>']
    for i, p in enumerate(parts):
        sub = "/".join(parts[:i + 1])
        crumbs.append('<a href="/?p=%s">%s</a>'
                      % (quote(sub), html.escape(p)))
    return '<span class="sep">/</span>'.join(crumbs)


def _list_page(root, rel=""):
    """文件列表页：当前目录（rel）下的文件夹 + 文件，文件夹可点进去。"""
    cur = Path(root) / rel if rel else Path(root)
    try:
        entries = list(os.scandir(cur))
    except OSError:
        entries = []
    dirs, files = [], []
    for e in entries:
        if e.name.startswith(".") or e.name.endswith(".httpart"):
            continue
        try:
            if e.is_dir():
                dirs.append(e)
            elif e.is_file():
                files.append(e)
        except OSError:
            continue
    dirs.sort(key=lambda e: e.name.casefold())
    files.sort(key=lambda e: e.name.casefold())

    rows = []
    for e in dirs:
        #  scandir 之后文件可能已被别人删掉：stat 失败就跳过这一行，
        #  别让整个目录页 500
        try:
            st = e.stat()
        except OSError:
            continue
        sub = _join_rel(rel, e.name)
        href = "/?p=" + quote(sub)
        mtime = datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M")
        rows.append(
            '<tr class="dir" data-name="%s">'
            '<td><span class="ico">&#128193;</span>'
            '<a href="%s"><b>%s</b></a></td>'
            '<td class="num h-size">文件夹</td>'
            '<td class="num h-time">%s</td>'
            '<td class="op"><a class="first" href="%s">进入</a></td>'
            '</tr>' % (html.escape(e.name.lower()), href, html.escape(e.name),
                       mtime, href))
    for e in files:
        try:
            st = e.stat()
        except OSError:
            continue
        rel_file = _join_rel(rel, e.name)
        url = "/files/" + quote(rel_file)
        inline = os.path.splitext(e.name)[1].lower() in INLINE_EXTS
        open_link = ('<a class="first" href="%s">打开</a>' % url) if inline else ""
        mtime = datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M")
        rows.append(
            '<tr data-name="%s">'
            '<td><span class="ico">%s</span><a href="%s">%s</a></td>'
            '<td class="num h-size">%s</td>'
            '<td class="num h-time">%s</td>'
            '<td class="op">%s<a href="%s?dl=1">下载</a></td>'
            '</tr>' % (html.escape(e.name.lower()), _file_icon(e.name), url,
                       html.escape(e.name), human_size(st.st_size),
                       mtime, open_link, url))

    nav_back = ('<a class="back" href="%s">&#8592; 返回上一级</a>'
                % ("/" if not rel else "/?p=" + quote(
                    rel.rsplit("/", 1)[0] if "/" in rel else "")))
    count = len(rows)
    body = (
        '<div class="card">'
        '<div class="crumb">%s%s</div>'
        '<div class="bar">'
        '<input id="kw" type="search" placeholder="输入名称过滤…" '
        'autocomplete="off">'
        '<span class="count">共 <b id="cnt">%d</b> 项</span>'
        '</div>' % (nav_back if rel else "", _breadcrumb(rel), count))
    if rows:
        body += ('<table><tr><th>名称</th><th class="h-size">大小</th>'
                 '<th class="h-time h-size">修改时间</th><th>操作</th></tr>'
                 + "".join(rows) + '</table>')
    else:
        body += ('<div class="empty">这个文件夹里还没有东西<br>'
                 '去<a href="/upload" style="color:#2F6FD0">上传页</a>'
                 '传一个吧</div>')
    body += '</div>'
    where = "根目录" if not rel else rel
    return (_PAGE_HEAD.replace("__TITLE__", "文件列表 - 局域网文件互传")
            .replace("__SUBTITLE__", "正在浏览：%s" % html.escape(where))
            .replace("__NAV__",
                     '<a class="btn" href="/upload">&#8613; 上传文件</a>')
            + body + _LIST_JS + _PAGE_FOOT)


def _upload_page():
    """上传页：选文件/拖文件，逐个上传，XHR 实时进度条。"""
    body = """
<div class="card">
  <div class="drop" id="drop">
    <div class="big">&#128228;</div>
    点击选择文件，或把文件拖到这里<br>
    <b>支持多选</b>，文件将上传到共享根目录
  </div>
  <input type="file" id="pick" multiple style="display:none">
  <div id="list"></div>
</div>
<div class="foot">上传完成后在<a href="/" style="color:#2F6FD0">文件列表</a>里就能看到</div>
<script>
var drop=document.getElementById('drop'),pick=document.getElementById('pick'),
    list=document.getElementById('list'),busy=false,queue=[];
drop.addEventListener('click',function(){pick.click();});
pick.addEventListener('change',function(){add(pick.files);pick.value='';});
['dragover','dragenter'].forEach(function(ev){
  drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.add('on');});});
['dragleave','drop'].forEach(function(ev){
  drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.remove('on');});});
drop.addEventListener('drop',function(e){add(e.dataTransfer.files);});
function add(fl){for(var i=0;i<fl.length;i++)queue.push(fl[i]);next();}
function next(){
  if(busy||!queue.length)return;busy=true;
  var f=queue.shift();
  var it=document.createElement('div');it.className='item';
  it.innerHTML='<div class="nm">'+esc(f.name)+
    '<div class="sz">'+fmt(f.size)+'</div></div>'+
    '<div class="pbar"><i></i></div><div class="st">0%</div>';
  list.appendChild(it);
  var bar=it.querySelector('.pbar i'),st=it.querySelector('.st');
  var fd=new FormData();fd.append('file',f,f.name);
  var xhr=new XMLHttpRequest();xhr.open('POST','/upload');
  xhr.upload.onprogress=function(e){
    if(e.lengthComputable){var p=Math.round(e.loaded/e.total*100);
      bar.style.width=p+'%';st.textContent=p+'%';}};
  xhr.onload=function(){
    busy=false;
    if(xhr.status===200){
      bar.style.width='100%';st.textContent='完成';
      it.classList.add('ok');
      try{var r=JSON.parse(xhr.responseText);
        if(r.saved&&r.saved.length&&r.saved[0].name!==f.name)
          st.textContent='完成: '+r.saved[0].name;}catch(e){}}
    else{it.classList.add('err');
      st.textContent=xhr.status===507?'空间不足':'失败';}
    next();};
  xhr.onerror=function(){busy=false;it.classList.add('err');
    st.textContent='失败';next();};
  xhr.send(fd);}
function esc(s){return s.replace(/[&<>"]/g,function(c){
  return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function fmt(n){if(n<1024)return n+' B';if(n<1048576)return (n/1024).toFixed(1)+' KB';
  if(n<1073741824)return (n/1048576).toFixed(1)+' MB';return (n/1073741824).toFixed(2)+' GB';}
</script>
"""
    return (_PAGE_HEAD.replace("__TITLE__", "上传文件 - 局域网文件互传")
            .replace("__SUBTITLE__", "选择文件即可上传到共享根目录，支持多选与拖放")
            .replace("__NAV__",
                     '<a class="btn ghost" href="/">&#8612; 文件列表</a>')
            + body + _PAGE_FOOT)


# ================================================================ 解析器

class _MultipartError(Exception):
    """multipart 数据不完整 / 不合法。"""


class _MultipartParser:
    """流式 multipart/form-data 解析器：文件边收边落盘。

    只认 `name="file"` 的文件段（其它普通字段读掉丢弃）。边界匹配用
    `\\r\\n--boundary`，缓冲区永远保留 len(边界)-1 字节，防止边界恰好
    跨在两次 read 之间被截断。
    """

    def __init__(self, rfile, boundary, root, server, content_length=0):
        self._rfile = rfile
        self._delim = b"--" + boundary.encode("utf-8", "surrogateescape")
        self._buf = b""
        self._server = server
        self._root = root
        # ⚠️ rfile 是 BufferedReader：read(n) 会**等满 n 字节或 EOF**。
        # 客户端不会关写端，所以必须按 Content-Length 精确限量读，
        # 否则最后一块永远凑不满 64KB，整个上传卡死（实测）。
        self._remaining = int(content_length)
        self.saved = []                 # [(显示名, 实际落盘名, 字节数)]

    # ---- 基础读取 ----

    def _fill(self, n=_CHUNK):
        """再读一块进缓冲区；流结束返回 False。"""
        n = min(n, self._remaining)
        if n <= 0:
            return False
        chunk = self._rfile.read(n)
        if not chunk:
            return False
        self._remaining -= len(chunk)
        self._buf += chunk
        return True

    def _readline(self, limit=16384):
        """取一行（不含行尾换行）。只用于头字段，不会碰文件体。"""
        while True:
            i = self._buf.find(b"\n")
            if i >= 0:
                line, self._buf = self._buf[:i], self._buf[i + 1:]
                return line.rstrip(b"\r")
            if len(self._buf) > limit:
                raise _MultipartError("头部行过长")
            if not self._fill(8192):
                line, self._buf = self._buf, b""
                return line.rstrip(b"\r")

    def _read_headers(self):
        heads = {}
        while True:
            line = self._readline()
            if not line:
                break                   # 空行 = 头结束
            if b":" not in line:
                continue
            k, _, v = line.partition(b":")
            try:
                heads[k.strip().lower().decode("latin-1")] = \
                    v.strip().decode("utf-8", "replace")
            except Exception:
                continue
        return heads

    # ---- 主流程 ----

    def parse(self):
        # 1. 找第一个边界
        while self._buf.find(self._delim) < 0:
            if len(self._buf) > _CHUNK:
                raise _MultipartError("找不到 multipart 边界")
            if not self._fill():
                raise _MultipartError("请求数据不完整")
        self._buf = self._buf[self._buf.find(self._delim) +
                              len(self._delim):]
        # 2. 逐段处理
        while True:
            while len(self._buf) < 2 and self._fill(4096):
                pass
            if self._buf.startswith(b"--"):
                break                   # 结束边界
            if self._buf.startswith(b"\r\n"):
                self._buf = self._buf[2:]
            elif self._buf.startswith(b"\n"):
                self._buf = self._buf[1:]
            heads = self._read_headers()
            disp = heads.get("content-disposition", "")
            filename = _disp_param(disp, "filename")
            if filename:
                self._save_part(filename)
            else:
                self._drop_part()       # 普通表单字段，读掉
        return self.saved

    def _save_part(self, filename):
        target = unique_path(self._root, filename)
        tmp = target.with_name(target.name + ".httpart")
        seg = b"\r\n" + self._delim
        keep = len(seg) - 1
        written = 0
        try:
            try:
                with open(tmp, "wb") as f:
                    while True:
                        i = self._buf.find(seg)
                        if i >= 0:
                            f.write(self._buf[:i])
                            written += i
                            self._buf = self._buf[i + len(seg):]
                            break
                        if len(self._buf) > keep:
                            f.write(self._buf[:-keep])
                            written += len(self._buf) - keep
                            self._buf = self._buf[-keep:]
                        if not self._fill():
                            raise _MultipartError("文件数据被截断")
                        if self._server is not None and self._server.stopping:
                            raise _MultipartError("服务已停止")
                # os.rename 在 Windows 上目标已存在时原子失败
                # （os.replace 会静默覆盖）——两个并发上传同名文件时，
                # 后到者重新挑名重试，不会覆盖先到者的文件
                try:
                    os.rename(tmp, target)
                except FileExistsError:
                    for _ in range(3):
                        target = unique_path(self._root, filename)
                        try:
                            os.rename(tmp, target)
                            break
                        except FileExistsError:
                            continue
                    else:
                        raise OSError("无法为上传文件找到不重名的落点")
            except OSError as exc:
                # 转成 _MultipartError，前端才能拿到明确错误文字
                raise _MultipartError(
                    "无法保存文件 %s：%s" % (target.name, exc)) from exc
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        self.saved.append((os.path.basename(filename), target.name, written))

    def _drop_part(self):
        seg = b"\r\n" + self._delim
        keep = len(seg) - 1
        while True:
            i = self._buf.find(seg)
            if i >= 0:
                self._buf = self._buf[i + len(seg):]
                return
            if len(self._buf) > keep:
                self._buf = self._buf[-keep:]
            if not self._fill():
                raise _MultipartError("表单数据不完整")


def _disp_param(disp, key):
    """从 Content-Disposition 里取 filename= / name= 参数（RFC6266）。"""
    m = re.search(r'%s\*=(?:utf-8|UTF-8)\'\'([^;]+)' % key, disp)
    if m:
        from urllib.parse import unquote
        return unquote(m.group(1))
    m = re.search(r'%s="([^"]*)"' % key, disp) or \
        re.search(r"%s=([^;\s]+)" % key, disp)
    return m.group(1) if m else None


# ================================================================ 服务

class PortInUseError(OSError):
    """端口已被别的程序占用（或另一个「局域网文件互传」正在跑）。

    继承 OSError 并带 EADDRINUSE，调用方既可以 `except OSError` 兜住，
    也能单独认出来给用户更准确的提示。
    """

    def __init__(self, port):
        self.port = int(port)
        super().__init__(errno.EADDRINUSE,
                         "端口 %d 已被占用" % self.port)


def probe_port(port, host="0.0.0.0"):
    """这个端口现在能不能绑上（True = 空闲）。

    ⚠️ Windows 上必须带 SO_EXCLUSIVEADDRUSE 探测：默认的 SO_REUSEADDR
    允许**抢占绑定**别人已经监听的端口（实测两个 socket 都能 bind 成功，
    连接只落到其中一个）——不带独占标志的探测会误报「空闲」。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if excl is not None:
            try:
                s.setsockopt(socket.SOL_SOCKET, excl, 1)
            except OSError:
                pass
        s.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def find_free_port(start=8000, limit=50):
    """从 start 往后找一个空闲端口，找不到返回 None（给占用提示用）。"""
    start = max(1, int(start))
    for p in range(start, min(65536, start + limit)):
        if probe_port(p):
            return p
    return None


def _is_addr_in_use(exc):
    """这个 OSError 是不是「端口被占用」。

    Windows 报 WSAEADDRINUSE=10048（errno/winerror 都是 10048），
    POSIX 报 EADDRINUSE=98/48；有的环境只在 str 里留一句中文/英文描述，
    所以文案也兜一层。
    """
    if getattr(exc, "errno", None) == errno.EADDRINUSE:
        return True
    if getattr(exc, "winerror", None) == 10048:
        return True
    text = str(exc).lower()
    return ("10048" in text or "address already in use" in text
            or "只允许使用一次" in str(exc))


class _ShareServer(ThreadingHTTPServer):
    daemon_threads = True
    # ⚠️ Windows 的 SO_REUSEADDR 是「抢占式」的：允许第二个进程绑同一个
    # 端口，两个都 bind 成功、连接却只落到其中一个 —— 端口占用检测会
    # 彻底失效。所以 Windows 上关掉它，让 bind 老实报 10048。
    # Linux 上保留（只影响 TIME_WAIT 复用，不会抢正在监听的端口），
    # 否则刚停服务马上重启会偶发「地址已在使用」。
    allow_reuse_address = os.name != "nt"

    def __init__(self, addr, handler, root, on_event=None):
        super().__init__(addr, handler)
        self.root = root
        self.on_event = on_event
        self.stopping = False
        self._conns = set()
        self._lock = threading.Lock()

    def tell(self, text):
        """工作线程 -> 界面（on_event 在非 Qt 线程里调，只传字符串）。"""
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:
                pass

    def track(self, conn):
        with self._lock:
            self._conns.add(conn)

    def untrack(self, conn):
        with self._lock:
            self._conns.discard(conn)

    def kill_connections(self):
        """停服务时把在传的连接掐断，别让用户干等大文件传完。"""
        with self._lock:
            conns = list(self._conns)
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "HttpToolsLAN/1.0"

    # 静默默认日志（界面里有自己的动态记录）
    def log_message(self, fmt, *args):
        pass

    def setup(self):
        super().setup()
        self.server.track(self.connection)

    def finish(self):
        super().finish()
        self.server.untrack(self.connection)

    # ---- 应答工具 ----

    def _send(self, code, body, ctype="text/html; charset=utf-8",
              extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    # ---- 路由 ----

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        rel = _safe_rel((parse_qs(parsed.query).get("p") or [""])[0])
        if path in ("/", "/index.html"):
            if rel is None:
                self._send(400, _plain("路径不合法"))
                return
            if not (Path(self.server.root) / rel).is_dir():
                self._send(404, _plain("文件夹不存在或已移走"))
                return
            self._send(200, _list_page(self.server.root, rel))
        elif path == "/upload":
            self._send(200, _upload_page())
        elif path.startswith("/files/"):
            self._serve_file(path[len("/files/"):])
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send(404, _plain("页面不存在（404）"))

    def do_HEAD(self):
        path = urlparse(self.path).path
        if path.startswith("/files/"):
            self._serve_file(path[len("/files/"):], head_only=True)
        else:
            self._send(200, b"")

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/upload":
            self._send(404, _plain("页面不存在（404）"))
            return
        self._recv_upload()

    # ---- 文件下载 / 预览 ----

    def _serve_file(self, quoted, head_only=False):
        rel = _safe_rel(unquote(quoted))
        if not rel:
            self._send(400, _plain("非法的文件名"))
            return
        root = Path(self.server.root).resolve()
        fp = root / rel
        try:
            fp = fp.resolve()
            if not str(fp).startswith(str(root) + os.sep):
                raise OSError
            if not fp.is_file():
                raise FileNotFoundError
        except OSError:
            self._send(404, _plain("文件不存在或已移走"))
            return
        # ?dl=1 强制下载；否则浏览器认识的类型直接预览。
        # 用 parse_qs 精确解析参数（子串判断会误伤 ?dl=10 / ?xdl=1）
        force_dl = "1" in parse_qs(urlparse(self.path).query).get("dl", [])
        inline = (not force_dl
                  and fp.suffix.lower() in INLINE_EXTS)
        size = fp.stat().st_size
        ctype = _guess_mime(fp.name)
        disp_type = "inline" if inline else "attachment"
        quoted_name = quote(fp.name)
        try:
            ascii_name = fp.name.encode("ascii").decode()
        except UnicodeEncodeError:
            ascii_name = "download" + fp.suffix
        disp = ('%s; filename="%s"; filename*=UTF-8\'\'%s'
                % (disp_type, ascii_name, quoted_name))

        rng = self._parse_range(size)
        if rng == "invalid":
            self._send(416, _plain("Range 不合法"),
                       extra={"Content-Range": "bytes */%d" % size})
            return
        try:
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", ctype)
            if rng:
                start, end = rng
                self.send_header("Content-Range",
                                 "bytes %d-%d/%d" % (start, end, size))
                length = end - start + 1
            else:
                start, length = 0, size
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Disposition", disp)
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            if head_only:
                self.server.tell("↓ %s 查看 %s"
                                 % (self._client_str(), fp.name))
                return
            self._pump(fp, start, length)
            if not rng:
                self.server.tell("↓ %s %s（%s）"
                                 % (self._client_str(), fp.name,
                                    human_size(size)))
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _parse_range(self, size):
        """解析 Range 头；无/不可解析返回 None，格式错返回 'invalid'。"""
        raw = self.headers.get("Range")
        if not raw:
            return None
        m = re.match(r"bytes=(\d*)-(\d*)$", raw.strip())
        if not m:
            return "invalid"
        a, b = m.group(1), m.group(2)
        if a == "" and b == "":
            return None
        if size == 0:
            # 0 字节文件无法提供任何有效 Range，统一回 416；
            # 否则会出现 206 + Content-Length: 1 却发不出字节的矛盾
            return "invalid"
        if a == "":                          # bytes=-N 末尾 N 字节
            n = int(b)
            if n <= 0:
                return "invalid"
            start = max(0, size - n)
            end = size - 1
        else:
            start = int(a)
            end = int(b) if b else size - 1
            if start >= size:
                return "invalid"
            end = min(end, size - 1)
            if end < start:
                return "invalid"
        return (start, end)

    def _pump(self, fp, start, length):
        """把文件从 start 起送 length 字节（64KB 一块，边送边看停止位）。"""
        remaining = length
        with open(fp, "rb") as f:
            f.seek(start)
            while remaining > 0:
                if self.server.stopping:
                    raise ConnectionResetError
                chunk = f.read(min(_CHUNK, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    # ---- 上传 ----

    def _recv_upload(self):
        total = self.headers.get("Content-Length")
        try:
            total = int(total)
        except (TypeError, ValueError):
            total = 0
        if total <= 0:
            self._send_json({"ok": False, "error": "缺少请求数据"}, 400)
            return
        try:
            free = disk_usage(self.server.root).free
        except OSError:
            free = None
        if free is not None and total > free - _DISK_MARGIN:
            # 剩余空间装不下（留 256MB 边际），别把共享盘写满
            self._send_json(
                {"ok": False,
                 "error": "磁盘剩余空间不足（需 %.1f GB，剩 %.1f GB）"
                          % (total / 1073741824, free / 1073741824)},
                507)
            return                          # 不读体，直接断（Connection: close）
        ctype = self.headers.get("Content-Type", "")
        m = re.search(r'boundary="?([^";]+)"?', ctype)
        if "multipart/form-data" not in ctype.lower() or not m:
            self._send_json({"ok": False, "error": "请通过上传页提交"}, 400)
            return
        parser = _MultipartParser(self.rfile, m.group(1),
                                  self.server.root, self.server,
                                  content_length=total)
        try:
            saved = parser.parse()
        except _MultipartError as e:
            self._send_json({"ok": False, "error": str(e)}, 400)
            return
        if not saved:
            self._send_json({"ok": False, "error": "没有收到文件"}, 400)
            return
        for _orig, final, size in saved:
            self.server.tell("↑ %s 上传 %s（%s）"
                             % (self._client_str(), final, human_size(size)))
        self._send_json({"ok": True,
                         "saved": [{"name": s[1], "size": s[2]}
                                   for s in saved]})

    def _client_str(self):
        ip = self.client_address[0]
        return "手机/设备(%s)" % ip if ip else "未知设备"


def _plain(text):
    return ('<!doctype html><meta charset="utf-8">'
            '<body style="font-family:sans-serif;background:#F0F3F8;'
            'display:flex;align-items:center;justify-content:center;'
            'min-height:100vh"><div style="color:#5A6478">%s</div>' % text)


# ================================================================ 控制器

class LanShare:
    """给界面的启停句柄。start 失败抛 PortInUseError / OSError，stop 任意线程可调。"""

    def __init__(self, root, port, on_event=None):
        self.root = str(root)
        self.port = int(port)
        self.on_event = on_event
        self._server = None
        self._thread = None

    @property
    def running(self):
        return self._server is not None

    def start(self):
        if self.running:
            return
        # 先显式探一次：Windows 上不加独占标志的绑定会「抢占」别人的端口，
        # 表面启动成功、实际收不到连接，必须提前拦下来给用户明确提示
        if not probe_port(self.port):
            raise PortInUseError(self.port)
        try:
            srv = _ShareServer(("0.0.0.0", self.port), _Handler,
                               self.root, self.on_event)
        except OSError as e:
            if _is_addr_in_use(e):
                raise PortInUseError(self.port) from e
            raise
        try:
            t = threading.Thread(target=srv.serve_forever,
                                 kwargs={"poll_interval": 0.2},
                                 name="LanShareHTTP", daemon=True)
            t.start()
        except OSError:
            srv.server_close()
            raise
        self._server = srv
        self._thread = t
        if self.on_event:
            try:
                self.on_event("服务已启动：0.0.0.0:%d，根目录 %s"
                              % (self.port, self.root))
            except Exception:
                pass

    def stop(self):
        srv = self._server
        if srv is None:
            return
        self._server = None
        srv.stopping = True
        srv.kill_connections()
        try:
            srv.shutdown()                  # 停 serve_forever 循环
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass
        if self.on_event:
            try:
                self.on_event("服务已停止")
            except Exception:
                pass
