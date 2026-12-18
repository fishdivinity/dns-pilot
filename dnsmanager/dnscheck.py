"""解析结果校验：直接问公共解析器，确认记录是不是真的解析出来了。

为什么不用 socket.getaddrinfo：它走 Windows 自己的解析缓存，只能查 A / AAAA，
不能指定问哪个解析器，也拿不到 TTL——而这几样恰好是「解析是否正常」要看的证据。
仓库不允许新增第三方依赖，所以这里自己拼 DNS 报文、自己解答案。

UDP 查询翻不过墙：53 端口直连被封、或代理只转发 TCP 时，同一个解析器改用它的
HTTPS 端点（DoH，RFC 8484）再问一次。requests 默认读 Windows 的「Internet 选项」
代理设置，所以这一步自动走系统代理，不用另配。

查询是流式的：每查完一条就通过 on_result 交出去，界面不用等全部结束才显示。
解析器清单、超时、规则开关都在 checkrules.py，这里只管怎么查、怎么判。

判定不收敛成「通过 / 失败」两个词：刚改完记录时缓存里还是旧值，那既不是故障，
也不代表改错了。分档说清楚，用户才知道该等，还是该改。
"""

from __future__ import annotations

import ipaddress
import random
import socket
import struct
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from urllib.request import getproxies

import requests

from .checkrules import (
    DEFAULT_TIMEOUT,
    DEFAULT_WORKERS,
    DOH_SLACK,
    DOH_TIMEOUT,
    RESOLVERS,
    RULES,
    UDP_ATTEMPTS,
    Resolver,
    canonical_line,
)
from .i18n import t
from .models import DNSRecord, fmt_line, is_enabled

MAX_PACKET = 4096
DOH_HEADERS = {"Content-Type": "application/dns-message",
               "Accept": "application/dns-message"}
# 被硬超时遗弃的 HTTPS 请求仍会占着线程与套接字；全局限量，避免多次重跑后
# 挂死的代理把本机连接和线程耗尽。
DOH_MAX_INFLIGHT = 16
_DOH_SLOTS = threading.BoundedSemaphore(DOH_MAX_INFLIGHT)
# 名额被旧校验的在途请求占满时先等一轮完整 HTTPS 时间，旧请求释放后还能接上；
# 等不到再报「繁忙」，不影响解析器本身是否可用。
DOH_WAIT = DOH_TIMEOUT + DOH_SLACK

# 只列界面里能编辑的记录类型（models.RECORD_TYPES），多一个都用不上
QTYPES = {"A": 1, "NS": 2, "CNAME": 5, "MX": 15, "TXT": 16, "AAAA": 28, "SRV": 33, "CAA": 257}

# 这些码值在 t() 里当键用，翻译表里有对应文案
RCODE_TEXT = {
    1: "格式错误（FORMERR）",
    2: "服务器故障（SERVFAIL）",
    4: "不支持的操作（NOTIMP）",
    5: "解析器拒绝（REFUSED）",
}


class QueryFailed(Exception):
    """网络层拿不到可用的回答：超时、被拒绝、报文损坏。"""


class BadName(QueryFailed):
    """这条记录本身没法查（类型不支持、域名格式不对），换哪个解析器都一样。"""


class DoHBusy(QueryFailed):
    """本机 HTTPS 并发名额已满：是本地限流，不代表解析器本身出了故障。"""


@dataclass
class Answer:
    """一次 DNS 查询的结果；transport 记下这条答案是 UDP 还是 HTTPS 拿到的。"""

    values: list[str] = field(default_factory=list)
    ttl: int = 0
    rcode: int = 0
    truncated: bool = False
    transport: str = "udp"


def encode_name(name: str) -> bytes:
    """把域名写成报文的标签序列；中文域名先转 punycode。"""
    out = bytearray()
    for label in str(name or "").strip().rstrip(".").split("."):
        try:
            raw = label.encode("idna")
        except UnicodeError as exc:
            raise BadName(t("域名格式不对：{name}", name=name)) from exc
        if not raw or len(raw) > 63:
            raise BadName(t("域名格式不对：{name}", name=name))
        out.append(len(raw))
        out += raw
    if not out:
        raise BadName(t("域名格式不对：{name}", name=name))
    out.append(0)
    return bytes(out)


def build_query(name: str, rtype: str, ident: int) -> bytes:
    """拼一个递归查询报文：RD=1，只有一个问题。"""
    qtype = QTYPES.get(str(rtype or "").upper())
    if qtype is None:
        raise BadName(t("不支持校验 {type} 类型", type=rtype))
    header = struct.pack("!HHHHHH", ident, 0x0100, 1, 0, 0, 0)
    return header + encode_name(name) + struct.pack("!HH", qtype, 1)


def read_name(packet: bytes, offset: int) -> tuple[str, int]:
    """读一个域名，返回（域名, 这个名字之后的位置）；压缩指针按 RFC 1035 解。"""
    labels: list[str] = []
    end = -1
    jumps = 0
    while True:
        if offset >= len(packet):
            raise QueryFailed(t("响应内容无法解析"))
        length = packet[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise QueryFailed(t("响应内容无法解析"))
            if end < 0:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | packet[offset + 1]
            jumps += 1
            # 指针成环是损坏报文；不设上限就是死循环
            if jumps > 32:
                raise QueryFailed(t("响应内容无法解析"))
            continue
        offset += 1
        if length == 0:
            return ".".join(labels), (end if end >= 0 else offset)
        if offset + length > len(packet):
            raise QueryFailed(t("响应内容无法解析"))
        labels.append(packet[offset:offset + length].decode("ascii", "replace"))
        offset += length


def rdata_text(rtype: int, packet: bytes, offset: int, length: int) -> str:
    """把一条答案的 rdata 写成界面上能直接对比的文字。"""
    data = packet[offset:offset + length]
    try:
        if rtype == 1 and length == 4:
            return socket.inet_ntop(socket.AF_INET, data)
        if rtype == 28 and length == 16:
            return socket.inet_ntop(socket.AF_INET6, data)
        if rtype in (2, 5):
            return read_name(packet, offset)[0] or "."
        if rtype == 15:
            (preference,) = struct.unpack("!H", data[:2])
            target = read_name(packet, offset + 2)[0] or "."
            return f"{preference} {target}"
        if rtype == 33:
            priority, weight, port = struct.unpack("!HHH", data[:6])
            target = read_name(packet, offset + 6)[0] or "."
            return f"{priority} {weight} {port} {target}"
        if rtype == 257:
            flags = data[0]
            tag_length = data[1]
            tag = data[2:2 + tag_length].decode("ascii", "replace")
            value = data[2 + tag_length:].decode("utf-8", "replace")
            return f"{flags} {tag} {value}"
    except (struct.error, IndexError, OSError) as exc:
        raise QueryFailed(t("响应内容无法解析")) from exc
    if rtype == 16:
        # TXT 是一串带长度前缀的字符段，合起来才是完整的一条值。UTF-8 多字节
        # 字符可能跨段，必须先拼原始字节再解码，不能逐段 decode。
        chunks = bytearray()
        index = 0
        while index < length:
            size = data[index]
            end = index + 1 + size
            if end > length:
                raise QueryFailed(t("响应内容无法解析"))
            chunks += data[index + 1:end]
            index = end
        return bytes(chunks).decode("utf-8", "replace")
    return data.hex()


def parse_response(packet: bytes, qtype: int,
                   expected_name: str | None = None) -> Answer:
    """解出 rcode 与该类型的答案；CNAME 链只取目标类型本身。

    只接受对本次问题的回答（QR=1、标准查询、恰好一个问题且类型一致），
    答案只认问题名或它经 CNAME 链到达的名字，附加段或无关属主的值不算。
    """
    if len(packet) < 12:
        raise QueryFailed(t("响应内容无法解析"))
    _ident, flags, qdcount, ancount = struct.unpack("!HHHH", packet[:8])
    if not flags & 0x8000 or (flags >> 11) & 0xF or qdcount != 1:
        raise QueryFailed(t("响应内容无法解析"))
    question_name, offset = read_name(packet, 12)
    if offset + 4 > len(packet):
        raise QueryFailed(t("响应内容无法解析"))
    question_type, _question_class = struct.unpack("!HH", packet[offset:offset + 4])
    if question_type != qtype:
        raise QueryFailed(t("响应内容无法解析"))
    offset += 4
    answer = Answer(rcode=flags & 0x000F, truncated=bool(flags & 0x0200))
    records: list[tuple[str, int, int, str | None]] = []
    for _ in range(ancount):
        owner, offset = read_name(packet, offset)
        if offset + 10 > len(packet):
            raise QueryFailed(t("响应内容无法解析"))
        rtype, _rclass, ttl, rdlength = struct.unpack("!HHIH", packet[offset:offset + 10])
        offset += 10
        if offset + rdlength > len(packet):
            raise QueryFailed(t("响应内容无法解析"))
        text = rdata_text(rtype, packet, offset, rdlength) if rtype in (qtype, 5) else None
        records.append((owner, rtype, ttl, text))
        offset += rdlength
    allowed = {normalize(expected_name or question_name)}
    changed = True
    while changed:
        changed = False
        for owner, rtype, _ttl, text in records:
            if rtype == 5 and text is not None and normalize(owner) in allowed:
                target = normalize(text)
                if target not in allowed:
                    allowed.add(target)
                    changed = True
    shortest_ttl: int | None = None
    for owner, rtype, ttl, text in records:
        if rtype == qtype and text is not None and normalize(owner) in allowed:
            answer.values.append(text)
            shortest_ttl = ttl if shortest_ttl is None else min(shortest_ttl, ttl)
    if shortest_ttl is not None:
        answer.ttl = shortest_ttl
    return answer


def _check(packet: bytes, data: bytes) -> Answer:
    """校验收到的报文是不是这次查询的回答。"""
    if len(data) < 12:
        raise QueryFailed(t("响应内容无法解析"))
    want_id = struct.unpack("!H", packet[:2])[0]
    got_id, flags, qdcount, _ancount = struct.unpack("!HHHH", data[:8])
    if got_id != want_id:
        # ID 对不上：多线程同时在查时串包，或对方的回答被中间设备改了
        raise QueryFailed(t("响应内容无法解析"))
    if not flags & 0x8000 or (flags >> 11) & 0xF or qdcount != 1:
        raise QueryFailed(t("响应内容无法解析"))
    want_name, want_offset = read_name(packet, 12)
    if want_offset + 4 > len(packet):
        raise QueryFailed(t("响应内容无法解析"))
    qtype, qclass = struct.unpack("!HH", packet[want_offset:want_offset + 4])
    got_name, got_offset = read_name(data, 12)
    if got_offset + 4 > len(data):
        raise QueryFailed(t("响应内容无法解析"))
    got_type, got_class = struct.unpack("!HH", data[got_offset:got_offset + 4])
    if (normalize(got_name) != normalize(want_name) or got_type != qtype
            or got_class != qclass):
        raise QueryFailed(t("响应内容无法解析"))
    return parse_response(data, qtype, expected_name=want_name)


def _recv(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(size - len(chunks))
        if not chunk:
            raise QueryFailed(t("响应内容无法解析"))
        chunks += chunk
    return bytes(chunks)


def _udp_once(packet: bytes, address: str, timeout: float) -> bytes:
    """发一次 UDP 查询，返回收到的报文。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        # 连接的 UDP 由内核只收来自该解析器的报文，别的地址同 ID 的包不会交上来
        sock.connect((address, 53))
        sock.send(packet)
        return sock.recv(MAX_PACKET)


def _exchange_udp(packet: bytes, address: str, timeout: float) -> Answer:
    """发一次 UDP 查询；超时就重发。

    单包丢失在这类链路上很常见（实测同一条查询十次里会有一两次没回音），重发一次
    就能自愈；真正不通的解析器连续失败到阈值后本轮不再逐条等（见 _RetryGuard）。
    """
    for attempt in range(UDP_ATTEMPTS):
        try:
            data = _udp_once(packet, address, timeout)
        except TimeoutError as exc:
            if attempt + 1 >= UDP_ATTEMPTS:
                raise QueryFailed(t("查询超时（{address}）", address=address)) from exc
            continue
        except OSError as exc:
            # 端口不通、被拒绝：重发也一样，别浪费时间
            raise QueryFailed(t("连不上解析器 {address}：{message}", address=address,
                                message=exc)) from exc
        return _check(packet, data)
    raise QueryFailed(t("查询超时（{address}）", address=address))


def _exchange_tcp(packet: bytes, address: str, timeout: float) -> Answer:
    """UDP 答案被截断时改走 TCP——大 TXT、长 CNAME 链只有这条路能拿全。"""
    try:
        with socket.create_connection((address, 53), timeout=timeout) as sock:
            sock.sendall(struct.pack("!H", len(packet)) + packet)
            (size,) = struct.unpack("!H", _recv(sock, 2))
            data = _recv(sock, size)
    except TimeoutError as exc:
        raise QueryFailed(t("查询超时（{address}）", address=address)) from exc
    except OSError as exc:
        raise QueryFailed(t("连不上解析器 {address}：{message}", address=address,
                            message=exc)) from exc
    return _check(packet, data)


def _fallback_to_doh(packet: bytes, resolver: Resolver,
                     cause: QueryFailed) -> Answer:
    if not resolver.doh:
        raise cause
    try:
        return _exchange_doh(packet, resolver)
    except QueryFailed as doh_error:
        raise doh_error from cause


def query(name: str, rtype: str, resolver: Resolver,
          timeout: float = DEFAULT_TIMEOUT) -> Answer:
    """向一个解析器问一条记录：先 UDP，截断走 TCP；失败且支持 HTTPS 时再走 DoH。"""
    ident = random.randrange(0x10000)
    packet = build_query(name, rtype, ident)
    try:
        answer = _exchange_udp(packet, resolver.address, timeout)
    except QueryFailed as udp_error:
        # UDP 走不过去多半是被墙或 53 被封；HTTPS 端点能借助系统代理绕开
        return _fallback_to_doh(packet, resolver, udp_error)
    if answer.truncated:
        try:
            answer = _exchange_tcp(packet, resolver.address, timeout)
        except QueryFailed as tcp_error:
            return _fallback_to_doh(packet, resolver, tcp_error)
    return answer


def _redact_proxy(url: str) -> str:
    """去掉代理 URL 里的 userinfo，错误文案会显示并进入可复制的结果。"""
    scheme, sep, rest = url.partition("://")
    if not sep:
        scheme, rest = "", url
    authority, slash, tail = rest.partition("/")
    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    return f"{scheme}{sep}{authority}{slash}{tail}"


def system_proxy() -> str:
    """系统代理（Windows「Internet 选项」里那个），没配就是空串。

    requests 默认 trust_env，本来就会按这个设置走；这里单独取出来只为把地址写进
    错误提示——「代理连不上」和「域名没解析出来」是两回事，得能分清。展示前
    去掉 userinfo，代理凭据不能跟着错误截图或复制结果泄露。
    """
    proxies = getproxies()
    return _redact_proxy(str(proxies.get("https") or proxies.get("http") or ""))


def _short(text: object, limit: int = 120) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _exchange_doh(packet: bytes, resolver: Resolver) -> Answer:
    """走 HTTPS 问同一条记录。

    跟 UDP 用同一份报文（RFC 8484 的 wireformat），所以解出来的值、TTL 与 UDP
    完全一致，判定逻辑不用分两套。

    requests 的 timeout 只约束单次读写；代理把连接挂住时它会一直等下去（实测有过
    60 秒还不返回），所以再套一层硬超时——超时就当这条路不通。被遗弃的请求在
    返回前一直占着名额，名额用尽就快速失败，不无限起线程。
    """
    if not _DOH_SLOTS.acquire(timeout=DOH_WAIT):
        raise DoHBusy(t("HTTPS 查询繁忙（{label}），请稍后重试", label=resolver.label))
    outcome: dict[str, BaseException | requests.Response] = {}
    finished = threading.Event()

    def request() -> None:
        try:
            outcome["response"] = requests.post(resolver.doh, data=packet,
                                                headers=DOH_HEADERS, timeout=DOH_TIMEOUT)
        except Exception as exc:        # 异常原样带回，到下面再分类成提示
            outcome["error"] = exc
        finally:
            _DOH_SLOTS.release()
            finished.set()

    try:
        threading.Thread(target=request, daemon=True).start()
    except BaseException:
        _DOH_SLOTS.release()
        raise
    if not finished.wait(DOH_TIMEOUT + DOH_SLACK):
        raise QueryFailed(t("HTTPS 查询超时（{label}）", label=resolver.label))

    error = outcome.get("error")
    if isinstance(error, requests.exceptions.ProxyError):
        raise QueryFailed(t("系统代理 {proxy} 连不上，HTTPS 查询无法进行",
                            proxy=system_proxy())) from error
    if isinstance(error, requests.exceptions.SSLError):
        # 代理规则把 DoH 域名放进直连名单时就是这个症状：隧道建好了，TLS 被掐断
        raise QueryFailed(t("HTTPS 握手失败（{label}），代理规则可能把它走了直连",
                            label=resolver.label)) from error
    if isinstance(error, requests.exceptions.Timeout):
        raise QueryFailed(t("HTTPS 查询超时（{label}）", label=resolver.label)) from error
    if isinstance(error, BaseException):
        raise QueryFailed(t("HTTPS 查询失败（{label}）：{message}", label=resolver.label,
                            message=_short(error))) from error

    response = outcome.get("response")
    if not isinstance(response, requests.Response):
        raise QueryFailed(t("响应内容无法解析"))
    if response.status_code != 200:
        raise QueryFailed(t("HTTPS 查询失败（{label}）：HTTP {status}",
                            label=resolver.label, status=response.status_code))
    answer = _check(packet, response.content)
    answer.transport = "doh"
    return answer


def normalize(text: str) -> str:
    """比较用的规范形：小写、折叠空白、去掉每个 token 末尾的点。

    CNAME / SRV / CAA 的答案末尾带点，记录里存的不带；MX 的答案前面还多一个
    优先级。按 token 归一后这些差异都不会造成误判。
    """
    return " ".join(token.rstrip(".").lower() for token in str(text or "").split())


def _match_ip(want: str, values: list[str]) -> bool:
    try:
        want_ip = ipaddress.ip_address(want)
    except ValueError:
        return False
    for value in values:
        try:
            if ipaddress.ip_address(str(value).strip()) == want_ip:
                return True
        except ValueError:
            continue
    return False


def _match_mx(want: str, priority: int | None, values: list[str]) -> bool:
    host = normalize(want)
    for value in values:
        # 自己拆 token：根目标「.」规范化后是空串，用 normalize 再 split 会把
        # 最后的空 token 吃掉，Null MX 的「0 .」就对不上了
        tokens = [token.rstrip(".").lower() for token in str(value or "").split()]
        if len(tokens) < 2 or tokens[-1] != host:
            continue
        if (priority is not None and tokens[0].isdigit()
                and int(tokens[0]) != int(priority)):
            continue
        return True
    return False


def matches(record: DNSRecord, values: list[str]) -> bool:
    """解析器返回的答案里有没有这条记录期望的值。"""
    rtype = str(record.rtype or "").upper()
    want = str(record.value or "").strip()
    if not want or not values:
        return False
    if rtype in ("A", "AAAA"):
        return _match_ip(want, values)
    if rtype == "MX":
        return _match_mx(want, record.priority, values)
    if rtype == "TXT":
        # TXT 是自由文本，大小写和空格都有意义（与 models.same_value 一个口径）
        return any(str(value).strip() == want for value in values)
    return any(normalize(value) == normalize(want) for value in values)


@dataclass
class CheckResult:
    """一条记录在一个解析器（或离线规则）上的结果。"""

    record: DNSRecord
    resolver: Resolver | None      # 离线规则没有对应的解析器
    status: str                    # ok / mismatch / missing / error / paused / warn / bad
    values: list[str] = field(default_factory=list)
    ttl: int = 0
    message: str = ""
    transport: str = "udp"         # udp / doh：这条答案是从哪条路问出来的
    attempted: bool = True         # 熔断跳过、没有真正发出的查询为 False
    # error 行的来源：network（传输/报文失败）、busy（本地 DoH 名额满）、
    # rcode（解析器回了错误码）、local（本地就不支持查）、internal（意外异常）
    failure: str = "network"

    @property
    def display(self) -> str:
        return "、".join(str(value) for value in self.values) or self.message or "-"


@dataclass
class Report:
    """一次校验的完整结果：记录 × 解析器、离线规则问题，外加域名当前挂的 NS。"""

    records: list[DNSRecord]
    results: list[CheckResult]
    nameservers: list[str] = field(default_factory=list)
    rules: list[CheckResult] = field(default_factory=list)

    def results_for(self, record: DNSRecord) -> list[CheckResult]:
        # 按值比而不是按对象身份：调用方可能拿着一条等价的新记录来问结果
        return [item for item in self.results if item.record == record]

    def verdict_for(self, record: DNSRecord) -> str:
        """结论只取基准解析器的结果。

        运营商 DNS 标了 reference：它们会劫持不存在的域名、一省的地址也代表不了
        整个运营商，拿它下结论只会把「配错了」和「运营商缓存/劫持」混在一起。
        """
        items = self.results_for(record)
        base = [item for item in items
                if item.resolver is not None and not item.resolver.reference]
        return _verdict([item.status for item in (base or items)])

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self.records:
            verdict = self.verdict_for(record)
            counts[verdict] = counts.get(verdict, 0) + 1
        return counts

    @property
    def failed_queries(self) -> int:
        """没拿到回答的查询次数（解析器不通、超时、本地 HTTPS 名额满），用来提醒结论的覆盖面。

        参考组不算：它们本就不参与结论，不通也不影响「覆盖了哪几个基准」；
        熔断后直接复用的行、本地不支持的类型没有发包，RCODE 错误则是解析器
        已经回了话，这些都不能冒充「没响应」。
        """
        return sum(1 for item in self.results
                   if item.status == "error" and item.attempted
                   and item.failure in ("network", "busy")
                   and (item.resolver is None or not item.resolver.reference))

    @property
    def verdict(self) -> str:
        return _verdict([self.verdict_for(record) for record in self.records])


def _verdict(states: list[str]) -> str:
    """把一组状态收敛成一个结论：只要有一条对不上，就不能说正常。

    查不到回答（error）先摘掉再判：那是本机到解析器的网络问题，不是域名的
    解析结果。留着它会让「1.1.1.1 被墙」这种环境问题把每条记录都判成不正常。
    """
    if not states:
        return "error"
    if all(state == "paused" for state in states):
        return "paused"
    usable = [state for state in states if state not in ("error", "paused")]
    if not usable:
        return "error"
    if all(state in ("ok", "proxied") for state in usable):
        return "ok"
    if "ok" in usable or "proxied" in usable or "partial" in usable:
        # 一部分解析器已经拿到新值，剩下的还揣着旧缓存
        return "partial"
    if "mismatch" in usable:
        return "mismatch"
    if "missing" in usable:
        return "missing"
    return "error"


class _RetryGuard:
    """同一轮校验里，某个解析器连续几次失败后，后面的记录就别再逐条重试。

    批量时的关键：20 条记录 × 2 个被墙的解析器，每条都要先等 2 秒 UDP 超时、
    再等几秒 HTTPS 握手失败，用户得干等好几分钟。连续几次失败后记住原因，其余
    记录直接填同一条原因——等待时间省下来。

    但单次失败可能是瞬时丢包/限流/坏包，不能代表整个解析器不通：要连续
    FAILURE_THRESHOLD 次失败才熔断，中途只要收到有效回答就清零。

    并发下「连续」还要看仍在路上的请求：失败数刚到阈值时如果还有请求没回来，
    先不让后面的任务跳过，等在途请求落地——里面只要有一条成功，这次熔断就
    不成立；全部失败才真正短路后面的查询。
    """

    FAILURE_THRESHOLD = 3

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._dead: dict[str, str] = {}
        self._failures: dict[str, int] = {}
        self._active: dict[str, int] = {}
        self._pending: dict[str, str] = {}

    def failure(self, resolver: Resolver) -> str | None:
        with self._cond:
            return self._dead.get(resolver.address)

    def enter(self, resolver: Resolver,
              cancel: threading.Event | None = None) -> tuple[bool, str]:
        """开始一次查询；返回（是否放行, 不放行的原因）。

        原因为空表示被取消，由调用方按取消处理。
        """
        address = resolver.address
        with self._cond:
            while True:
                if cancel is not None and cancel.is_set():
                    return False, ""
                if address in self._dead:
                    return False, self._dead[address]
                if address not in self._pending:
                    self._active[address] = self._active.get(address, 0) + 1
                    return True, ""
                # 失败数到阈值了，但还有同解析器的请求在途：等它们结束再定
                self._cond.wait(0.05)

    def note_failure(self, resolver: Resolver, message: str) -> None:
        with self._cond:
            self._record_failure(resolver.address, message)
            self._settle(resolver.address)
            self._cond.notify_all()

    def note_success(self, resolver: Resolver) -> None:
        with self._cond:
            self._failures.pop(resolver.address, None)
            self._dead.pop(resolver.address, None)
            self._pending.pop(resolver.address, None)
            self._cond.notify_all()

    def leave_success(self, resolver: Resolver) -> None:
        with self._cond:
            self._finish(resolver.address)
            self._failures.pop(resolver.address, None)
            self._dead.pop(resolver.address, None)
            self._pending.pop(resolver.address, None)
            self._cond.notify_all()

    def leave_failure(self, resolver: Resolver, message: str) -> None:
        with self._cond:
            self._finish(resolver.address)
            self._record_failure(resolver.address, message)
            self._settle(resolver.address)
            self._cond.notify_all()

    def leave_neutral(self, resolver: Resolver) -> None:
        """本地问题（类型不支持、名额繁忙）既不算成功也不推进熔断计数。"""
        with self._cond:
            self._finish(resolver.address)
            self._settle(resolver.address)
            self._cond.notify_all()

    def _finish(self, address: str) -> None:
        active = self._active.get(address, 0) - 1
        if active > 0:
            self._active[address] = active
        else:
            self._active.pop(address, None)

    def _record_failure(self, address: str, message: str) -> None:
        if address in self._dead:
            return
        count = self._failures.get(address, 0) + 1
        self._failures[address] = count
        if count >= self.FAILURE_THRESHOLD:
            self._pending[address] = message

    def _settle(self, address: str) -> None:
        if self._active.get(address, 0) > 0:
            return
        message = self._pending.pop(address, None)
        if message is None:
            return
        if address not in self._dead and self._failures.get(address, 0) >= self.FAILURE_THRESHOLD:
            self._dead[address] = message
            self._failures.pop(address, None)


def _check_one(record: DNSRecord, resolver: Resolver, timeout: float,
               guard: _RetryGuard | None = None,
               cancel: threading.Event | None = None) -> CheckResult:
    if cancel is not None and cancel.is_set():
        return CheckResult(record, resolver, "error", message=t("校验已取消"),
                           attempted=False, failure="cancelled")
    if guard is not None:
        allowed, reason = guard.enter(resolver, cancel)
        if not allowed:
            if not reason:
                return CheckResult(record, resolver, "error", message=t("校验已取消"),
                                   attempted=False, failure="cancelled")
            # 这一轮里它已连续失败到熔断，别再花几秒验证一次
            return CheckResult(record, resolver, "error", message=reason, attempted=False)
    try:
        answer = query(record.fqdn, record.rtype, resolver, timeout)
    except BadName as exc:          # 记录本身的问题，换哪个解析器都一样
        # 压根没发包：不计入「没响应」，也不该触发解析器熔断
        if guard is not None:
            guard.leave_neutral(resolver)
        return CheckResult(record, resolver, "error", message=str(exc),
                           attempted=False, failure="local")
    except DoHBusy as exc:          # 本地名额满，不是解析器的故障
        if guard is not None:
            guard.leave_neutral(resolver)
        return CheckResult(record, resolver, "error", message=str(exc), failure="busy")
    except QueryFailed as exc:
        if guard is not None:
            guard.leave_failure(resolver, str(exc))
        return CheckResult(record, resolver, "error", message=str(exc))
    except Exception as exc:        # 畸形报文不该毁掉整次校验
        if guard is not None:
            guard.leave_neutral(resolver)
        return CheckResult(record, resolver, "error",
                           message=f"{type(exc).__name__}: {exc}", failure="internal")
    if guard is not None:
        guard.leave_success(resolver)
    if answer.rcode == 3:
        return CheckResult(record, resolver, "missing", message=t("域名不存在（NXDOMAIN）"))
    if answer.rcode:
        message = RCODE_TEXT.get(answer.rcode)
        return CheckResult(record, resolver, "error",
                           message=t(message) if message else
                           t("查询失败（rcode {rcode}）", rcode=answer.rcode),
                           failure="rcode")
    if record.extra.get("proxied"):
        # Cloudflare 橙色云返回边缘地址（展平的 CNAME 甚至可能没有同类型答案），
        # 拿它和记录里填的源站值比必然「不符」，只能确认这个域名能解析
        return CheckResult(record, resolver, "proxied", answer.values, answer.ttl,
                           message=t("已代理，不直接比对源站值"),
                           transport=answer.transport)
    if not answer.values:
        return CheckResult(record, resolver, "missing", message=t("没有该类型的记录"))
    status = "ok" if matches(record, answer.values) else "mismatch"
    return CheckResult(record, resolver, status, answer.values, answer.ttl,
                       transport=answer.transport)


def list_nameservers(domain: str, resolver: Resolver | None = None,
                     timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """域名当前托管在哪几个 NS 上；查不到就返回空，不影响校验结论。

    不写死用哪个解析器：用户可以在设置里停用任何一个内置节点，所以由调用方从
    本次启用清单里挑一个基准传进来。
    """
    if resolver is None:
        resolver = next((item for item in RESOLVERS if not item.reference), RESOLVERS[0])
    try:
        answer = query(domain, "NS", resolver, timeout)
    except QueryFailed:
        return []
    return sorted(answer.values)


def _rule_root_cname(record: DNSRecord, _domain: list[DNSRecord]):
    if record.rtype.upper() != "CNAME" or record.rr != "@":
        return None
    return "bad", t("根域名不能用 CNAME，多数解析商会忽略这条记录")


def _rule_cname_conflict(record: DNSRecord, domain: list[DNSRecord]):
    if record.rtype.upper() != "CNAME":
        return None
    name = record.rr.lower()
    others = sorted({other.rtype.upper() for other in domain
                     if other is not record and other.rr.lower() == name
                     and other.rtype.upper() != "CNAME"})
    if not others:
        return None
    return "bad", t("同一主机记录上还有 {types}，CNAME 不能与其它类型共存",
                    types="、".join(others))


def _rule_invalid_value(record: DNSRecord, _domain: list[DNSRecord]):
    rtype = record.rtype.upper()
    value = str(record.value or "").strip()
    if not value:
        return "bad", t("记录值是空的")
    if rtype == "MX" and value == ".":
        # RFC 7505 Null MX：优先级 0、目标根域名，表示该域名不收邮件
        if record.priority not in (None, 0):
            return "bad", t("Null MX（记录值为 .）的优先级必须为 0")
        return None
    if rtype in ("A", "AAAA"):
        address_type = ipaddress.IPv4Address if rtype == "A" else ipaddress.IPv6Address
        try:
            address_type(value)
        except ValueError:
            return "bad", t("记录值 {value} 不是合法的 IP 地址", value=value)
        return None
    if rtype in ("CNAME", "NS", "MX") and (" " in value or "/" in value
                                           or "." not in value.rstrip(".")):
        return "bad", t("记录值 {value} 不像一个域名", value=value)
    return None


_RULE_CHECKS = {
    "root_cname": _rule_root_cname,
    "cname_conflict": _rule_cname_conflict,
    "invalid_value": _rule_invalid_value,
}


def _line_gaps(records: list[DNSRecord],
               domain_records: list[DNSRecord]) -> list[CheckResult]:
    """配了电信 / 联通这些线路，却没有同键的默认线路：其它网络会解析不到。"""
    groups: dict[tuple[str, str], list[DNSRecord]] = {}
    for record in records:
        if not is_enabled(record.status):
            continue
        groups.setdefault((record.rr.lower(), record.rtype.upper()), []).append(record)
    problems: list[CheckResult] = []
    for (rr, rtype), group in groups.items():
        if any(canonical_line(record.line) == "默认" for record in group):
            continue
        # 只选中其中几条时，全量记录里有默认线路就不该报
        if any(is_enabled(record.status) and canonical_line(record.line) == "默认"
               and record.rr.lower() == rr and record.rtype.upper() == rtype
               for record in domain_records):
            continue
        lines = "、".join(sorted({fmt_line(record.line) for record in group}))
        problems.append(CheckResult(
            group[0], None, "warn",
            message=t("「{host}」只配了 {lines} 线路，没有默认线路，其它网络会解析不到",
                      host=group[0].fqdn, lines=lines)))
    return problems


def check_rules(records: Iterable[DNSRecord],
                domain_records: Iterable[DNSRecord]) -> list[CheckResult]:
    """不看网络的配置检查：只产出「有问题」的行，没问题就不占地方。

    domain_records 是整个域名的记录，不只是选中的这些：同名冲突、缺默认线路
    这类判断看的是全量，只看选中行会把「明明有 A 记录」判成冲突。
    """
    items = list(records)
    everything = list(domain_records)
    problems: list[CheckResult] = []
    for rule_id in RULES:
        rule = _RULE_CHECKS.get(rule_id)
        if rule is None:
            continue
        for record in items:
            hit = rule(record, everything)
            if hit is not None:
                status, message = hit
                problems.append(CheckResult(record, None, status, message=message))
    if "line_without_default" in RULES:
        problems.extend(_line_gaps(items, everything))
    return problems


def check_records(records: Iterable[DNSRecord], resolvers: Iterable[Resolver] = RESOLVERS,
                  timeout: float = DEFAULT_TIMEOUT, workers: int = DEFAULT_WORKERS,
                  progress: Callable[[int, int], None] | None = None,
                  on_result: Callable[[CheckResult], None] | None = None,
                  domain_records: Iterable[DNSRecord] | None = None,
                  cancel: threading.Event | None = None) -> Report:
    """把「记录 × 解析器」全查一遍，逐条给结论。

    on_result 每查完一条就回调一次，界面据此边查边显示。它会被工作线程调用，
    回调方自己负责把结果切回界面线程。

    domain_records 用来看「整个域名还有什么记录」，缺省时只看传进来的这些。

    cancel 由对话框关闭时置位：不再发出新查询，已在请求里的等各自超时结束。

    暂停的记录不去查：它本来就解析不出来，查了只会得到一串「查不到」，
    把真正的故障淹掉。
    """
    items = list(records)
    servers = list(resolvers)
    everything = list(domain_records) if domain_records is not None else items
    rules = check_rules(items, everything)
    for item in rules:
        if on_result is not None:
            on_result(item)

    tasks = [(record, resolver) for record in items for resolver in servers]
    total = max(len(tasks), 1)
    done = 0
    results: list[CheckResult] = []

    def collect(item: CheckResult) -> None:
        nonlocal done
        results.append(item)
        done += 1
        if on_result is not None:
            on_result(item)
        if progress is not None:
            progress(done, total)

    for record, resolver in tasks:
        if not is_enabled(record.status):
            collect(CheckResult(record, resolver, "paused", message=t("记录已暂停")))
    todo = [(record, resolver) for record, resolver in tasks if is_enabled(record.status)]
    if todo:
        guard = _RetryGuard()
        pool = ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo))))
        futures = []
        try:
            for record, resolver in todo:
                if cancel is not None and cancel.is_set():
                    break
                futures.append(pool.submit(_check_one, record, resolver, timeout,
                                           guard, cancel))
            for future in as_completed(futures):
                if cancel is not None and cancel.is_set():
                    break
                collect(future.result())
        finally:
            # 取消时丢掉还没开始的排队任务；在途请求受各自的硬超时约束
            pool.shutdown(wait=True, cancel_futures=cancel is not None and cancel.is_set())
    # 结果按「记录 → 解析器」的固定顺序排好，不能跟着线程完成的先后跳
    order = {(id(record), resolver.address): index
             for index, (record, resolver) in enumerate(tasks)}
    results.sort(key=lambda item: order.get(
        (id(item.record), item.resolver.address if item.resolver else ""), len(order)))
    # NS 交给本次启用清单里的一个基准解析器查；写死 RESOLVERS[0] 在用户停用它时会失效。
    # 参考组会受省级缓存/劫持影响，排在基准后面当兜底。
    ns_resolver = next((item for item in servers if not item.reference),
                       servers[0] if servers else None)
    stopped = cancel is not None and cancel.is_set()
    nameservers = (list_nameservers(items[0].domain, ns_resolver, timeout=timeout)
                   if items and not stopped else [])
    return Report(items, results, nameservers, rules)
