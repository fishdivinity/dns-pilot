"""解析校验的配置：内置哪些解析器、用户启用了哪些、等多久、开哪些检查。

单独放一个文件，是为了改检查项时不用翻查询代码用。刻意用 Python 而不是 JSON：
界面文案必须是 t("…") 字面量，scripts/static_checks.py 才查得到漏翻的键；JSON
里的中文既进不了翻译表，打包时还得单独登记成 datas 资源。

内置地址只收厂商官网 / 运营商官网能查到的节点，来源写在 source 里；网上转抄的
「各省 DNS 大全」不进目录，用户要测自己省市的节点就在设置里自定义添加。
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .models import ALIYUN_LABEL_BY_LINE, LINE_LABELS


@dataclass(frozen=True)
class Resolver:
    """一个可以问的解析器；doh 是它的 HTTPS 查询地址（RFC 8484）。

    reference 标成「参考组」：结果照常显示，但不参与「解析是否正常」的结论。
    运营商 DNS 就属于这一类——它们会劫持不存在的域名、各省一套，拿它当基准会
    把「配错了」和「运营商缓存/劫持」混成一件事。

    line 是它能代表哪条线路的视角：公共解析器是「默认」或「海外」，运营商节点
    按所属运营商填「电信 / 联通 / 移动」。推荐补测只看这个字段，不猜网络。
    """

    address: str
    label: str
    doh: str = ""
    reference: bool = False
    line: str = "默认"
    source: str = ""             # 官方来源链接；自定义解析器为空
    custom: bool = False
    default_on: bool = True      # 没有保存过设置时是否默认启用


# 默认启用的 8 个放在前面，新增的排在后面（默认不启用）：
# - 国内公共：阿里、腾讯、114 是默认基准；百度、CNNIC、火山引擎是新加入的候选。
# - 海外公共：Google、Cloudflare 各留一个，解析结果不一致时能看出是全网没传播完
#   还是某个解析器缓存太旧。
# - 运营商参考：现有 3 个是历史保留；山东电信、山西电信有运营商官网页面佐证。
BUILTIN_RESOLVERS = (
    Resolver("223.5.5.5", "阿里云公共 DNS", "https://dns.alidns.com/dns-query",
             source="https://www.alidns.com/"),
    Resolver("119.29.29.29", "腾讯云公共 DNS", "https://doh.pub/dns-query",
             source="https://cloud.tencent.com/document/product/302/110786"),
    Resolver("114.114.114.114", "114 DNS", source="https://www.114dns.com/"),
    Resolver("8.8.8.8", "Google DNS", "https://dns.google/dns-query",
             line="海外", source="https://developers.google.com/speed/public-dns/docs/using"),
    Resolver("1.1.1.1", "Cloudflare DNS", "https://cloudflare-dns.com/dns-query",
             line="海外", source="https://developers.cloudflare.com/1.1.1.1/"),
    # 运营商递归 DNS：省级部署、一家一套，没有 DoH，还会把不存在的域名指到劫持页。
    # 它们的用处是「看某省某运营商的视角」——线路记录（电信/联通/移动）只能这么验，
    # 公共解析器看到的永远是默认线路。名字里不写「参考」：表格里这几行的名字用灰字，
    # 图例统一解释（见 VerifyDialog）。
    Resolver("202.96.128.86", "广东电信 DNS", reference=True, line="电信"),
    Resolver("202.106.0.20", "北京联通 DNS", reference=True, line="联通"),
    Resolver(
        "221.131.143.69", "江苏移动 DNS", reference=True, line="移动",
        source="http://wap.js.10086.cn/userfiles/page/zzpzDetail.html?questionId=22"),
    # 下面这些是后来加入的内置候选，默认不启用；每个都能在官网查到地址。
    Resolver("180.76.76.76", "百度公共 DNS", default_on=False,
             source="http://dudns.baidu.com/domain/register"),
    Resolver("1.2.4.8", "CNNIC SDNS", default_on=False,
             source="https://www2.cnnic.cn/n4/2022/0829/c32-10038.html"),
    # 火山引擎官方 FAQ 写明只支持 UDP / TCP，没有 DoH / DoT，所以 doh 留空。
    Resolver("180.184.1.1", "火山引擎公共 DNS", default_on=False,
             source="https://www.volcengine.com/docs/6758/176871?lang=zh"),
    # 山东电信按地市分两组主备，219.146.1.66 是济南等 10 地市的主用节点。
    Resolver("219.146.1.66", "山东电信 DNS", reference=True, line="电信",
             default_on=False, source="http://sd.189.cn/selfservice/fault/common_prob"),
    Resolver("219.135.149.188", "山西电信 DNS", reference=True, line="电信",
             default_on=False, source="https://www.189.cn/sx/support/kdkhfwzn.pdf"),
)

# 兼容旧名字：dnscheck / VerifyDialog 的默认参数还叫 RESOLVERS，指的仍是整份内置目录。
RESOLVERS = BUILTIN_RESOLVERS


def default_enabled_addresses() -> list[str]:
    return [resolver.address for resolver in BUILTIN_RESOLVERS if resolver.default_on]


def canonical_line(line: object) -> str:
    """把记录里的线路折成 LINE_LABELS 里的中文名：比较和推荐都不该跟着界面语言变。"""
    code = str(line or "默认").strip() or "默认"
    return ALIYUN_LABEL_BY_LINE.get(code, code)


@dataclass
class ResolverSettings:
    """用户在设置里勾了什么、加了哪些自定义解析器；写进 config.json 的 resolvers 字段。"""

    enabled: set[str] = field(default_factory=lambda: set(default_enabled_addresses()))
    custom: list[Resolver] = field(default_factory=list)

    def active(self) -> list[Resolver]:
        builtins = [resolver for resolver in BUILTIN_RESOLVERS if resolver.address in self.enabled]
        extras = [resolver for resolver in self.custom if resolver.address in self.enabled]
        return builtins + extras

    def to_config(self) -> dict:
        return {
            "enabled": [resolver.address for resolver in self.active()],
            "custom": [
                {"label": resolver.label, "address": resolver.address,
                 "doh": resolver.doh, "reference": resolver.reference,
                 "line": resolver.line}
                for resolver in self.custom
            ],
        }


def _valid_doh(url: str) -> bool:
    if not url:
        return True
    parsed = urlparse(url)
    return parsed.scheme == "https" and bool(parsed.netloc)


def resolver_from_config(item: object) -> Resolver | None:
    """解析 config.json 里的一条自定义解析器；坏条目返回 None，不让手改坏的配置拖垮启动。"""
    if not isinstance(item, dict):
        return None
    address = str(item.get("address") or "").strip()
    try:
        ipaddress.IPv4Address(address)
    except ValueError:
        return None
    label = str(item.get("label") or "").strip() or address
    doh = str(item.get("doh") or "").strip()
    if not _valid_doh(doh):
        doh = ""
    line = canonical_line(item.get("line"))
    if line not in LINE_LABELS:
        line = "默认"
    return Resolver(address, label, doh, bool(item.get("reference", False)), line,
                    source="", custom=True, default_on=False)


def load_resolver_settings(raw: object) -> ResolverSettings:
    """读配置里的 resolvers 段；没存过（老配置）就用内置的默认启用集。"""
    if not isinstance(raw, dict):
        return ResolverSettings()
    known = {resolver.address for resolver in BUILTIN_RESOLVERS}
    custom: list[Resolver] = []
    items = raw.get("custom")
    if isinstance(items, list):
        for item in items:
            resolver = resolver_from_config(item)
            if resolver is None or resolver.address in known:
                continue
            known.add(resolver.address)
            custom.append(resolver)
    enabled_raw = raw.get("enabled")
    if isinstance(enabled_raw, list):
        enabled = {str(address) for address in enabled_raw if str(address) in known}
    else:
        enabled = set(default_enabled_addresses())
    settings = ResolverSettings(enabled, custom)
    if not any(not resolver.reference for resolver in settings.active()):
        # 配置被手改成只剩参考组：补回默认基准，否则结论没有依据
        settings.enabled |= set(default_enabled_addresses())
    return settings


def recommend_resolvers(lines: Iterable[str], active: Iterable[Resolver]) -> list[Resolver]:
    """按所选记录的线路，从内置目录里挑出没在这次校验里的解析器作为补测建议。

    - 电信 / 联通 / 移动：同线路的运营商参考节点全部算候选（已有广东电信时，
      山东、山西仍会被建议，多一个省份的视角）；已启用或在本次清单里的不再提。
    - 海外：非参考的海外公共解析器。
    - 默认：只补「国内基准」或「海外对照」缺的那一类，不全量推荐；同一家厂商
      的多个 IP 共用后端，不为了数量重复建议。
    - 其他线路（如教育网）没有内置节点，返回空，由界面提示去自定义添加。
    """
    current = list(active)
    active_addresses = {resolver.address for resolver in current}
    picked: list[Resolver] = []
    seen: set[str] = set()

    def add(candidates: Iterable[Resolver]) -> None:
        for candidate in candidates:
            if candidate.address in active_addresses or candidate.address in seen:
                continue
            seen.add(candidate.address)
            picked.append(candidate)

    def first_missing(line: str) -> list[Resolver]:
        for resolver in BUILTIN_RESOLVERS:
            if not resolver.reference and resolver.line == line \
                    and resolver.address not in active_addresses:
                return [resolver]
        return []

    for raw in lines:
        line = canonical_line(raw)
        if line in ("电信", "联通", "移动"):
            add(resolver for resolver in BUILTIN_RESOLVERS
                if resolver.reference and resolver.line == line)
        elif line == "海外":
            add(resolver for resolver in BUILTIN_RESOLVERS
                if not resolver.reference and resolver.line == line)
        elif line == "默认":
            if not any(not resolver.reference and resolver.line == "默认" for resolver in current):
                add(first_missing("默认"))
            if not any(not resolver.reference and resolver.line == "海外" for resolver in current):
                add(first_missing("海外"))
    return picked


# 单次 UDP 查询等多久。一般几十毫秒就回，1.5 秒足够；超时了会重发
DEFAULT_TIMEOUT = 1.5
# 每个 UDP 查询试几次：链路上单包丢失很常见（实测同一条查询十次里有一两次没回音），
# 系统解析器也靠重发解决。只在超时后重试，连不上（端口不通）不重试。
UDP_ATTEMPTS = 2
# HTTPS 要握手、要过代理，慢得多，沿用 1.5 秒会把能通的也判成超时
DOH_TIMEOUT = 4.0
# requests 的超时之外再留的余量：代理把连接挂住时，它自己的 timeout 兜不住，
# 这层硬超时才是真正决定「等多久」的那一个
DOH_SLACK = 1.0
# 一次校验最多并发多少条：多个解析器 × 多条记录时要铺得开，但别把本机连接数撑爆
DEFAULT_WORKERS = 16

# 离线检查（不看网络，只看记录本身与同域名的其它记录）。
# 删掉哪一项就不做哪一项；具体判定在 dnscheck.py 里。
RULES = (
    "root_cname",
    "cname_conflict",
    "invalid_value",
    "line_without_default",
)
