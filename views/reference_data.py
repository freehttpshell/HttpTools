#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""「帮助」里几个速查页的数据源（纯静态资料，不含界面逻辑）。

分四份：
* HTTP_STATUS_CODES     HTTP 状态码，**从小到大**排好（含 1xx 到 5xx 全部标准码
                        以及 418/425/451/508 这类正式登记过的特殊码）；
* HTTP_REQUEST_HEADERS  请求头（标准 RFC 头 + 常见的 CORS / 代理扩展头）；
* HTTP_RESPONSE_HEADERS 响应头（含安全相关头与 CORS 响应头）；
* ASCII_TABLE           ASCII 0~127 对照（控制字符用中文名 + 缩写，
                        可打印字符直接给字符本身）。

数据都是 `(左列, 右列)` / `(值, 十六进制, 字符, 说明)` 元组，界面层
（views/reference_window.py）只负责摆表格和查找，改资料不用动界面。
"""

# ---------------------------------------------------------------- 状态码
# (状态码, 名称 — 中文说明)，按码值升序
HTTP_STATUS_CODES = [
    (100, "Continue（继续）— 服务器已收到请求头，客户端应继续发送请求体。"),
    (101, "Switching Protocols（切换协议）— 服务器同意按 Upgrade 头切换协议，"
          "常见于升级到 WebSocket。"),
    (102, "Processing（处理中）— WebDAV。服务器已收到并正在处理，"
          "但还没有可用响应，避免客户端超时。"),
    (103, "Early Hints（早期提示）— 在最终响应前先返回部分响应头"
          "（通常是 Link），让浏览器提前预加载资源。"),

    (200, "OK（成功）— 请求成功，响应体包含所请求的资源。"),
    (201, "Created（已创建）— 请求成功，并在服务器上创建了新资源，"
          "Location 头通常给出新资源地址。"),
    (202, "Accepted（已接受）— 请求已收到但尚未处理完成，"
          "适合异步任务（返回任务 id 让客户端轮询）。"),
    (203, "Non-Authoritative Information（非授权信息）— 返回的元信息"
          "来自代理的副本，不是源服务器的原始内容。"),
    (204, "No Content（无内容）— 请求成功但没有响应体，"
          "常用于 DELETE / PUT 成功后的确认。"),
    (205, "Reset Content（重置内容）— 请求成功，要求客户端重置文档视图"
          "（例如清空表单输入）。"),
    (206, "Partial Content（部分内容）— 带 Range 的范围请求成功，"
          "只返回资源的一部分，用于断点续传、视频拖动。"),
    (207, "Multi-Status（多状态）— WebDAV。响应体是 XML，"
          "里面为多个子请求分别给出状态码。"),
    (208, "Already Reported（已报告）— WebDAV。集合中某些成员已在前面"
          "的响应里报过，避免重复枚举。"),
    (226, "IM Used（已使用实例操纵）— 服务器对资源应用了 Delta 编码，"
          "返回的是增量结果。"),

    (300, "Multiple Choices（多种选择）— 请求的资源有多个可选位置，"
          "响应体通常列出候选地址。"),
    (301, "Moved Permanently（永久重定向）— 资源已永久移到新 URL，"
          "搜索引擎和浏览器会记住新地址。"),
    (302, "Found（临时重定向）— 资源临时位于另一个 URL，"
          "后续请求仍应使用原地址。"),
    (303, "See Other（查看其他位置）— 应改用 GET 访问 Location 指定的地址"
          "来获取结果（POST 后跳转结果页的经典用法）。"),
    (304, "Not Modified（未修改）— 协商缓存命中，内容没变，"
          "客户端直接用本地缓存，响应不带响应体。"),
    (305, "Use Proxy（使用代理）— 必须通过 Location 指定的代理访问，"
          "因安全问题已被废弃。"),
    (306, "Switch Proxy（切换代理）— 早期 HTTP/1.0 草案保留，现已不再使用。"),
    (307, "Temporary Redirect（临时重定向）— 同 302，但**不允许**把 POST "
          "改成 GET，必须保持原方法和请求体。"),
    (308, "Permanent Redirect（永久重定向）— 同 301，但**不允许**改变"
          "请求方法。"),

    (400, "Bad Request（请求错误）— 请求语法有误、参数不合法或请求体格式"
          "不对，服务器无法理解。"),
    (401, "Unauthorized（未认证）— 需要身份验证：没带凭据或凭据无效，"
          "响应通常带 WWW-Authenticate 说明认证方式。"),
    (402, "Payment Required（需要付费）— 保留状态码，部分商业 API 用来表示"
          "「额度用尽、需要充值」。"),
    (403, "Forbidden（禁止访问）— 服务器理解请求但拒绝执行，"
          "通常是权限不足（与 401 的区别是：身份已知，就是不让看）。"),
    (404, "Not Found（未找到）— 请求的资源不存在，或不想暴露资源是否存在。"),
    (405, "Method Not Allowed（方法不允许）— 资源存在，但不支持这个 HTTP 方法，"
          "响应应带 Allow 头列出支持的方法。"),
    (406, "Not Acceptable（不可接受）— 服务器无法生成符合 Accept 头"
          "（语言 / 编码 / 类型）要求的响应。"),
    (407, "Proxy Authentication Required（需要代理认证）— 必须先向代理"
          "提供凭据，类似 401 但发生在代理层。"),
    (408, "Request Timeout（请求超时）— 服务器等待客户端把请求发完超时，"
          "会主动关闭连接。"),
    (409, "Conflict（冲突）— 请求与资源当前状态冲突，例如并发更新同一行数据、"
          "文件名已存在。"),
    (410, "Gone（已删除）— 资源曾经存在但现在永久不可用，且没有转发地址，"
          "比 404 更明确。"),
    (411, "Length Required（需要长度）— 服务器要求请求必须带 Content-Length。"),
    (412, "Precondition Failed（前置条件失败）— If-Match / If-Unmodified-Since "
          "等前置条件不成立。"),
    (413, "Content Too Large（请求体过大）— 请求体超过服务器允许的大小"
          "（旧称 Payload Too Large），常见于上传大文件被 nginx 拦下。"),
    (414, "URI Too Long（URI 过长）— 请求地址太长（GET 拼了过多参数），"
          "超过服务器或代理的限制。"),
    (415, "Unsupported Media Type（不支持的媒体类型）— Content-Type 不被"
          "接口接受，例如该传 JSON 却传了表单。"),
    (416, "Range Not Satisfiable（范围无法满足）— Range 请求的区间超出"
          "资源实际大小，响应会带 Content-Range 说明真实长度。"),
    (417, "Expectation Failed（期望失败）— 无法满足 Expect 请求头"
          "（例如 Expect: 100-continue 被拒绝）。"),
    (418, "I'm a teapot（我是茶壶）— RFC 2324 愚人节玩笑码，"
          "现在常被开发者当作彩蛋返回。"),
    (421, "Misdirected Request（请求被错误定向）— 连接被复用到不匹配的主机，"
          "服务器无法为该主机生成响应（HTTP/2 连接复用场景）。"),
    (422, "Unprocessable Content（无法处理的实体）— 语法没问题但语义错误，"
          "例如校验不通过（旧称 Unprocessable Entity）。"),
    (423, "Locked（已锁定）— WebDAV。目标资源被锁定，无法修改。"),
    (424, "Failed Dependency（依赖失败）— WebDAV。因为前一个请求失败，"
          "当前请求也没法执行。"),
    (425, "Too Early（请求过早）— 服务器不愿处理可能被重放的请求"
          "（TLS 早期数据），防止重放攻击。"),
    (426, "Upgrade Required（需要升级协议）— 客户端应改用更高版本协议，"
          "例如强制 HTTPS 时返回 426。"),
    (428, "Precondition Required（要求前置条件）— 服务器要求请求必须带"
          "条件头（If-Match 等），防止「后写覆盖先写」丢更新。"),
    (429, "Too Many Requests（请求过多）— 触发限流，"
          "响应通常带 Retry-After 告诉你多久后可以重试。"),
    (431, "Request Header Fields Too Large（请求头字段过大）— "
          "请求头或某个头字段超过服务器限制（Cookie 太大也会触发）。"),
    (451, "Unavailable For Legal Reasons（因法律原因不可用）— "
          "资源存在，但基于法律要求（审查、版权）不能提供。"),

    (500, "Internal Server Error（服务器内部错误）— 服务器处理时抛出未捕获"
          "异常，最笼统的服务端错误。"),
    (501, "Not Implemented（未实现）— 服务器不支持该请求所需的功能或方法。"),
    (502, "Bad Gateway（网关错误）— 作为网关/代理的服务器从上游收到了"
          "无效响应（上游挂了或返回了乱码）。"),
    (503, "Service Unavailable（服务不可用）— 服务器暂时无法处理请求，"
          "常见于过载或停机维护，响应可带 Retry-After。"),
    (504, "Gateway Timeout（网关超时）— 网关等待上游服务器响应超时，"
          "上游可能很慢或网络不通。"),
    (505, "HTTP Version Not Supported（不支持的 HTTP 版本）— "
          "服务器不支持请求里使用的 HTTP 协议版本。"),
    (506, "Variant Also Negotiates（变体也协商）— 内容协商配置有误，"
          "选中的变体自身又发起了协商。"),
    (507, "Insufficient Storage（存储空间不足）— WebDAV。服务器没有足够"
          "空间保存请求内容（上传大文件时常遇到）。"),
    (508, "Loop Detected（检测到循环）— WebDAV。服务器处理请求时检测到"
          "无限循环（例如目录软链接指回自身）。"),
    (510, "Not Extended（未扩展）— 要满足请求还需要对 HTTP 做进一步扩展，"
          "响应会说明需要哪些扩展。"),
    (511, "Network Authentication Required（需要网络认证）— "
          "客户端需要先完成网络层认证，典型场景是公共 Wi-Fi 的登录门户页。"),
]

# ---------------------------------------------------------------- 请求头
HTTP_REQUEST_HEADERS = [
    ("Accept",
     "告诉服务器客户端能接受的响应类型（MIME），如 application/json、"
     "text/html、image/*；多个用逗号分隔，可带 q 权重。"),
    ("Accept-Charset",
     "客户端能接受的字符集，如 utf-8, iso-8859-1;q=0.5。现代浏览器基本"
     "不再发送，默认按 UTF-8 处理。"),
    ("Accept-Encoding",
     "客户端能接受的内容压缩编码，如 gzip, deflate, br。服务器据此决定"
     "是否压缩响应体（配合响应头 Content-Encoding）。"),
    ("Accept-Language",
     "客户端希望的语言，如 zh-CN,zh;q=0.9,en;q=0.8，服务器可据此返回"
     "对应语言的页面。"),
    ("Accept-Datetime",
     "希望获取某个时间点版本的资源（Memento 协议）。"),
    ("Access-Control-Request-Headers",
     "CORS 预检请求（OPTIONS）专用：告诉服务器真正请求会带哪些自定义头。"),
    ("Access-Control-Request-Method",
     "CORS 预检请求专用：告诉服务器真正请求会使用哪个 HTTP 方法。"),
    ("Authorization",
     "身份凭据。常见形式：Bearer <token>（JWT）、Basic base64(用户名:密码)、"
     "Digest 摘要认证。"),
    ("Cache-Control",
     "请求侧的缓存指令，如 no-cache（强制去服务器验证）、"
     "no-store（不缓存）、max-age=0、only-if-cached。"),
    ("Connection",
     "连接控制，如 keep-alive（复用连接）、close（用完即关）。"
     "HTTP/2 起禁止使用。"),
    ("Content-Encoding",
     "请求体的压缩编码，如 gzip（上传前先压缩，服务器要能解压）。"),
    ("Content-Length",
     "请求体的字节长度（不含请求头）。有请求体时必须带，"
     "否则服务器不知道读到哪里为止。"),
    ("Content-MD5",
     "请求体内容的 MD5 摘要（Base64），供服务器校验传达是否完整，"
     "已被 HTTP 规范弃用，多用 Content-Digest 代替。"),
    ("Content-Type",
     "请求体的媒体类型，如 application/json、"
     "application/x-www-form-urlencoded、multipart/form-data（含 boundary）。"),
    ("Cookie",
     "浏览器自动带上服务端种下的 Cookie，形如 k1=v1; k2=v2。"
     "调接口时常用它维持登录态。"),
    ("Date",
     "请求发出的时间（RFC 7231 格式），一般由客户端自动生成。"),
    ("DNT",
     "Do Not Track：1 表示不希望被追踪。浏览器隐私设置项，"
     "服务器可自愿遵守。"),
    ("Expect",
     "100-continue 表示「我先问一句：你收不收这么大的请求体」，"
     "服务器同意后再发，避免白传大文件。"),
    ("Forwarded",
     "经过代理时记录原始请求信息，如 for=192.0.2.60;proto=https;by=203.0.113.43，"
     "是 X-Forwarded-* 系列的标准替代。"),
    ("From",
     "发起请求的用户邮箱，便于服务器联系，出于隐私考虑很少使用。"),
    ("Host",
     "目标主机和端口（HTTP/1.1 必填），如 api.example.com:8080。"
     "一个 IP 上跑多个站点全靠它区分。"),
    ("HTTP2-Settings",
     "HTTP/2 升级（h2c）时携带 HTTP/2 连接参数，仅用于 Upgrade 协商。"),
    ("If-Match",
     "条件请求：资源当前 ETag 与给出的值一致才执行，否则返回 412。"
     "常用于乐观锁。"),
    ("If-Modified-Since",
     "条件请求：资源在该时间之后被修改过才返回 200，否则 304。"
     "配合 Last-Modified 做协商缓存。"),
    ("If-None-Match",
     "条件请求：资源 ETag 与给出的值**不同**才返回 200，相同则 304。"
     "缓存验证的首选方式。"),
    ("If-Range",
     "断点续传用：资源未被修改才返回指定范围（206），"
     "否则返回完整资源（200）。"),
    ("If-Unmodified-Since",
     "条件请求：资源在该时间之后没被修改才执行，否则 412。"
     "防止覆盖别人的修改。"),
    ("Keep-Alive",
     "连接保持参数，如 timeout=5, max=1000；HTTP/1.1 中一般交给 "
     "Connection: keep-alive 表达。"),
    ("Max-Forwards",
     "限制请求最多能经过多少跳代理，每跳减 1，减到 0 就由当前节点直接响应。"),
    ("Origin",
     "发起请求的源（协议+域名+端口），跨域请求和 CORS 校验的关键依据；"
     "同源 GET 一般不带。"),
    ("Pragma",
     "HTTP/1.0 的缓存指令，只有 Pragma: no-cache，"
     "用于兼容老代理，现代请求用 Cache-Control 即可。"),
    ("Prefer",
     "向服务器表达偏好，如 return=minimal（少返回点）、"
     "respond-async（异步处理），微软系 API 里很常见。"),
    ("Priority",
     "HTTP/2 请求优先级建议（u=0~7, i），提示服务器先处理哪个请求。"),
    ("Proxy-Authorization",
     "向代理服务器认证的凭据（Basic base64(用户名:密码)），"
     "只作用于当前代理这一跳。"),
    ("Range",
     "请求资源的一部分，如 bytes=0-1023（前 1KB）、bytes=500-。"
     "断点续传、视频拖动、分片下载都靠它。"),
    ("Referer",
     "从哪个页面跳到当前请求（来源页），用于统计与防盗链。"
     "（拼写就是 Referer，历史上写错了没改。）"),
    ("Sec-Fetch-Dest",
     "请求的「去向」：document / image / script / empty 等，"
     "浏览器自动加，供服务端判断请求意图、防 CSRF。"),
    ("Sec-Fetch-Mode",
     "请求模式：navigate / cors / no-cors / same-origin，"
     "浏览器自动加的补充安全信息。"),
    ("Sec-Fetch-Site",
     "请求来源与目标的站间关系：same-origin / same-site / cross-site / none。"),
    ("Sec-Fetch-User",
     "?1 表示请求由用户主动操作触发（如点击链接），导航请求才会带。"),
    ("TE",
     "客户端能接受的传输编码（Transfer-Encoding），如 trailers。"),
    ("Trailer",
     "声明请求体之后还会发送哪些尾部头（chunked 传输时用）。"),
    ("Transfer-Encoding",
     "请求体的传输编码，最常见 chunked（分块传输，长度未知时使用）。"),
    ("Upgrade",
     "请求协议升级，如 websocket（升级 WebSocket）、h2c（升级 HTTP/2）。"),
    ("User-Agent",
     "客户端标识，形如 Mozilla/5.0 (Windows NT 10.0; Win64; x64) …。"
     "很多服务端据此做兼容或拦截脚本。"),
    ("Via",
     "记录请求经过的代理链，每经过一跳追加一项，便于排查链路问题。"),
    ("Warning",
     "代理或缓存产生的警告信息（已在新版规范中弃用）。"),
    ("X-API-Key",
     "非标准。很多开放平台用它传 API 密钥，比 Authorization 更轻量。"),
    ("X-CSRF-Token",
     "非标准。防 CSRF 的令牌，需与服务端下发的值一致；"
     "配合 Cookie 认证的接口常见。"),
    ("X-Forwarded-For",
     "非标准。记录客户端及各级代理 IP，最左边是原始客户端，"
     "常用于取真实 IP（可伪造，需可信代理配合）。"),
    ("X-Forwarded-Host",
     "非标准。记录客户端请求的原始 Host，代理改写 Host 后用它还原。"),
    ("X-Forwarded-Proto",
     "非标准。原始请求的协议（http / https），"
     "反向代理后面生成绝对 URL 时要用。"),
    ("X-Requested-With",
     "非标准。AJAX 请求常带 XMLHttpRequest，后端据此区分页面请求与接口请求"
     "（老牌框架的 CSRF 判断依据之一）。"),
]

# ---------------------------------------------------------------- 响应头
HTTP_RESPONSE_HEADERS = [
    ("Accept-Patch",
     "服务器接受的补丁媒体类型（如 application/json-patch+json），"
     "配合 PATCH 方法使用。"),
    ("Accept-Ranges",
     "是否支持范围请求：bytes 表示支持（可断点续传），none 表示不支持。"),
    ("Access-Control-Allow-Credentials",
     "CORS：true 表示允许跨域请求携带 Cookie 等凭据。"
     "此时 Allow-Origin 不能是 *。"),
    ("Access-Control-Allow-Headers",
     "CORS 预检响应：列出允许跨域请求携带的请求头。"),
    ("Access-Control-Allow-Methods",
     "CORS 预检响应：列出允许跨域使用的方法，如 GET, POST, PUT。"),
    ("Access-Control-Allow-Origin",
     "CORS：允许的源（* 或具体域名）。没有它浏览器就会拦下跨域响应。"),
    ("Access-Control-Expose-Headers",
     "CORS：允许前端 JS 读取哪些响应头（默认只能读少数几个安全头）。"),
    ("Access-Control-Max-Age",
     "CORS 预检结果缓存多久（秒），期间同类请求不再发 OPTIONS。"),
    ("Age",
     "响应在缓存（CDN/代理）里已存放的秒数，配合 Cache-Control 判断新鲜度。"),
    ("Allow",
     "资源支持的 HTTP 方法列表，405 响应里必须带。"),
    ("Alt-Svc",
     "声明同一资源的替代服务（如 h3=\":443\"），"
     "让浏览器下次走 HTTP/3 / 另一台服务器。"),
    ("Cache-Control",
     "响应侧缓存策略：max-age=3600（可缓存 1 小时）、no-store（禁止缓存）、"
     "no-cache（可缓存但每次要验证）、private/public。"),
    ("Clear-Site-Data",
     "要求浏览器清除本站数据，如 \"cache\", \"cookies\", \"storage\"，"
     "常用于退出登录。"),
    ("Connection",
     "连接控制，如 keep-alive / close。HTTP/2 起禁止使用。"),
    ("Content-Disposition",
     "内容如何展示：inline（浏览器内打开）或 attachment; "
     "filename=\"a.xlsx\"（触发下载并可指定文件名，支持 filename*=UTF-8''…）。"),
    ("Content-Encoding",
     "响应体的压缩编码，如 gzip、br、deflate，"
     "客户端要按它解压后才是原文。"),
    ("Content-Language",
     "响应内容的自然语言，如 zh-CN、en。"),
    ("Content-Length",
     "响应体的字节长度（压缩后的长度），用于判断数据是否收全。"),
    ("Content-Location",
     "响应内容对应的另一个地址（内容协商后的实际资源位置）。"),
    ("Content-Range",
     "范围响应（206）里说明本次返回的区间与总长度，"
     "如 bytes 0-1023/5000。"),
    ("Content-Security-Policy",
     "CSP：限制页面能加载哪些资源、能执行哪些脚本，"
     "如 default-src 'self'，是防 XSS 的重要手段。"),
    ("Content-Type",
     "响应体的媒体类型与字符集，如 application/json; charset=utf-8、"
     "text/html; charset=UTF-8。解析方式全靠它。"),
    ("Cross-Origin-Opener-Policy",
     "COOP：隔离浏览上下文（same-origin），"
     "防止跨窗口引用，是启用 SharedArrayBuffer 的前提之一。"),
    ("Cross-Origin-Resource-Policy",
     "CORP：限制谁能加载本资源（same-origin / same-site / cross-origin），"
     "防跨站读取。"),
    ("Date",
     "响应生成的时间（GMT），也用于计算缓存年龄。"),
    ("Delta-Base",
     "增量编码（226 IM Used）时说明基准版本的 ETag。"),
    ("ETag",
     "资源版本的实体标签（如 \"33a64df5\"），"
     "配合 If-None-Match 做协商缓存、配合 If-Match 做并发控制。"),
    ("Expires",
     "资源过期时间（HTTP/1.0 的缓存控制），"
     "优先级低于 Cache-Control: max-age。"),
    ("IM",
     "实例操纵：说明服务器对资源应用了哪种增量编码（如 vcdiff）。"),
    ("Keep-Alive",
     "连接保持参数，如 timeout=5, max=100；"
     "HTTP/1.1 里仅作为补充信息。"),
    ("Last-Modified",
     "资源最后修改时间，配合 If-Modified-Since 做协商缓存；"
     "精度只到秒。"),
    ("Link",
     "资源关联链接，如分页 rel=\"next\"、预加载 rel=\"preload\"。"),
    ("Location",
     "重定向目标地址（3xx）或新建资源的地址（201），"
     "也用于 202 的进度查询地址。"),
    ("Permissions-Policy",
     "限制页面可用的浏览器特性，如 geolocation=()、camera=(self)。"),
    ("Pragma",
     "HTTP/1.0 缓存指令，只有 no-cache，用于兼容老客户端。"),
    ("Proxy-Authenticate",
     "407 时告诉客户端代理需要什么认证方式。"),
    ("Public-Key-Pins",
     "HPKP：锁定证书公钥指纹，防中间人攻击；"
     "配置风险高已被废弃，改用 Certificate Transparency。"),
    ("Referrer-Policy",
     "控制跳转时 Referer 带多少信息，"
     "如 no-referrer、strict-origin-when-cross-origin。"),
    ("Refresh",
     "定时刷新或跳转页面，如 5; url=https://example.com（等价 meta refresh）。"),
    ("Retry-After",
     "多久之后可以重试：秒数或 HTTP 日期。"
     "429 / 503 里最有用。"),
    ("Server",
     "服务器软件标识，如 nginx/1.24.0、Apache。"
     "暴露版本有安全风险，生产环境常被隐藏。"),
    ("Set-Cookie",
     "下发 Cookie。可带 Domain、Path、Expires/Max-Age、Secure、"
     "HttpOnly、SameSite 等属性；一次响应可以有多条。"),
    ("Strict-Transport-Security",
     "HSTS：告诉浏览器在指定时间内（max-age）只用 HTTPS 访问本站，"
     "可加 includeSubDomains、preload。"),
    ("Timing-Allow-Origin",
     "允许哪些源读取资源加载的精细计时（Resource Timing）数据。"),
    ("Trailer",
     "声明响应体之后还会发送哪些尾部头（chunked 传输时用）。"),
    ("Transfer-Encoding",
     "响应体的传输编码，如 chunked（分块传输）——"
     "有了它就不会再有 Content-Length。"),
    ("Upgrade",
     "协议升级响应，如 websocket，表示服务器同意切换协议。"),
    ("Vary",
     "声明响应内容随哪些请求头变化（如 Vary: Accept-Encoding），"
     "缓存必须按这些头分别存，否则会串内容。"),
    ("Via",
     "记录响应经过的代理链，每跳追加一项。"),
    ("Warning",
     "代理或缓存给出的警告（新版规范已弃用）。"),
    ("WWW-Authenticate",
     "401 时说明认证方式与参数，如 Basic realm=\"api\"、"
     "Bearer error=\"invalid_token\"。"),
    ("X-Content-Type-Options",
     "设为 nosniff 禁止浏览器猜类型，避免把上传的文本当脚本执行（防 XSS）。"),
    ("X-Frame-Options",
     "是否允许被 iframe 嵌套：DENY / SAMEORIGIN，防点击劫持"
     "（新项目用 CSP frame-ancestors 代替）。"),
    ("X-Powered-By",
     "非标准。暴露后端技术栈（如 Express、PHP/8.1），"
     "生产环境建议关掉。"),
    ("X-XSS-Protection",
     "老式 XSS 过滤器开关：0 关闭、1 开启、1; mode=block 拦截渲染。"
     "现代浏览器已移除该过滤器。"),
]

# ---------------------------------------------------------------- ASCII
_CTRL_NAMES = [
    ("NUL", "空字符"), ("SOH", "标题开始"), ("STX", "正文开始"),
    ("ETX", "正文结束"), ("EOT", "传输结束"), ("ENQ", "询问"),
    ("ACK", "确认应答"), ("BEL", "响铃"), ("BS", "退格"),
    ("HT", "水平制表（Tab）"), ("LF", "换行（\\n）"), ("VT", "垂直制表"),
    ("FF", "换页（\\f）"), ("CR", "回车（\\r）"), ("SO", "移出"),
    ("SI", "移入"), ("DLE", "数据链路转义"), ("DC1", "设备控制 1（XON）"),
    ("DC2", "设备控制 2"), ("DC3", "设备控制 3（XOFF）"),
    ("DC4", "设备控制 4"), ("NAK", "否定应答"), ("SYN", "同步空闲"),
    ("ETB", "传输块结束"), ("CAN", "取消"), ("EM", "介质结束"),
    ("SUB", "替换"), ("ESC", "转义"), ("FS", "文件分隔符"),
    ("GS", "分组分隔符"), ("RS", "记录分隔符"), ("US", "单元分隔符"),
]


def _ascii_rows():
    """生成 ASCII 0~127 对照表：(十进制, 十六进制, 字符, 说明)。"""
    rows = []
    for code in range(128):
        if code < 32:
            abbr, name = _CTRL_NAMES[code]
            rows.append((str(code), "0x%02X" % code, "（不可显示）",
                         "%s %s" % (abbr, name)))
        elif code == 32:
            rows.append(("32", "0x20", "␠", "空格 SP（Space）"))
        elif code == 127:
            rows.append(("127", "0x7F", "（不可显示）", "DEL 删除（Delete）"))
        elif 48 <= code <= 57:
            rows.append((str(code), "0x%02X" % code, chr(code),
                         "数字 %s" % chr(code)))
        elif 65 <= code <= 90:
            rows.append((str(code), "0x%02X" % code, chr(code),
                         "大写字母 %s" % chr(code)))
        elif 97 <= code <= 122:
            rows.append((str(code), "0x%02X" % code, chr(code),
                         "小写字母 %s" % chr(code)))
        else:
            rows.append((str(code), "0x%02X" % code, chr(code),
                         "标点符号 %s" % chr(code)))
    return rows


ASCII_TABLE = _ascii_rows()


# HTML/XML 特殊字符：每行 (特殊符号, 转义字符, HTML支持, XML支持)。
# 支持列用 ✓ / ✗ 表示，界面层按这两列上绿/红（见 reference_window.py）。
# ⚠️ 排序约定：**两种都支持的排在最前面**，HTML 专有实体在后面。
# 说明：XML 只内置 5 个命名实体（lt/gt/amp/quot/apos）+ 数值字符引用，
# 其余 HTML 命名实体在 XML 里必须自己定义 DTD，所以不算 XML 支持。
# apos 在 HTML4 不合法，但 HTML5 已支持，这里按 HTML5 算。
HTML_XML_ESCAPE_TABLE = [
    # ---- HTML 与 XML 都支持 ----
    ("<", "&lt;", "✓", "✓"),
    (">", "&gt;", "✓", "✓"),
    ("&", "&amp;", "✓", "✓"),
    ('"', "&quot;", "✓", "✓"),
    ("'", "&apos;", "✓", "✓"),
    ("©", "&#169;", "✓", "✓"),
    ("中", "&#x4E2D;", "✓", "✓"),
    ("A", "&#65;", "✓", "✓"),
    # ---- HTML 支持，XML 不内置 ----
    ("（空格）", "&nbsp;", "✓", "✗"),
    ("©", "&copy;", "✓", "✗"),
    ("®", "&reg;", "✓", "✗"),
    ("™", "&trade;", "✓", "✗"),
    ("€", "&euro;", "✓", "✗"),
    ("£", "&pound;", "✓", "✗"),
    ("¥", "&yen;", "✓", "✗"),
    ("¢", "&cent;", "✓", "✗"),
    ("§", "&sect;", "✓", "✗"),
    ("¶", "&para;", "✓", "✗"),
    ("°", "&deg;", "✓", "✗"),
    ("±", "&plusmn;", "✓", "✗"),
    ("×", "&times;", "✓", "✗"),
    ("÷", "&divide;", "✓", "✗"),
    ("…", "&hellip;", "✓", "✗"),
    ("—", "&mdash;", "✓", "✗"),
    ("–", "&ndash;", "✓", "✗"),
    ("‘", "&lsquo;", "✓", "✗"),
    ("’", "&rsquo;", "✓", "✗"),
    ("“", "&ldquo;", "✓", "✗"),
    ("”", "&rdquo;", "✓", "✗"),
    ("•", "&bull;", "✓", "✗"),
    ("α", "&alpha;", "✓", "✗"),
    ("β", "&beta;", "✓", "✗"),
    ("π", "&pi;", "✓", "✗"),
    ("∞", "&infin;", "✓", "✗"),
    ("≠", "&ne;", "✓", "✗"),
    ("≤", "&le;", "✓", "✗"),
    ("≥", "&ge;", "✓", "✗"),
    ("→", "&rarr;", "✓", "✗"),
    ("←", "&larr;", "✓", "✗"),
    ("♠", "&spades;", "✓", "✗"),
    ("♥", "&hearts;", "✓", "✗"),
]
