"""云厂商注册表。"""

from __future__ import annotations

from ..i18n import t
from .base import USER_AGENT, DnsProvider, ProviderError

PROVIDER_LABELS = {
    "aliyun": "阿里云",
    "tencent": "腾讯云",
    "huawei": "华为云",
    "cloudflare": "Cloudflare",
}

PROVIDER_ORDER = ["aliyun", "tencent", "huawei", "cloudflare"]


def make_provider(account) -> DnsProvider:
    provider = account.provider
    if provider == "aliyun":
        from .aliyun import AliyunProvider
        return AliyunProvider(account)
    if provider == "tencent":
        from .tencent import TencentProvider
        return TencentProvider(account)
    if provider == "huawei":
        from .huawei import HuaweiProvider
        return HuaweiProvider(account)
    if provider == "cloudflare":
        from .cloudflare import CloudflareProvider
        return CloudflareProvider(account)
    raise ProviderError("UnknownProvider", t("不支持的服务商：{provider}", provider=provider))


__all__ = ["PROVIDER_LABELS", "PROVIDER_ORDER", "make_provider",
           "DnsProvider", "ProviderError", "USER_AGENT"]
