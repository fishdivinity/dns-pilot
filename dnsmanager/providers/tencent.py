"""腾讯云 DNSPod（dnspod 2021-03-23，TC3-HMAC-SHA256 签名）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import ClassVar
from urllib.parse import urlparse

import requests

from ..i18n import t
from ..models import DNSRecord
from .base import USER_AGENT, DnsProvider, ProviderError

DEFAULT_ENDPOINT = "https://dnspod.tencentcloudapi.com"
API_VERSION = "2021-03-23"


class TencentError(ProviderError):
    vendor = "腾讯云"
    HINTS: ClassVar[dict[str, str]] = {
        "NetworkError": "连不上腾讯云接口，请检查网络、代理或 API 地址",
        "AuthFailure.SecretIdNotFound": "SecretId 不存在或已被禁用",
        "AuthFailure.InvalidSecretId": "SecretId 格式不对，不是腾讯云 API 密钥",
        "AuthFailure.SignatureFailure": "签名不匹配：SecretKey 填错了",
        "AuthFailure.SignatureExpire": "本机时间与标准时间相差超过 5 分钟，请校准系统时间",
        "AuthFailure": "鉴权失败：检查密钥是否正确、是否已开通 DNSPod",
        "RequestLimitExceeded": "请求过于频繁，稍后自动重试",
        "RequestLimitExceeded.RequestLimitExceeded": "请求过于频繁，稍后自动重试",
        "InvalidParameter.DomainInvalid": "域名格式不正确",
        "InvalidParameterValue.DomainNotExists": "域名不在当前账号下",
        "FailedOperation.NotDomainOwner": "该域名不属于当前账号",
        "OperationDenied.NoPermissionToOperateDomain": "没有该域名的操作权限",
        "InvalidParameter.RecordLineInvalid": "解析线路不被支持",
        "InvalidParameter.RecordValueInvalid": "记录值不合法",
        "InvalidParameter.MxInvalid": "MX 优先级不合法",
        "InvalidParameter.RecordTypeInvalid": "记录类型不合法",
    }

    @property
    def retryable(self) -> bool:
        return (self.code.startswith("RequestLimitExceeded")
                or self.code in {"InternalError", "ServiceUnavailable",
                                 "FailedOperation.TemporaryError"}
                or self.http_status >= 500)


def line_to_label(line: str | None) -> str:
    name = str(line or "").strip()
    return "默认" if name in ("", "Default", "默认", "default") else name


def line_from_label(line: str | None) -> str:
    name = str(line or "").strip()
    return "默认" if name in ("", "default", "Default", "默认") else name


class TencentDNS:
    """腾讯云 DNSPod 客户端：TC3-HMAC-SHA256 签名 + 有限重试。

    签名逐层派生 HMAC 密钥（日期 → 服务名 → tc3_request），
    因此 timestamp 必须和签名时用的一致，这里每次尝试都重新算一遍。
    """

    def __init__(self, secret_id: str, secret_key: str,
                 endpoint: str = DEFAULT_ENDPOINT, timeout: int = 20):
        self.secret_id = secret_id.strip()
        self.secret_key = secret_key.strip()
        self.endpoint = (endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")
        self.host = urlparse(self.endpoint).netloc or "dnspod.tencentcloudapi.com"
        self.timeout = timeout
        self.session = requests.Session()
        self.attempts = 3  # 正式操作最多试 3 次；测试连接会临时调成 1，快速失败

    def _authorization(self, payload_json: str, timestamp: int) -> str:
        service = "dnspod"
        date = time.strftime("%Y-%m-%d", time.gmtime(timestamp))
        content_type = "application/json; charset=utf-8"
        canonical_headers = f"content-type:{content_type}\nhost:{self.host}\n"
        signed_headers = "content-type;host"
        hashed_payload = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        canonical_request = "\n".join(
            ["POST", "/", "", canonical_headers, signed_headers, hashed_payload])
        scope = f"{date}/{service}/tc3_request"
        string_to_sign = "\n".join([
            "TC3-HMAC-SHA256", str(timestamp), scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ])
        key_date = hmac.new(("TC3" + self.secret_key).encode("utf-8"),
                            date.encode("utf-8"), hashlib.sha256).digest()
        key_service = hmac.new(key_date, service.encode("utf-8"), hashlib.sha256).digest()
        key_signing = hmac.new(key_service, b"tc3_request", hashlib.sha256).digest()
        signature = hmac.new(key_signing, string_to_sign.encode("utf-8"),
                             hashlib.sha256).hexdigest()
        return (f"TC3-HMAC-SHA256 Credential={self.secret_id}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}")

    def _request(self, action: str, payload: dict | None = None) -> dict:
        payload_json = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
        last_error: Exception | None = None
        for attempt in range(self.attempts):
            timestamp = int(time.time())
            headers = {
                "Authorization": self._authorization(payload_json, timestamp),
                "Content-Type": "application/json; charset=utf-8",
                "Host": self.host,
                "X-TC-Action": action,
                "X-TC-Timestamp": str(timestamp),
                "X-TC-Version": API_VERSION,
                "User-Agent": USER_AGENT,
            }
            try:
                response = self.session.post(self.endpoint, data=payload_json.encode("utf-8"),
                                             headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
                time.sleep(0.8 * (attempt + 1))
                continue

            if response.status_code >= 500:
                last_error = TencentError(f"HTTP{response.status_code}",
                                          (response.text or "")[:200] or t("服务端错误"),
                                          http_status=response.status_code)
                if attempt < self.attempts - 1:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise last_error

            try:
                data = response.json()
            except ValueError:
                raise TencentError("BadResponse", (response.text or t("无法解析响应"))[:300],
                                   http_status=response.status_code) from None

            body = data.get("Response") or {}
            error = body.get("Error")
            if error:
                err = TencentError(error.get("Code", ""), error.get("Message", ""),
                                   body.get("RequestId", ""), response.status_code)
                if err.retryable and attempt < self.attempts - 1:
                    last_error = err
                    time.sleep(0.8 * (attempt + 1))
                    continue
                raise err
            return body

        if isinstance(last_error, TencentError):
            raise last_error
        raise TencentError("NetworkError", t("网络请求失败：{error}", error=last_error))

    def describe_domains(self) -> list[str]:
        names: list[str] = []
        offset = 0
        while True:
            body = self._request("DescribeDomainList",
                                 {"Type": "ALL", "Offset": offset, "Limit": 3000})
            items = body.get("DomainList") or []
            names.extend(item.get("Name", "") for item in items)
            total = int((body.get("DomainCountInfo") or {}).get("AllTotal") or 0)
            offset += len(items)
            if not items or offset >= total:
                break
        return sorted({n for n in names if n})

    def describe_records(self, domain: str) -> list[DNSRecord]:
        records: list[DNSRecord] = []
        offset = 0
        while True:
            body = self._request("DescribeRecordList",
                                 {"Domain": domain, "Offset": offset, "Limit": 3000})
            items = body.get("RecordList") or []
            for item in items:
                mx = int(item.get("MX") or 0)
                rtype = (item.get("Type") or "").upper()
                records.append(DNSRecord(
                    record_id=str(item.get("RecordId", "")),
                    domain=domain,
                    rr=item.get("Name") or "@",
                    rtype=rtype,
                    value=item.get("Value", ""),
                    ttl=int(item.get("TTL") or 600),
                    priority=mx if (mx > 0 and rtype == "MX") else None,
                    line=line_to_label(item.get("Line")),
                    status=item.get("Status") or "ENABLE",
                ))
            total = int((body.get("RecordCountInfo") or {}).get("TotalCount") or 0)
            offset += len(items)
            if not items or offset >= total:
                break
        return records

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> str:
        payload = {
            "Domain": domain,
            "SubDomain": rr,
            "RecordType": rtype,
            "RecordLine": line_from_label(line),
            "Value": value,
            "TTL": int(ttl),
        }
        if rtype.upper() == "MX":
            payload["MX"] = int(priority if priority is not None else 10)
        body = self._request("CreateRecord", payload)
        return str(body.get("RecordId", ""))

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> None:
        payload = {
            "Domain": domain,
            "RecordId": int(record_id),
            "SubDomain": rr,
            "RecordType": rtype,
            "RecordLine": line_from_label(line),
            "Value": value,
            "TTL": int(ttl),
        }
        if rtype.upper() == "MX":
            payload["MX"] = int(priority if priority is not None else 10)
        self._request("ModifyRecord", payload)

    def delete_record(self, domain: str, record_id: str) -> None:
        self._request("DeleteRecord", {"Domain": domain, "RecordId": int(record_id)})

    def set_record_status(self, domain: str, record_id: str, enable: bool) -> None:
        self._request("ModifyRecordStatus", {
            "Domain": domain,
            "RecordId": int(record_id),
            "Status": "ENABLE" if enable else "DISABLE",
        })


class TencentProvider(DnsProvider):
    provider = "tencent"
    label = "腾讯云"

    def __init__(self, account):
        super().__init__(account)
        self.client = TencentDNS(account.key_id, account.secret,
                                 account.endpoint or DEFAULT_ENDPOINT)

    def list_domains(self) -> list[str]:
        return self.client.describe_domains()

    def list_records(self, domain: str) -> list[DNSRecord]:
        return self.client.describe_records(domain)

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> str:
        return self.client.create_record(domain, rr, rtype, value, ttl=ttl,
                                         priority=priority, line=line)

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认", extra: dict | None = None) -> None:
        # 腾讯云的记录没有需要原样带回的额外属性，extra 只用于对齐接口
        self.client.modify_record(record_id, domain, rr, rtype, value, ttl=ttl,
                                  priority=priority, line=line)

    def remove_record(self, record_id: str, domain: str) -> None:
        self.client.delete_record(domain, record_id)

    def set_enabled(self, record_id: str, domain: str, enable: bool) -> None:
        self.client.set_record_status(domain, record_id, enable)
