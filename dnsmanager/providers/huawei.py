"""华为云云解析 DNS（v2，AK/SK SDK-HMAC-SHA256 签名）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import ClassVar
from urllib.parse import quote, urlparse

import requests

from ..i18n import t
from ..models import DNSRecord
from .base import USER_AGENT, DnsProvider, ProviderError, UnsupportedError

DEFAULT_ENDPOINT = "https://dns.myhuaweicloud.com"


class HuaweiError(ProviderError):
    vendor = "华为云"
    HINTS: ClassVar[dict[str, str]] = {
        "NetworkError": "连不上华为云接口，请检查网络、代理或 API 地址",
        "APIGW.0301": "AK/SK 不正确，或签名校验失败",
        "APIGW.0302": "AK/SK 不正确",
        "APIGW.0308": "请求签名已过期，请校准系统时间",
        "APIGW.0101": "AccessKey 不存在或已被禁用",
        "DNS.0201": "域名不存在或不在当前账号下",
        "DNS.0302": "解析记录不存在",
        "DNS.0401": "没有操作该域名的权限",
        "DNS.0501": "记录值不合法",
    }

    @property
    def retryable(self) -> bool:
        return self.http_status >= 500 or self.code in {"APIGW.0308"}


class HuaweiDNS:
    """华为云 DNS v2 客户端：SDK-HMAC-SHA256 签名，资源按 zone 分页读取。

    两处与别家不同，代码才显得绕：
      · 记录集（recordset）可以一次带多个记录值，优先取第一条显示；
      · MX 优先级不单独给字段，而是拼在记录值前面（"10 mail.example.com."），
        读的时候 split_value 拆开，写的时候 to_huawei_value 拼回去。
    """

    def __init__(self, access_key: str, secret_key: str,
                 endpoint: str = DEFAULT_ENDPOINT, timeout: int = 20):
        self.ak = access_key.strip()
        self.sk = secret_key.strip()
        self.endpoint = (endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")
        self.host = urlparse(self.endpoint).netloc or "dns.myhuaweicloud.com"
        self.timeout = timeout
        self.session = requests.Session()
        self.attempts = 3  # 正式操作最多试 3 次；测试连接会临时调成 1，快速失败

    def _headers(self, method: str, path: str, query: dict, body: str) -> dict:
        x_sdk_date = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        canonical_query = "&".join(
            f"{quote(str(k), safe='~')}={quote(str(v), safe='~')}"
            for k, v in sorted(query.items()))
        canonical_headers = (f"content-type:application/json;charset=UTF-8\n"
                             f"host:{self.host}\n"
                             f"x-sdk-date:{x_sdk_date}\n")
        signed_headers = "content-type;host;x-sdk-date"
        hashed_body = hashlib.sha256(body.encode("utf-8")).hexdigest()
        canonical_request = "\n".join(
            [method, path, canonical_query, canonical_headers, signed_headers, hashed_body])
        string_to_sign = "\n".join([
            "SDK-HMAC-SHA256", x_sdk_date,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ])
        signature = hmac.new(self.sk.encode("utf-8"), string_to_sign.encode("utf-8"),
                             hashlib.sha256).hexdigest()
        return {
            "Content-Type": "application/json;charset=UTF-8",
            "Host": self.host,
            "X-Sdk-Date": x_sdk_date,
            "User-Agent": USER_AGENT,
            "Authorization": (f"SDK-HMAC-SHA256 Access={self.ak}, "
                              f"SignedHeaders={signed_headers}, Signature={signature}"),
        }

    def _request(self, method: str, path: str, query: dict | None = None,
                 payload: dict | None = None) -> dict:
        query = query or {}
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if payload else ""
        url = f"{self.endpoint}{path}"
        if query:
            url += "?" + "&".join(
                f"{quote(str(k), safe='~')}={quote(str(v), safe='~')}"
                for k, v in sorted(query.items()))

        last_error: Exception | None = None
        for attempt in range(self.attempts):
            headers = self._headers(method, path, query, body)
            try:
                response = self.session.request(method, url, data=body.encode("utf-8"),
                                                headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
                time.sleep(0.8 * (attempt + 1))
                continue

            try:
                data = response.json()
            except ValueError:
                data = {}
            if response.status_code < 300:
                return data
            code = str(data.get("error_code") or data.get("code") or f"HTTP{response.status_code}")
            message = (data.get("error_msg") or data.get("message")
                       or response.reason or t("未知错误"))
            error = HuaweiError(code, message, str(data.get("request_id", "")),
                                response.status_code)
            if error.retryable and attempt < self.attempts - 1:
                last_error = error
                time.sleep(0.8 * (attempt + 1))
                continue
            raise error

        if isinstance(last_error, HuaweiError):
            raise last_error
        raise HuaweiError("NetworkError", t("网络请求失败：{error}", error=last_error))

    # -- 业务 -------------------------------------------------------------
    def zones(self) -> list[dict]:
        zones: list[dict] = []
        offset = 0
        while True:
            data = self._request("GET", "/v2/zones", {"limit": 500, "offset": offset})
            items = data.get("zones") or []
            zones.extend(items)
            total = int((data.get("metadata") or {}).get("total_count") or 0)
            offset += len(items)
            if not items or offset >= total:
                break
        return zones

    def zone_id(self, domain: str, cache: dict) -> str:
        if domain in cache:
            return cache[domain]
        for zone in self.zones():
            name = str(zone.get("name", "")).rstrip(".").lower()
            if name == domain.lower():
                cache[domain] = str(zone.get("id"))
                return cache[domain]
        raise HuaweiError("ZoneNotFound", t("华为云账号里没有域名 {domain}", domain=domain))

    def list_records(self, domain: str, cache: dict) -> list[DNSRecord]:
        zone = self.zone_id(domain, cache)
        records: list[DNSRecord] = []
        offset = 0
        while True:
            data = self._request("GET", f"/v2/zones/{zone}/recordsets",
                                 {"limit": 500, "offset": offset})
            items = data.get("recordsets") or []
            for item in items:
                name = str(item.get("name", "")).rstrip(".")
                rr = "@" if name.lower() == domain.lower() else name[: -(len(domain) + 1)]
                values = item.get("records") or []
                first = values[0] if values else ""
                priority, first = split_value(item.get("type", ""), first)
                records.append(DNSRecord(
                    record_id=str(item.get("id", "")),
                    domain=domain,
                    rr=rr or "@",
                    rtype=(item.get("type") or "").upper(),
                    value=first,
                    ttl=int(item.get("ttl") or 600),
                    priority=priority,
                    line="默认",
                    status="Enable",
                    extra={"values": values, "zone_id": zone},
                ))
            total = int((data.get("metadata") or {}).get("total_count") or 0)
            offset += len(items)
            if not items or offset >= total:
                break
        return records

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      cache: dict | None = None) -> str:
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        fqdn = domain if rr == "@" else f"{rr}.{domain}"
        payload = {
            "name": fqdn + ".",
            "type": rtype,
            "ttl": int(ttl) if int(ttl) > 1 else 600,
            "records": [to_huawei_value(rtype, value, priority)],
        }
        data = self._request("POST", f"/v2/zones/{zone}/recordsets", payload=payload)
        return str(data.get("id", ""))

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      cache: dict | None = None) -> None:
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        payload = {
            "ttl": int(ttl) if int(ttl) > 1 else 600,
            "records": [to_huawei_value(rtype, value, priority)],
        }
        self._request("PUT", f"/v2/zones/{zone}/recordsets/{record_id}", payload=payload)

    def record_values(self, domain: str, record_id: str,
                      cache: dict | None = None) -> list[str]:
        """单独读一条记录集的值，不为了看一眼而拉整个 zone 的分页。"""
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        data = self._request("GET", f"/v2/zones/{zone}/recordsets/{record_id}")
        return [str(value) for value in data.get("records") or []]

    def delete_record(self, domain: str, record_id: str, cache: dict | None = None) -> None:
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        self._request("DELETE", f"/v2/zones/{zone}/recordsets/{record_id}")


def split_value(rtype: str, value: str):
    """华为云 MX 的优先级写在记录值里：'10 mail.example.com.'。"""
    rtype = str(rtype or "").upper()
    if rtype == "MX" and " " in value:
        first, rest = value.split(None, 1)
        try:
            return int(first), rest.rstrip(".")
        except ValueError:
            return None, value
    if rtype in ("CNAME", "NS"):
        return None, value.rstrip(".")
    return None, value


def to_huawei_value(rtype: str, value: str, priority: int | None) -> str:
    rtype = str(rtype or "").upper()
    value = value.strip()
    if rtype == "MX":
        host = value if value.endswith(".") else value + "."
        return f"{int(priority if priority is not None else 10)} {host}"
    if rtype in ("CNAME", "NS"):
        return value if value.endswith(".") else value + "."
    return value


class HuaweiProvider(DnsProvider):
    provider = "huawei"
    label = "华为云"
    supports_line = False
    supports_disable = False

    def __init__(self, account):
        super().__init__(account)
        self.client = HuaweiDNS(account.key_id, account.secret,
                                account.endpoint or DEFAULT_ENDPOINT)
        self._zones: dict[str, str] = {}

    def list_domains(self) -> list[str]:
        return sorted({str(z.get("name", "")).rstrip(".")
                       for z in self.client.zones() if z.get("name")})

    def list_records(self, domain: str) -> list[DNSRecord]:
        return self.client.list_records(domain, self._zones)

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认") -> str:
        return self.client.create_record(domain, rr, rtype, value, ttl=ttl,
                                         priority=priority, cache=self._zones)

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认", extra: dict | None = None) -> None:
        # 记录集里有多条值时，按行写回只会保住当前这一条，其余值被静默冲掉。
        # extra 由列表结果带下来时直接用，省掉一次网络往返；没带就现查一条。
        values = [str(v) for v in (extra or {}).get("values") or []]
        if not values:
            values = self.client.record_values(domain, record_id, cache=self._zones)
        if len(values) > 1:
            raise UnsupportedError(
                t("该记录集里有多条值，为避免覆盖其它值，请到华为云控制台修改"))
        self.client.modify_record(record_id, domain, rr, rtype, value, ttl=ttl,
                                  priority=priority, cache=self._zones)

    def remove_record(self, record_id: str, domain: str) -> None:
        self.client.delete_record(domain, record_id, cache=self._zones)

    def set_enabled(self, record_id: str, domain: str, enable: bool) -> None:
        raise UnsupportedError(t("华为云不支持暂停单条解析，只能删除或改记录值"))
