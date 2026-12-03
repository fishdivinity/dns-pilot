"""数据模型与迁移计划（与具体云厂商无关）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .i18n import t

SKIP_TYPES = {"NS", "SOA"}
RECORD_TYPES = ["A", "AAAA", "CNAME", "MX", "TXT", "NS", "SRV", "CAA"]
TTL_CHOICES = ["600", "60", "120", "900", "3600", "43200", "86400"]
# 界面统一用中文线路名；阿里云提交时再转英文代码（各家的线路名并不通用）
LINE_LABELS = ["默认", "电信", "联通", "移动", "海外", "教育网"]
ALIYUN_LINE_BY_LABEL = {
    "默认": "default",
    "电信": "telecom",
    "联通": "unicom",
    "移动": "mobile",
    "海外": "oversea",
    "教育网": "edu",
}
ALIYUN_LABEL_BY_LINE = {code: label for label, code in ALIYUN_LINE_BY_LABEL.items()}


def fmt_line(line: str | None) -> str:
    code = str(line or "默认").strip()
    return t(ALIYUN_LABEL_BY_LINE.get(code, code))


def fmt_ttl(ttl: int) -> str:
    # 各家都用 TTL=1 表示「自动」，直接显示 1 容易被当成真的 1 秒
    return t("自动") if int(ttl or 0) == 1 else str(ttl)


def is_enabled(status: str) -> bool:
    return str(status or "").strip().lower() in ("enable", "enabled", "active")


def fmt_status(status: str) -> str:
    return t("正常") if is_enabled(status) else t("暂停")


def norm_value(value: str) -> str:
    """比较记录值：统一大小写，忽略域名末尾的点。"""
    text = str(value or "").strip().lower()
    return text[:-1] if text.endswith(".") else text


def same_value(rtype: str, left: str, right: str) -> bool:
    """两条记录的值是否相同。

    TXT 是自由文本，大小写有意义（"ABC" 与 "abc" 是两条不同的记录），按原文比；
    其余类型（域名、IP、CAA）大小写不敏感，去掉末尾的点再比。
    """
    if str(rtype or "").upper() == "TXT":
        return str(left or "").strip() == str(right or "").strip()
    return norm_value(left) == norm_value(right)


@dataclass
class DNSRecord:
    record_id: str
    domain: str
    rr: str
    rtype: str
    value: str
    ttl: int = 600
    priority: int | None = None
    line: str = "默认"
    status: str = "Enable"
    locked: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def fqdn(self) -> str:
        return self.domain if self.rr == "@" else f"{self.rr}.{self.domain}"

    @property
    def is_multi_value(self) -> bool:
        """该记录是否属于「一条记录集带多个值」的那种形态（只有华为云会这样）。

        管理页和计划表一行只显示一个值，这类记录的值没被完整表达出来，
        任何按行覆盖/删除的操作都可能连带丢掉同一个记录集里的其它值。
        """
        return len(self.extra.get("values") or []) > 1


@dataclass
class Account:
    id: str
    provider: str          # aliyun / tencent / huawei / cloudflare
    label: str
    key_id: str
    secret: str = ""
    endpoint: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def provider_label(self) -> str:
        from .providers import PROVIDER_LABELS
        return PROVIDER_LABELS.get(self.provider, self.provider)

    @property
    def masked_key(self) -> str:
        key = self.key_id or ""
        return key[:8] + "…" + key[-4:] if len(key) > 14 else (key or t("（未填）"))


@dataclass
class DomainRef:
    account_id: str
    account_label: str
    provider: str
    domain: str

    def __str__(self) -> str:
        return self.domain


@dataclass
class PlanItem:
    record: DNSRecord
    action: str = "add"          # add / update / skip
    note: str = ""
    target_id: str = ""
    target_ttl: int = 600
    target_domain: str = ""
    target_extra: dict = field(default_factory=dict)
    result: str = ""             # "" / done / failed
    message: str = ""

    @property
    def label(self) -> str:
        return t({"add": "新建", "update": "覆盖", "skip": "跳过"}.get(self.action, self.action))

    @property
    def fqdn(self) -> str:
        domain = self.target_domain or self.record.domain
        return domain if self.record.rr == "@" else f"{self.record.rr}.{domain}"


def is_pending(item: PlanItem) -> bool:
    return item.action in ("add", "update") and item.result in ("", "failed")


def _same_content(rtype: str, left: DNSRecord, right: DNSRecord) -> bool:
    """值（MX 还含优先级）是否一致——TTL 单独比，它只影响要不要改写。"""
    if not same_value(rtype, left.value, right.value):
        return False
    return rtype != "MX" or int(left.priority or 0) == int(right.priority or 0)


def _multi_value_note(record: DNSRecord) -> str:
    count = len(record.extra.get("values") or [])
    return t("记录集含 {count} 条值，为避免只迁走一条，请到控制台处理", count=count)


def _target_multi_value_note(record: DNSRecord) -> str:
    count = len(record.extra.get("values") or [])
    return t("目标记录集含 {count} 条值，覆盖会丢掉其它值，请到控制台处理", count=count)


def build_plan(source: list[DNSRecord], target: list[DNSRecord], *, overwrite: bool = True,
               ttl_override: int | None = None, target_domain: str = "") -> list[PlanItem]:
    """把「源记录 × 目标现状」算成一张可勾选的迁移计划。

    判重粒度是「(主机记录, 类型, 值)」而不是「(主机记录, 类型)」：多 MX、轮询 A
    这类同名同类型的多条记录每条都有自己的身份，不会被压成一条。同一个目标
    record_id 在一次计划里最多被写一次，写不进去的那条降级为新建，而不是覆盖
    已经被占用的那条。

    三种结果的差别：
      add     目标没有这条（或同键记录已被本次计划占用）→ 新建
      update  目标有、内容不同且允许覆盖 → 覆盖（记下目标 record_id 与它的 extra）
      skip    系统记录 / 内容完全一致 / 不允许覆盖 / 多值记录集 → 不动，附原因

    多值记录集（一条记录带多个值，只有华为云会这样）在两侧都不能按行写回：
    源侧写出去只会迁走第一个值，目标侧写进去只会保住要改的那一个。两边都是
    「跳过 + 原因」——计划表不能承诺一件执行时注定失败的事。
    """
    by_key: dict[tuple[str, str], list[int]] = {}
    for index, record in enumerate(target):
        by_key.setdefault((record.rr.lower(), record.rtype.upper()), []).append(index)

    claimed: set[int] = set()   # 本计划已经写过的目标记录下标
    plan: list[PlanItem] = []
    for record in sorted(source, key=lambda r: (r.rr != "@", r.rr.lower(), r.rtype)):
        rtype = record.rtype.upper()
        if rtype in SKIP_TYPES:
            plan.append(PlanItem(record, "skip", t("NS/SOA 为系统记录，不迁移"),
                                 target_domain=target_domain))
            continue
        if record.is_multi_value:
            # 一行只代表记录集里的第一个值，写回会把其它值冲掉，宁可不迁也不静默丢
            plan.append(PlanItem(record, "skip", _multi_value_note(record),
                                 target_domain=target_domain))
            continue

        want_ttl = int(ttl_override or (record.ttl if record.ttl and record.ttl > 1 else 600))
        indexes = by_key.get((record.rr.lower(), rtype), [])
        free = [index for index in indexes if index not in claimed]
        # 多值记录集不能当覆盖目标：写回只会留下要改的那一个值
        writable = [index for index in free if not target[index].is_multi_value]
        exact = next((index for index in writable
                      if _same_content(rtype, target[index], record)), None)

        if exact is not None:
            matched = target[exact]
            claimed.add(exact)
            item = PlanItem(record, target_id=matched.record_id, target_ttl=want_ttl,
                            target_domain=target_domain, target_extra=matched.extra)
            if int(matched.ttl) == want_ttl:
                item.action, item.note = "skip", t("目标已有相同记录")
            elif overwrite:
                item.action, item.note = "update", t("覆盖目标已有记录")
            else:
                item.action, item.note = "skip", t("目标已存在（已选择不覆盖）")
            plan.append(item)
            continue

        if indexes and not overwrite:
            # 不覆盖时完全不碰这个「同名同类型」的目标集合，包括不往里加新值
            plan.append(PlanItem(record, "skip", t("目标已存在（已选择不覆盖）"),
                                 target_id=target[indexes[0]].record_id,
                                 target_ttl=want_ttl, target_domain=target_domain))
            continue

        if free and not writable:
            # 同键的目标记录全是多值记录集：解释了为什么这次不动它
            matched = target[free[0]]
            plan.append(PlanItem(record, "skip", _target_multi_value_note(matched),
                                 target_id=matched.record_id, target_ttl=want_ttl,
                                 target_domain=target_domain))
            continue

        if writable:
            matched = target[writable[0]]
            claimed.add(writable[0])
            plan.append(PlanItem(record, "update", t("覆盖目标已有记录"),
                                 target_id=matched.record_id, target_ttl=want_ttl,
                                 target_domain=target_domain, target_extra=matched.extra))
        else:
            note = (t("目标同键记录已被本次计划占用，改为新建") if indexes
                    else t("目标域名无同名同类型记录"))
            plan.append(PlanItem(record, "add", note, target_ttl=want_ttl,
                                 target_domain=target_domain))
    return plan


def execute_plan(provider, target_domain: str, items: list[PlanItem],
                 log, progress) -> list[PlanItem]:
    """按计划写入目标域名，逐个回填结果；单条失败不影响后续。"""
    from .providers.base import ProviderError

    todo = [item for item in items if item.action in ("add", "update")]
    total = len(todo)
    done = 0
    for index, item in enumerate(todo, 1):
        record = item.record
        try:
            if item.action == "add":
                provider.create_record(target_domain, record.rr, record.rtype, record.value,
                                       ttl=item.target_ttl, priority=record.priority,
                                       line=record.line)
                item.result, item.message = "done", t("已新建")
            else:
                provider.modify_record(item.target_id, target_domain, record.rr, record.rtype,
                                       record.value, ttl=item.target_ttl,
                                       priority=record.priority, line=record.line,
                                       extra=item.target_extra)
                item.result, item.message = "done", t("已覆盖")
            done += 1
            log(f"✔ [{index}/{total}] {item.label} {item.fqdn} {record.rtype} → {record.value}")
        except ProviderError as exc:
            item.result, item.message = "failed", exc.friendly()
            log(t("✘ [{index}/{total}] {label} {fqdn} {type} 失败：{message}",
                  index=index, total=total, label=item.label, fqdn=item.fqdn,
                  type=record.rtype, message=exc.friendly()))
        except Exception as exc:
            # 适配层里与网络无关的意外（记录 ID 转 int 失败、字段缺失）不该中断整批：
            # 用户勾了 50 条，第 3 条炸掉后剩下的 47 条也得跑完并各自留下结果
            message = f"{type(exc).__name__}: {exc}"
            item.result, item.message = "failed", message
            log(t("✘ [{index}/{total}] {label} {fqdn} {type} 失败：{message}",
                  index=index, total=total, label=item.label, fqdn=item.fqdn,
                  type=record.rtype, message=message))
        progress(index, total)
    log(t("迁移结束：成功 {done} / 共 {total} 条可执行", done=done, total=total))
    return items
