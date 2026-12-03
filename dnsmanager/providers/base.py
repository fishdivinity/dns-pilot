"""云厂商适配层基类：统一四个服务商的调用方式。"""

from __future__ import annotations

from typing import ClassVar

from .. import __version__
from ..i18n import t

# 版本号从包里取，避免这里和「关于」对话框各说各的版本
USER_AGENT = f"CloudDnsManager/{__version__}"

# 厂商原文里常混着签名串、请求地址，几百个字符没有空格，消息框既折不断也显示不全
MAX_MESSAGE_LENGTH = 240


def _clip(text: str, limit: int = MAX_MESSAGE_LENGTH) -> str:
    """把原文压成一行并截断，保证一行能读完。"""
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ErrorText(str):
    """错误摘要字符串；.detail 里带着排查用的原文，界面上按需展开。"""

    detail: str

    def __new__(cls, summary: str, detail: str = "") -> ErrorText:
        obj = super().__new__(cls, summary)
        obj.detail = detail
        return obj


class ProviderError(Exception):
    """统一的云厂商错误。"""

    vendor = "云厂商"
    HINTS: ClassVar[dict[str, str]] = {}

    def __init__(self, code: str, message: str, request_id: str = "", http_status: int = 0):
        self.code = code
        self.message = message
        self.request_id = request_id
        self.http_status = http_status
        super().__init__(self.friendly())

    def friendly(self) -> str:
        """给人看的一句话：有已知处理办法就只说办法，不再把厂商原文整段铺开。"""
        hint = self.HINTS.get(self.code, "")
        if hint:
            return t("{hint}（{vendor} · {code}）", hint=t(hint),
                     vendor=t(self.vendor), code=self.code)
        return t("{vendor}错误 {code}：{message}", vendor=t(self.vendor),
                 code=self.code, message=_clip(self.message))

    def detail(self) -> str:
        """排查用的原文：错误码、HTTP 状态、RequestId 和厂商原话。"""
        lines = [f"{self.vendor} · {self.code}"]
        if self.http_status:
            lines.append(f"HTTP {self.http_status}")
        if self.request_id:
            lines.append(f"RequestId: {self.request_id}")
        if self.message:
            lines.append(self.message)
        return "\n".join(lines)

    @property
    def retryable(self) -> bool:
        return self.http_status >= 500


class UnsupportedError(ProviderError):
    """适配层自己拒绝的操作，不是云厂商返回的错误。

    message 已经是给用户看的完整结论（「华为云不支持暂停单条解析，只能…」），
    再套一层「云厂商错误 Unsupported：」只会把同一句话印两遍，也无需再翻译一次。
    """

    def __init__(self, message: str):
        super().__init__("Unsupported", message)

    def friendly(self) -> str:
        return self.message

    def detail(self) -> str:
        return self.message


class DnsProvider:
    """把一个云厂商的解析能力收敛成同一套接口。

    能力差异用类属性声明，界面据此决定控件是否可用，而不是在界面里写
    「provider == huawei 就禁用暂停按钮」这类判断：

      supports_line     能否按线路分流（阿里云、腾讯云可以；华为云、Cloudflare 不行）
      supports_disable  能否单独暂停一条记录（默认可以）

    modify_record 的 extra 是「目标记录自己的」附加信息——从 list_records 读到的
    DNSRecord.extra 原样传回来。Cloudflare 的橙色云、华为云记录集里的其它值都
    只存在于那里；不带 extra 时，适配层只能按默认值处理，等于丢掉这条记录的属性。
    """

    provider = ""
    label = ""
    supports_line = True
    supports_disable = True

    def __init__(self, account):
        self.account = account

    def list_domains(self) -> list[str]:
        raise NotImplementedError

    def list_records(self, domain: str):
        raise NotImplementedError

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> str:
        raise NotImplementedError

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认", extra: dict | None = None) -> None:
        raise NotImplementedError

    def remove_record(self, record_id: str, domain: str) -> None:
        raise NotImplementedError

    def set_enabled(self, record_id: str, domain: str, enable: bool) -> None:
        if not self.supports_disable:
            raise UnsupportedError(
                t("{provider}不支持暂停单条解析", provider=t(self.label)))
        raise NotImplementedError
