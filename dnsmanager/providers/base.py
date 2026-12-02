"""云厂商适配层基类：统一四个服务商的调用方式。"""

from __future__ import annotations

from typing import Optional

from .. import __version__
from ..i18n import t

# 版本号从包里取，避免这里和「关于」对话框各说各的版本
USER_AGENT = f"CloudDnsManager/{__version__}"


class ProviderError(Exception):
    """统一的云厂商错误。"""

    vendor = "云厂商"
    HINTS: dict[str, str] = {}

    def __init__(self, code: str, message: str, request_id: str = "", http_status: int = 0):
        self.code = code
        self.message = message
        self.request_id = request_id
        self.http_status = http_status
        super().__init__(self.friendly())

    def friendly(self) -> str:
        hint = self.HINTS.get(self.code, "")
        text = t("{vendor}错误 {code}：{message}", vendor=t(self.vendor),
                 code=self.code, message=self.message)
        if hint:
            text += t("（提示：{hint}）", hint=t(hint))
        return text

    @property
    def retryable(self) -> bool:
        return self.http_status >= 500


class DnsProvider:
    """把一个云厂商的解析能力收敛成同一套接口。

    能力差异用类属性声明，界面据此决定控件是否可用，而不是在界面里写
    「provider == huawei 就禁用暂停按钮」这类判断：

      supports_line     能否按线路分流（阿里云、腾讯云可以；华为云、Cloudflare 不行）
      supports_disable  能否单独暂停一条记录（默认可以）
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
                      ttl: int = 600, priority: Optional[int] = None,
                      line: str = "默认") -> str:
        raise NotImplementedError

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: Optional[int] = None,
                      line: str = "默认") -> None:
        raise NotImplementedError

    def remove_record(self, record_id: str, domain: str) -> None:
        raise NotImplementedError

    def set_enabled(self, record_id: str, domain: str, enable: bool) -> None:
        if not self.supports_disable:
            raise ProviderError("Unsupported",
                                t("{provider}不支持暂停单条解析", provider=t(self.label)))
        raise NotImplementedError
