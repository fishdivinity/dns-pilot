"""阿里云云解析 DNS（alidns 2015-01-09）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid
from typing import ClassVar
from urllib.parse import quote

import requests

from ..i18n import t
from ..models import ALIYUN_LABEL_BY_LINE, ALIYUN_LINE_BY_LABEL, DNSRecord
from .base import USER_AGENT, DnsProvider, ProviderError

API_VERSION = "2015-01-09"
DEFAULT_ENDPOINT = "https://alidns.aliyuncs.com/"


class AliyunError(ProviderError):
    vendor = "阿里云"
    HINTS: ClassVar[dict[str, str]] = {
        "NetworkError": "连不上阿里云接口，请检查网络、代理或 API 地址",
        "InvalidAccessKeyId.NotFound": "AccessKey ID 不存在，请确认没有填错或被删除",
        "SignatureDoesNotMatch": "签名不匹配：AccessKey Secret 填错了",
        "Forbidden.RAM": "该 AccessKey 无云解析权限，请给 RAM 用户授予 AliyunDNSFullAccess",
        "Forbidden": "该 AccessKey 无权限执行此操作",
        "DomainNotExist": "域名不存在或不在当前账号下，请检查拼写",
        "InvalidDomainName.NoExist": "域名不在当前账号下，请先在控制台添加该域名",
        "DomainRecordDuplicate": "已存在完全相同的解析记录",
        "DomainRecordLocked": "记录已被锁定，请先在阿里云控制台解锁",
        "Throttling.User": "请求过于频繁被限流，稍后自动重试",
        "InvalidRR": "主机记录格式不合法",
        "InvalidValue": "记录值格式不合法",
        "InvalidTTL": "TTL 不合法（免费版最小 600 秒）",
    }

    @property
    def retryable(self) -> bool:
        return self.code in {"Throttling.User", "ServiceUnavailable", "InternalError"} \
            or self.http_status >= 500


def _pe(value: str) -> str:
    return quote(str(value), safe="~").replace("+", "%20").replace("*", "%2A").replace("%7E", "~")


def line_to_label(line: str | None) -> str:
    code = str(line or "default").strip()
    return ALIYUN_LABEL_BY_LINE.get(code, code)


def line_from_label(line: str | None) -> str:
    label = str(line or "默认").strip()
    return ALIYUN_LINE_BY_LABEL.get(label, label)


class AliyunDNS:
    """阿里云 RPC 风格 API 客户端：签名、分页、重试都在这里收口。

    每次请求都重新生成 SignatureNonce 与 Timestamp 再签名，所以同一个会话里
    也不存在「可复用的签名」。失败最多试 3 次：网络异常和服务端 5xx 会退避重试，
    业务错误码只在 retryable 为真时重试，其余立即抛出，避免把参数错误重试三遍。
    """

    def __init__(self, access_key_id: str, access_key_secret: str,
                 endpoint: str = DEFAULT_ENDPOINT, timeout: int = 20):
        self.key_id = access_key_id.strip()
        self.key_secret = access_key_secret.strip()
        self.endpoint = endpoint.strip().rstrip("/") + "/"
        self.timeout = timeout
        self.session = requests.Session()
        self.attempts = 3  # 正式操作最多试 3 次；测试连接会临时调成 1，快速失败

    def _request(self, action: str, params: dict | None = None) -> dict:
        merged = {
            "AccessKeyId": self.key_id,
            "Action": action,
            "Format": "JSON",
            "SignatureMethod": "HMAC-SHA1",
            "SignatureNonce": uuid.uuid4().hex,
            "SignatureVersion": "1.0",
            "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "Version": API_VERSION,
        }
        for key, value in (params or {}).items():
            if value is not None:
                merged[key] = str(value)

        canonical = "&".join(f"{_pe(k)}={_pe(v)}" for k, v in sorted(merged.items()))
        string_to_sign = f"GET&{_pe('/')}&{_pe(canonical)}"
        digest = hmac.new((self.key_secret + "&").encode("utf-8"),
                          string_to_sign.encode("utf-8"), hashlib.sha1).digest()
        signature = base64.b64encode(digest).decode("ascii")
        url = f"{self.endpoint}?{canonical}&Signature={_pe(signature)}"

        last_error: Exception | None = None
        for attempt in range(self.attempts):
            try:
                response = self.session.get(url, timeout=self.timeout,
                                            headers={"User-Agent": USER_AGENT})
            except requests.RequestException as exc:
                last_error = exc
                time.sleep(0.8 * (attempt + 1))
                continue

            if response.status_code >= 500:
                last_error = AliyunError(f"HTTP{response.status_code}",
                                         (response.text or "")[:200] or t("服务端错误"),
                                         http_status=response.status_code)
                if attempt < self.attempts - 1:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise last_error

            try:
                payload = response.json()
            except ValueError:
                raise AliyunError("BadResponse", (response.text or t("无法解析响应"))[:300],
                                  http_status=response.status_code) from None

            if response.status_code == 200 and "Code" not in payload:
                return payload

            error = AliyunError(payload.get("Code") or f"HTTP{response.status_code}",
                                payload.get("Message") or response.reason or t("未知错误"),
                                payload.get("RequestId", ""), response.status_code)
            if error.retryable and attempt < self.attempts - 1:
                last_error = error
                time.sleep(0.8 * (attempt + 1))
                continue
            raise error

        if isinstance(last_error, AliyunError):
            raise last_error
        raise AliyunError("NetworkError", t("网络请求失败：{error}", error=last_error))

    def describe_domains(self) -> list[str]:
        names: list[str] = []
        page = 1
        while True:
            data = self._request("DescribeDomains", {"PageNumber": page, "PageSize": 100})
            items = (data.get("Domains") or {}).get("Domain") or []
            names.extend(item.get("DomainName", "") for item in items)
            if not items or len(names) >= int(data.get("TotalCount") or 0):
                break
            page += 1
        return sorted({n for n in names if n})

    def describe_records(self, domain: str) -> list[DNSRecord]:
        records: list[DNSRecord] = []
        page = 1
        while True:
            data = self._request("DescribeDomainRecords",
                                 {"DomainName": domain, "PageNumber": page, "PageSize": 100})
            items = (data.get("DomainRecords") or {}).get("Record") or []
            for item in items:
                records.append(DNSRecord(
                    record_id=str(item.get("RecordId", "")),
                    domain=item.get("DomainName", domain),
                    rr=item.get("RR") or "@",
                    rtype=(item.get("Type") or "").upper(),
                    value=item.get("Value", ""),
                    ttl=int(item.get("TTL") or 600),
                    priority=item.get("Priority"),
                    line=line_to_label(item.get("Line")),
                    status=item.get("Status") or "Enable",
                    locked=bool(item.get("Locked")),
                ))
            if not items or len(records) >= int(data.get("TotalCount") or 0):
                break
            page += 1
        return records

    def add_record(self, domain: str, rr: str, rtype: str, value: str,
                   ttl: int = 600, priority: int | None = None,
                   line: str = "默认") -> str:
        params = {
            "DomainName": domain,
            "RR": rr,
            "Type": rtype,
            "Value": value,
            "TTL": int(ttl),
            "Line": line_from_label(line),
        }
        if rtype.upper() == "MX":
            params["Priority"] = int(priority if priority is not None else 10)
        data = self._request("AddDomainRecord", params)
        return str(data.get("RecordId", ""))

    def update_record(self, record_id: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> None:
        params = {
            "RecordId": record_id,
            "RR": rr,
            "Type": rtype,
            "Value": value,
            "TTL": int(ttl),
            "Line": line_from_label(line),
        }
        if rtype.upper() == "MX":
            params["Priority"] = int(priority if priority is not None else 10)
        self._request("UpdateDomainRecord", params)

    def delete_record(self, record_id: str) -> None:
        self._request("DeleteDomainRecord", {"RecordId": record_id})

    def set_record_status(self, record_id: str, enable: bool) -> None:
        self._request("SetDomainRecordStatus",
                      {"RecordId": record_id, "Status": "Enable" if enable else "Disable"})


class AliyunProvider(DnsProvider):
    provider = "aliyun"
    label = "阿里云"

    def __init__(self, account):
        super().__init__(account)
        self.client = AliyunDNS(account.key_id, account.secret,
                                account.endpoint or DEFAULT_ENDPOINT)

    def list_domains(self) -> list[str]:
        return self.client.describe_domains()

    def list_records(self, domain: str) -> list[DNSRecord]:
        return self.client.describe_records(domain)

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> str:
        return self.client.add_record(domain, rr, rtype, value, ttl=ttl,
                                      priority=priority, line=line)

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认", extra: dict | None = None) -> None:
        # 阿里云的记录没有需要原样带回的额外属性，extra 只用于对齐接口
        self.client.update_record(record_id, rr, rtype, value, ttl=ttl,
                                  priority=priority, line=line)

    def remove_record(self, record_id: str, domain: str) -> None:
        self.client.delete_record(record_id)

    def set_enabled(self, record_id: str, domain: str, enable: bool) -> None:
        self.client.set_record_status(record_id, enable)
