"""数据模型与迁移计划（与具体云厂商无关）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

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


def fmt_line(line: Optional[str]) -> str:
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


@dataclass
class DNSRecord:
    record_id: str
    domain: str
    rr: str
    rtype: str
    value: str
    ttl: int = 600
    priority: Optional[int] = None
    line: str = "默认"
    status: str = "Enable"
    locked: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def fqdn(self) -> str:
        return self.domain if self.rr == "@" else f"{self.rr}.{self.domain}"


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


def build_plan(source: list[DNSRecord], target: list[DNSRecord], *, overwrite: bool = True,
               ttl_override: Optional[int] = None, target_domain: str = "") -> list[PlanItem]:
    """把「源记录 × 目标现状」算成一张可勾选的迁移计划。

    判重只看 (主机记录, 记录类型)，且都做大小写归一——这正是各家控制台
    认为「同一条记录」的口径；值、优先级、TTL 只在决定 add 还是 update 时参与比较。

    三种结果的差别：
      add     目标没有这条 → 新建
      update  目标有、内容不同且允许覆盖 → 覆盖（记下目标 record_id）
      skip    系统记录 / 内容完全一致 / 不允许覆盖 → 不动，附上原因给用户看
    """
    existing: dict[tuple[str, str], DNSRecord] = {}
    for record in target:
        existing.setdefault((record.rr.lower(), record.rtype.upper()), record)

    plan: list[PlanItem] = []
    for record in sorted(source, key=lambda r: (r.rr != "@", r.rr.lower(), r.rtype)):
        rtype = record.rtype.upper()
        if rtype in SKIP_TYPES:
            plan.append(PlanItem(record, "skip", t("NS/SOA 为系统记录，不迁移"),
                                 target_domain=target_domain))
            continue

        want_ttl = int(ttl_override or (record.ttl if record.ttl and record.ttl > 1 else 600))
        current = existing.get((record.rr.lower(), rtype))

        if current is None:
            plan.append(PlanItem(record, "add", t("目标域名无同名同类型记录"), target_ttl=want_ttl,
                                 target_domain=target_domain))
            continue

        same_value = norm_value(current.value) == norm_value(record.value)
        same_extra = (rtype != "MX" or int(current.priority or 0) == int(record.priority or 0))
        same_ttl = int(current.ttl) == want_ttl
        if same_value and same_extra and same_ttl:
            plan.append(PlanItem(record, "skip", t("目标已有相同记录"), target_id=current.record_id,
                                 target_ttl=want_ttl, target_domain=target_domain))
        elif overwrite:
            plan.append(PlanItem(record, "update", t("覆盖目标已有记录"),
                                 target_id=current.record_id,
                                 target_ttl=want_ttl, target_domain=target_domain))
        else:
            plan.append(PlanItem(record, "skip", t("目标已存在（已选择不覆盖）"),
                                 target_id=current.record_id, target_ttl=want_ttl,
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
                                       priority=record.priority, line=record.line)
                item.result, item.message = "done", t("已覆盖")
            done += 1
            log(f"✔ [{index}/{total}] {item.label} {item.fqdn} {record.rtype} → {record.value}")
        except ProviderError as exc:
            item.result, item.message = "failed", exc.friendly()
            log(t("✘ [{index}/{total}] {label} {fqdn} {type} 失败：{message}",
                  index=index, total=total, label=item.label, fqdn=item.fqdn,
                  type=record.rtype, message=exc.friendly()))
        progress(index, total)
    log(t("迁移结束：成功 {done} / 共 {total} 条可执行", done=done, total=total))
    return items
