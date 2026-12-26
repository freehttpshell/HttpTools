# !/usr/bin/env python3
# -*- coding:utf-8 -*-
"""JWT 生成与解析工具窗口。

三个 Tab：生成 JWT / 解析 JWT / RSA 密钥对（生成放第一个，最常用的流程在前）。

设计要点：
- 「仅解码查看」和「解码并验签」是两件事：前者不碰密钥，伪造签名也照样
  展示内容，并明确提示「解码≠合法」；后者才做签名校验。
- HS 用标准库 hmac+hashlib；RS 用项目已有的 cryptography（requirements
  里本来就有，不新增依赖）。不引入 PyJWT —— 这个工具要让人看见
  base64url / 签名到底是怎么拼出来的，包一层库反而看不清。
- 时间字段（iat / exp / nbf）换算成北京时间额外展示，不篡改原始 JSON。
"""
import base64
import datetime
import hashlib
import hmac
import json
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QPlainTextEdit, QPushButton, QLabel, QGroupBox, QComboBox, QTabWidget
)

from views.tool_json_window import JsonHighlighter

# ===================== 可自行修改的配置 =====================

COPY_TIP_TEXT = "已复制"
COPY_TIP_MS = 1200

# 支持的算法。HS = 对称密钥，RS = RSA 非对称
ALGORITHMS = ("HS256", "HS384", "HS512", "RS256", "RS384", "RS512")
HASHES = {"256": hashlib.sha256, "384": hashlib.sha384, "512": hashlib.sha512}

# JWT 规范里的 Base64URL：去掉 = padding，+ / 换成 - _
URLSAFE_B64 = str.maketrans("+/", "-_")

# 时间戳类 claim：自动换算成北京时间展示
TIME_CLAIMS = ("iat", "exp", "nbf")

# 生成页 Payload 的默认有效期（秒）
DEFAULT_EXPIRES_IN = 3600

# ============================================================


class JwtError(Exception):
    """JWT 格式 / 密钥 / 算法错误，统一往外抛，UI 层翻成友好提示。"""


# ------------------------------------------------------------ Base64URL

def b64url_encode(data):
    """bytes -> Base64URL 字符串（无 padding）。"""
    return base64.b64encode(data).decode("ascii").rstrip("=").translate(URLSAFE_B64)


def b64url_decode(text):
    """Base64URL 字符串 -> bytes；自动补 padding，兼容带 = 的输入。"""
    if not isinstance(text, str) or not text:
        raise JwtError("Base64URL 内容为空")
    s = text.strip().translate(str.maketrans("-_", "+/"))
    s = s.rstrip("=")
    s += "=" * (-len(s) % 4)
    try:
        return base64.b64decode(s, validate=True)
    except Exception as exc:
        raise JwtError("Base64URL 解码失败：%s" % exc)


# ------------------------------------------------------------ 解析 / 验签

def split_token(token):
    """拆成三段 base64url 字符串；JWT 必须是点分隔的三段。"""
    if not isinstance(token, str) or not token.strip():
        raise JwtError("JWT 字符串为空")
    parts = token.strip().split(".")
    if len(parts) != 3 or not all(parts):
        raise JwtError("JWT 格式不对：应为三段以英文点号分隔的字符串")
    return parts[0], parts[1], parts[2]


def _json_part(text, name):
    raw = b64url_decode(text)
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise JwtError("%s 不是合法 JSON：%s" % (name, exc))
    if not isinstance(obj, dict):
        raise JwtError("%s 必须是 JSON 对象" % name)
    return obj


def decode_token(token):
    """仅解码，不验签。返回 (header, payload, signing_input, signature)。

    ⚠️ 这里刻意不校验签名：伪造签名的数据照样能拆开看内容，这正是
    「仅解码查看」的能力边界，UI 上必须明确提示用户。
    """
    h, p, s = split_token(token)
    header = _json_part(h, "Header")
    payload = _json_part(p, "Payload")
    signature = b64url_decode(s)
    return header, payload, ("%s.%s" % (h, p)).encode("ascii"), signature


def _check_alg(alg, kind):
    if alg not in ALGORITHMS:
        raise JwtError("不支持的算法：%s" % alg)
    if kind == "HS" and not alg.startswith("HS"):
        raise JwtError("算法不匹配：%s 需要 PEM 公钥，不是明文密钥" % alg)
    if kind == "RS" and not alg.startswith("RS"):
        raise JwtError("算法不匹配：%s 需要明文密钥，不是 PEM 公钥" % alg)


def _load_hs_key(secret):
    if not isinstance(secret, str) or not secret:
        raise JwtError("HS 算法需要提供密钥（secret）")
    return secret.encode("utf-8")


def _load_pem_key(pem, public):
    """PEM 文本 -> cryptography key 对象；格式错误翻成友好提示。"""
    from cryptography.hazmat.primitives import serialization

    if not isinstance(pem, str) or not pem.strip():
        raise JwtError("缺少 PEM 密钥内容")
    try:
        data = pem.encode("utf-8")
        if public:
            return serialization.load_pem_public_key(data)
        return serialization.load_pem_private_key(data, password=None)
    except (ValueError, TypeError) as exc:
        raise JwtError("%s格式错误：%s" % ("公钥" if public else "私钥", exc))


def sign_hs(signing_input, secret, alg):
    """HS256/384/512 签名，返回原始签名字节。"""
    _check_alg(alg, "HS")
    return hmac.new(_load_hs_key(secret), signing_input, HASHES[alg[-3:]]).digest()


def sign_rs(signing_input, private_pem, alg):
    """RS256/384/512 签名，返回原始签名字节。"""
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    _check_alg(alg, "RS")
    key = _load_pem_key(private_pem, public=False)
    # PEM 能加载成功不代表是 RSA：EC/Ed25519 私钥也会被 load 成功，
    # 传 PKCS1v15 padding 时才抛 TypeError（不在任何捕获范围内）
    if not isinstance(key, rsa.RSAPrivateKey):
        raise JwtError("需要 RSA 私钥（BEGIN PRIVATE KEY 的 RSA 内容），"
                       "这不是 RSA 密钥")
    hasher = {"RS256": hashes_sha256(), "RS384": hashes_sha384(),
              "RS512": hashes_sha512()}[alg]
    return key.sign(signing_input, padding.PKCS1v15(), hasher)


def verify_hs(signing_input, signature, secret, alg):
    """HS 验签；返回 True/False，密钥或算法错误抛 JwtError。"""
    expected = sign_hs(signing_input, secret, alg)
    return hmac.compare_digest(expected, signature)


def load_verify_key(pem):
    """验签密钥：优先当公钥读；用户误粘私钥时自动提取公钥。

    返回 (key, used_private)：used_private=True 表示输入其实是私钥，
    已自动换成对应公钥，UI 层据此给出「你粘的是私钥」提示。

    用户反馈过「RS384 生成密钥后验签提示不匹配」——排查发现标准流程没问题，
    但把「私钥 PEM」误粘到验签框会报「公钥格式错误」，很容易被当成算法不匹配。
    这里做容错：私钥也能验签（用它自带的公钥），少踩这个坑。
    """
    from cryptography.hazmat.primitives import serialization

    if not isinstance(pem, str) or not pem.strip():
        raise JwtError("验签需要「公钥 PEM」，输入为空")
    data = pem.encode("utf-8")
    try:
        return serialization.load_pem_public_key(data), False
    except (ValueError, TypeError):
        pass
    try:
        private = serialization.load_pem_private_key(data, password=None)
        return private.public_key(), True
    except (ValueError, TypeError):
        raise JwtError("公钥格式错误：请粘贴「公钥 PEM」（BEGIN PUBLIC KEY），"
                       "不是私钥或普通文本")


def verify_rs(signing_input, signature, public_pem, alg):
    """RS 验签；签名不对返回 False，PEM 错误抛 JwtError。

    兼容用户误把私钥粘到验签框：内部自动提取公钥，验签照常进行。
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    _check_alg(alg, "RS")
    key, _used_private = load_verify_key(public_pem)
    # EC/Ed25519 等公钥也能加载成功，但 verify 带 PKCS1v15 padding 会
    # 抛 TypeError——提前拦截并给成可理解的提示，不让异常漏到槽外
    if not isinstance(key, rsa.RSAPublicKey):
        raise JwtError("需要 RSA 公钥（BEGIN PUBLIC KEY 的 RSA 内容），"
                       "这不是 RSA 密钥")
    hasher = {"RS256": hashes_sha256(), "RS384": hashes_sha384(),
              "RS512": hashes_sha512()}[alg]
    try:
        key.verify(signature, signing_input, padding.PKCS1v15(), hasher)
        return True
    except InvalidSignature:
        return False


# cryptography 的哈希类延迟 import，避免没有装依赖时连「仅解码」都用不了
def hashes_sha256():
    from cryptography.hazmat.primitives import hashes
    return hashes.SHA256()


def hashes_sha384():
    from cryptography.hazmat.primitives import hashes
    return hashes.SHA384()


def hashes_sha512():
    from cryptography.hazmat.primitives import hashes
    return hashes.SHA512()


def generate_rsa_keypair(key_size=2048):
    """生成 PEM 格式的 RSA 私钥 / 公钥对。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption()).decode("ascii")
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
    return private_pem, public_pem


# ------------------------------------------------------------ 时间 / 展示

def beijing_time(ts):
    """时间戳 -> 北京时间字符串；非数字返回 None。"""
    try:
        value = float(ts)
    except (TypeError, ValueError):
        return None
    tz = datetime.timezone(datetime.timedelta(hours=8))
    try:
        return datetime.datetime.fromtimestamp(value, tz).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return None


def describe_claims(payload):
    """给 iat/exp/nbf 生成「原值 -> 北京时间」说明行与过期状态。

    返回 (lines, expired)：lines 是可直接显示的文本行列表。
    """
    lines, expired = [], False
    now = time.time()
    for key in TIME_CLAIMS:
        if key not in payload:
            continue
        readable = beijing_time(payload[key])
        lines.append("%-4s  %-12s → %s（北京时间）" %
                     (key, str(payload[key]), readable or "时间值无法识别"))
    if "exp" in payload:
        try:
            expired = float(payload["exp"]) < now
        except (TypeError, ValueError):
            expired = False
    return lines, expired


def combined_info(header, payload, signature, alg, verify_text, expired):
    """把 Header / Payload / 签名 / 时间声明集成到一个对象，方便一次看全。

    Payload 里的原始 claim 值原样保留；时间声明额外给出北京时间与 exp 状态。
    """
    times = {}
    for key in TIME_CLAIMS:
        if key not in payload:
            continue
        item = {"原值": payload[key]}
        readable = beijing_time(payload[key])
        if readable is not None:
            item["北京时间"] = readable
        if key == "exp":
            item["状态"] = "已过期" if expired else "有效"
        times[key] = item
    info = {
        "Header": header,
        "Payload": payload,
        "签名信息": {
            "算法": alg or "（未声明）",
            "验签状态": verify_text,
            "签名长度(字节)": len(signature),
            "签名(Base64URL)": b64url_encode(signature),
        },
    }
    if times:
        info["时间声明"] = times
    return info


def pretty_json(obj):
    """JSON 美化输出：保留中文，不压缩成一行。"""
    return json.dumps(obj, ensure_ascii=False, indent=2)


def build_token(header, payload, secret_or_key, alg):
    """按 Header + Payload + 密钥生成完整 JWT 字符串（纯函数，便于测试）。"""
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise JwtError("Header / Payload 必须是 JSON 对象")
    header = dict(header)
    header["alg"] = alg                      # 以算法下拉为准，避免两者打架
    h = b64url_encode(pretty_json(header).encode("utf-8"))
    p = b64url_encode(pretty_json(payload).encode("utf-8"))
    signing_input = ("%s.%s" % (h, p)).encode("ascii")
    if alg.startswith("HS"):
        sig = sign_hs(signing_input, secret_or_key, alg)
    else:
        sig = sign_rs(signing_input, secret_or_key, alg)
    return "%s.%s.%s" % (h, p, b64url_encode(sig))


def default_payload(now=None):
    """生成页 Payload 示例：iat 当前时间，exp 默认 3600 秒后。"""
    now = int(time.time() if now is None else now)
    return {"sub": "123456", "name": "测试用户",
            "iat": now, "exp": now + DEFAULT_EXPIRES_IN}


# =========================================================== 窗口

class ToolJwtWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("JWT生成和解析")
        self.setGeometry(200, 130, 1000, 760)
        self._init_ui()
        self._center_on_screen()

    def _center_on_screen(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.center().x() - self.width() // 2,
                  avail.center().y() - self.height() // 2)

    # ========================================================= 界面

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setSpacing(10)
        main.setContentsMargins(16, 16, 16, 16)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        # 顺序：生成在前（用户反馈生成是主流程），解析第二，密钥对最后
        self.tabs.addTab(self._build_generate_page(), "生成 JWT")
        self.tabs.addTab(self._build_decode_page(), "解析 JWT")
        self.tabs.addTab(self._build_key_page(), "RSA 密钥对")
        main.addWidget(self.tabs, 1)

    @staticmethod
    def _mono_font():
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(10)
        return font

    @staticmethod
    def _make_edit(read_only=False, placeholder="", height=None):
        edit = QPlainTextEdit()
        edit.setReadOnly(read_only)
        if placeholder:
            edit.setPlaceholderText(placeholder)
        if height:
            edit.setMinimumHeight(height)
        return edit

    @staticmethod
    def _make_button(text, width=110):
        btn = QPushButton(text)
        btn.setFixedWidth(width)
        btn.setMinimumHeight(34)
        return btn

    def _make_copy_button(self, edit, tip_name):
        """复制按钮沿用项目惯例：property 绑定目标框 + 恢复文字定时器。"""
        btn = self._make_button("复制", 82)
        btn.setProperty("default_text", "复制")
        btn.setProperty("target_edit", edit)
        btn.setProperty("tip_name", tip_name)
        btn.clicked.connect(lambda _=False, b=btn: self._on_copy(b))
        return btn

    def _on_copy(self, btn):
        edit = btn.property("target_edit")
        text = edit.toPlainText() if edit is not None else ""
        if not text:
            self.statusBar().showMessage("内容为空，无需复制", 3000)
            return
        QGuiApplication.clipboard().setText(text)
        btn.setText(COPY_TIP_TEXT)
        QTimer.singleShot(
            COPY_TIP_MS,
            lambda b=btn: b.setText(b.property("default_text") or "复制"))
        self.statusBar().showMessage("%s已复制到剪贴板" %
                                     (btn.property("tip_name") or "内容"),
                                     COPY_TIP_MS)

    def _build_decode_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)
        layout.setContentsMargins(12, 12, 12, 12)

        group = QGroupBox("输入")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.d_token_edit = self._make_edit(
            placeholder="粘贴 JWT 字符串（形如 xxxxx.yyyyy.zzzzz）")
        self.d_key_edit = self._make_edit(
            placeholder="HS：明文 secret；RS：PEM 格式公钥。仅解码查看时可不填")
        # 输入区压到原来一半高度：QPlainTextEdit 的 sizeHint 会按内容行数
        # 撑高，只设 minimumHeight 减不下来，必须固定高度。
        # 省下的纵向空间全部留给下面的「解析后内容」文本框（页面主角）。
        for edit, height in ((self.d_token_edit, 55), (self.d_key_edit, 43)):
            edit.setFont(self._mono_font())
            edit.setFixedHeight(height)

        self.d_decode_btn = self._make_button("仅解码查看", 108)
        self.d_verify_btn = self._make_button("解码并验签", 108)
        self.d_clear_btn = self._make_button("清空", 108)
        # 三个按钮竖着排在输入框右侧，行高压到 28：不再单独占一整行，
        # 输入区变矮，下面的结果区能多分到纵向空间。
        for b in (self.d_decode_btn, self.d_verify_btn, self.d_clear_btn):
            b.setMinimumHeight(28)
        self.d_decode_btn.clicked.connect(self._do_decode)
        self.d_verify_btn.clicked.connect(self._do_decode_and_verify)
        self.d_clear_btn.clicked.connect(self._clear_decode)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(4)
        btn_col.addWidget(self.d_decode_btn)
        btn_col.addWidget(self.d_verify_btn)
        btn_col.addWidget(self.d_clear_btn)
        btn_col.addStretch()

        grid.addWidget(QLabel("JWT 字符串"), 0, 0)
        grid.addWidget(self.d_token_edit, 0, 1)
        grid.addWidget(QLabel("密钥 / 公钥"), 1, 0)
        grid.addWidget(self.d_key_edit, 1, 1)
        grid.addLayout(btn_col, 0, 2, 2, 1)
        grid.setColumnStretch(1, 1)          # 输入框列随窗口拉伸
        layout.addWidget(group)

        # 常驻提示：仅解码 ≠ 合法，这是工具最重要的边界说明
        self.d_hint = QLabel(
            "提示：仅解码不校验签名，伪造的 JWT 也能看到内容 —— 解码 ≠ 合法，"
            "只用于查看内容；要确认真伪请点「解码并验签」。")
        self.d_hint.setWordWrap(True)
        layout.addWidget(self.d_hint)

        # 结果区只留一个「解析后内容」：Header / Payload / 签名 / 时间声明
        # 已经汇总进同一份 JSON，再拆四个 Tab 只是重复展示。
        # 验签与过期状态用一行富文本单独提示，避免埋在长 JSON 里看不见。
        self.d_status_label = QLabel("验签状态：未验签")
        self.d_status_label.setWordWrap(True)
        layout.addWidget(self.d_status_label)

        result = QGroupBox("解析后内容")
        rl = QHBoxLayout(result)      # 文本框占满，复制按钮贴在右侧
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(8)
        self.d_all_edit = self._make_edit(read_only=True)
        self.d_all_edit.setFont(self._mono_font())
        self._all_hl = JsonHighlighter(self.d_all_edit.document())
        rl.addWidget(self.d_all_edit, 1)
        rl.addWidget(self._make_copy_button(self.d_all_edit, "解析后内容 JSON"),
                     0, Qt.AlignVCenter)
        layout.addWidget(result, 1)   # stretch=1：剩余高度全归结果区
        return page

    def _build_generate_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)
        layout.setContentsMargins(12, 12, 12, 12)

        group = QGroupBox("签名参数")
        grid = QGridLayout(group)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.g_alg_combo = QComboBox()
        self.g_alg_combo.addItems(ALGORITHMS)
        self.g_key_edit = self._make_edit(
            placeholder="HS：明文 secret；RS：PEM 格式私钥", height=90)
        self.g_header_edit = self._make_edit(height=100)
        self.g_payload_edit = self._make_edit(height=130)
        for e in (self.g_key_edit, self.g_header_edit, self.g_payload_edit):
            e.setFont(self._mono_font())
        self._g_header_hl = JsonHighlighter(self.g_header_edit.document())
        self._g_payload_hl = JsonHighlighter(self.g_payload_edit.document())

        self.g_gen_btn = self._make_button("生成 JWT", 130)
        self.g_clear_btn = self._make_button("清空", 100)
        self.g_gen_btn.clicked.connect(self._do_generate)
        self.g_clear_btn.clicked.connect(self._clear_generate)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.g_gen_btn)
        row.addWidget(self.g_clear_btn)
        row.addStretch()

        grid.addWidget(QLabel("签名算法"), 0, 0)
        grid.addWidget(self.g_alg_combo, 0, 1)
        grid.addWidget(QLabel("密钥 / 私钥"), 1, 0)
        grid.addWidget(self.g_key_edit, 1, 1)
        grid.addWidget(QLabel("Header (JSON)"), 2, 0)
        grid.addWidget(self.g_header_edit, 2, 1)
        grid.addWidget(QLabel("Payload (JSON)"), 3, 0)
        grid.addWidget(self.g_payload_edit, 3, 1)
        grid.addLayout(row, 4, 1)
        layout.addWidget(group)

        result = QGroupBox("生成的 JWT")
        rl = QVBoxLayout(result)
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(6)
        self.g_token_edit = self._make_edit(read_only=True, height=110)
        self.g_token_edit.setFont(self._mono_font())
        copy_row = QHBoxLayout()
        copy_row.addStretch()
        copy_row.addWidget(
            self._make_copy_button(self.g_token_edit, "JWT"))
        rl.addWidget(self.g_token_edit, 1)
        rl.addLayout(copy_row)
        layout.addWidget(result)

        self.g_alg_combo.currentTextChanged.connect(self._on_alg_changed)
        self._reset_generate_defaults()
        return page

    def _build_key_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)
        layout.setContentsMargins(12, 12, 12, 12)

        tip = QLabel(
            "一键生成 RSA 公私钥对（PEM 格式，PKCS#8 私钥 / SPKI 公钥）。"
            "推荐用下方按钮直接填入，避免手动复制粘错框导致验签不匹配。"
            "支持 RS256 / RS384 / RS512。")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        self.k_gen_btn = self._make_button("生成密钥对 (2048)", 170)
        self.k_to_gen_btn = self._make_button("私钥→生成页", 130)
        self.k_to_dec_btn = self._make_button("公钥→解析页", 130)
        self.k_clear_btn = self._make_button("清空", 90)
        self.k_gen_btn.clicked.connect(self._do_gen_keys)
        self.k_to_gen_btn.clicked.connect(self._fill_private_to_generate)
        self.k_to_dec_btn.clicked.connect(self._fill_public_to_decode)
        self.k_clear_btn.clicked.connect(self._clear_keys)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.k_gen_btn)
        row.addWidget(self.k_to_gen_btn)
        row.addWidget(self.k_to_dec_btn)
        row.addWidget(self.k_clear_btn)
        row.addStretch()
        layout.addLayout(row)

        self.k_private_edit = self._make_edit(read_only=True)
        self.k_public_edit = self._make_edit(read_only=True)
        for e in (self.k_private_edit, self.k_public_edit):
            e.setFont(self._mono_font())
        layout.addWidget(QLabel("私钥 PEM（妥善保存，不要外传）"))
        layout.addWidget(self.k_private_edit, 1)
        layout.addWidget(QLabel("公钥 PEM（验签用）"))
        layout.addWidget(self.k_public_edit, 1)

        copy_row = QHBoxLayout()
        copy_row.addStretch()
        copy_row.addWidget(
            self._make_copy_button(self.k_private_edit, "私钥 PEM"))
        copy_row.addWidget(
            self._make_copy_button(self.k_public_edit, "公钥 PEM"))
        layout.addLayout(copy_row)
        return page

    # ========================================================= 槽

    def _reset_generate_defaults(self):
        alg = self.g_alg_combo.currentText()
        self.g_header_edit.setPlainText(
            pretty_json({"alg": alg, "typ": "JWT"}))
        self.g_payload_edit.setPlainText(pretty_json(default_payload()))
        self.g_token_edit.clear()

    def _on_alg_changed(self, alg):
        """算法下拉切换时同步 Header 里的 alg，避免两处打架。"""
        text = self.g_header_edit.toPlainText().strip()
        if not text:
            return
        try:
            header = json.loads(text)
        except json.JSONDecodeError:
            return                       # 用户正在编辑，别去覆盖
        if not isinstance(header, dict):
            return
        header["alg"] = alg
        self.g_header_edit.setPlainText(pretty_json(header))

    @staticmethod
    def _load_json_edit(edit, name):
        text = edit.toPlainText().strip()
        if not text:
            raise JwtError("%s 不能为空" % name)
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise JwtError("%s JSON 格式错误：第 %d 行第 %d 列：%s" %
                           (name, exc.lineno, exc.colno, exc.msg))
        if not isinstance(obj, dict):
            raise JwtError("%s 必须是 JSON 对象" % name)
        return obj

    def _clear_decode_result(self):
        self.d_all_edit.clear()
        self.d_status_label.setText("验签状态：未验签")

    def _do_decode(self, verify=False):
        """解析：verify=False 仅看内容；True 才做验签。"""
        self._clear_decode_result()
        try:
            header, payload, signing_input, signature = decode_token(
                self.d_token_edit.toPlainText())
        except JwtError as exc:
            self.statusBar().showMessage(str(exc), 5000)
            return

        _, expired = describe_claims(payload)

        alg = header.get("alg", "")
        status = "未验签（仅解码查看，不代表内容合法）"

        if not verify:
            status_html = "验签状态：" + status
            self.statusBar().showMessage(
                "仅解码，未验签 —— 解码 ≠ 合法，内容可能被伪造", 6000)
        else:
            key = self.d_key_edit.toPlainText()
            try:
                if not alg:
                    raise JwtError("Header 中没有 alg 字段，无法验签")
                if alg.startswith("HS"):
                    ok = verify_hs(signing_input, signature, key, alg)
                elif alg.startswith("RS"):
                    ok = verify_rs(signing_input, signature, key, alg)
                else:
                    raise JwtError("不支持的签名算法：%s" % alg)
            except JwtError as exc:
                status = "❌ 验签失败 —— %s" % exc
                status_html = "验签状态：<b>❌ 验签失败</b> —— %s" % exc
                self.statusBar().showMessage(str(exc), 6000)
            else:
                if ok:
                    extra = ""
                    if alg.startswith("RS"):
                        try:
                            _, used_private = load_verify_key(key)
                            if used_private:
                                extra = "（检测到你粘贴的是私钥，已自动用其对应公钥验签；建议改用公钥）"
                        except JwtError:
                            pass
                    status = "✅ 验签通过" + extra
                    status_html = (
                        "验签状态：<font color='#2E9E5B'><b>✅ 验签通过</b></font>" + extra)
                    self.statusBar().showMessage(
                        "✅ 验签通过（算法：%s）%s" % (alg, extra), 5000)
                else:
                    status = "❌ 验签失败 —— 算法 %s：签名被篡改，或密钥与签名时不是同一把" % alg
                    status_html = (
                        "验签状态：<font color='#D64545'><b>❌ 验签失败</b></font>"
                        " —— 算法 %s：签名被篡改，或密钥与签名时不是同一把" % alg)
                    self.statusBar().showMessage(
                        "❌ 验签失败：算法 %s 签名不匹配（请确认用签名时的私钥对应的公钥）" % alg,
                        6000)

        # 验签结果与过期提示合并展示，不用再切到别的 Tab 找
        if expired:
            status_html += '<br><font color="#D64545"><b>【Token 已过期】</b></font>'
        self.d_status_label.setText(status_html)

        # 解析后内容：Header / Payload / 签名 / 时间声明汇进一个 JSON，一次看全
        self.d_all_edit.setPlainText(pretty_json(
            combined_info(header, payload, signature, alg, status, expired)))

    def _do_decode_and_verify(self):
        self._do_decode(verify=True)

    def _do_generate(self):
        try:
            header = self._load_json_edit(self.g_header_edit, "Header")
            payload = self._load_json_edit(self.g_payload_edit, "Payload")
            alg = self.g_alg_combo.currentText()
            token = build_token(header, payload,
                                self.g_key_edit.toPlainText(), alg)
        except JwtError as exc:
            self.g_token_edit.clear()
            self.statusBar().showMessage(str(exc), 6000)
            return
        self.g_token_edit.setPlainText(token)
        self.statusBar().showMessage("JWT 已生成（%s）" % alg, 4000)

    def _do_gen_keys(self):
        try:
            private_pem, public_pem = generate_rsa_keypair()
        except Exception as exc:
            self.statusBar().showMessage("生成密钥对失败：%s" % exc, 6000)
            return
        self.k_private_edit.setPlainText(private_pem)
        self.k_public_edit.setPlainText(public_pem)
        self.statusBar().showMessage(
            "RSA 2048 公私钥对已生成；用「私钥→生成页」「公钥→解析页」填入，避免粘错", 5000)

    def _fill_private_to_generate(self):
        """把当前私钥直接填进生成页密钥框，并切算法到 RS 系列。"""
        pem = self.k_private_edit.toPlainText().strip()
        if not pem:
            self.statusBar().showMessage("私钥为空，请先生成密钥对", 4000)
            return
        self.g_key_edit.setPlainText(pem)
        if not self.g_alg_combo.currentText().startswith("RS"):
            self.g_alg_combo.setCurrentText("RS256")
        self.tabs.setCurrentIndex(0)          # 跳到生成页
        self.statusBar().showMessage(
            "私钥已填入「生成 JWT」页（算法：%s）" % self.g_alg_combo.currentText(), 4000)

    def _fill_public_to_decode(self):
        """把当前公钥直接填进解析页密钥框。"""
        pem = self.k_public_edit.toPlainText().strip()
        if not pem:
            self.statusBar().showMessage("公钥为空，请先生成密钥对", 4000)
            return
        self.d_key_edit.setPlainText(pem)
        self.tabs.setCurrentIndex(1)          # 跳到解析页
        self.statusBar().showMessage("公钥已填入「解析 JWT」页", 4000)

    def _clear_decode(self):
        self.d_token_edit.clear()
        self.d_key_edit.clear()
        self._clear_decode_result()
        self.statusBar().showMessage("已清空解析页", 2000)

    def _clear_generate(self):
        self.g_key_edit.clear()
        self.g_token_edit.clear()
        self._reset_generate_defaults()
        self.statusBar().showMessage("已清空生成页（Header/Payload 恢复默认）", 2500)

    def _clear_keys(self):
        self.k_private_edit.clear()
        self.k_public_edit.clear()
        self.statusBar().showMessage("已清空密钥对", 2000)
