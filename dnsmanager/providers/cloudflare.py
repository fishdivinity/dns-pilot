"""Cloudflare DNS（API v4，使用 API Token）。"""

from __future__ import annotations

import time
from typing import ClassVar

import requests

from ..i18n import t
from ..models import DNSRecord
from .base import USER_AGENT, DnsProvider, ProviderError, UnsupportedError

DEFAULT_ENDPOINT = "https://api.cloudflare.com/client/v4"


class CloudflareError(ProviderError):
    vendor = "Cloudflare"
    HINTS: ClassVar[dict[str, str]] = {
        "NetworkError": "连不上 Cloudflare 接口，请检查网络、代理或 API 地址",
        "10000": "API Token 无效，或没有 Zone/DNS 的读取权限",
        "9109": "API Token 无效",
        "81057": "已存在相同的解析记录",
        "81044": "记录不存在，可能已被删除",
        "81045": "记录类型不允许修改",
    }

    @property
    def retryable(self) -> bool:
        return self.http_status >= 500 or self.http_status == 429


class CloudflareDNS:
    """Cloudflare API v4 客户端：Bearer Token 鉴权，按 zone 分页。

    响应统一是 {"success": bool, "errors": [...], "result": ...}，
    HTTP 200 也可能是业务失败，所以只认 success 字段，不看状态码。
    """

    def __init__(self, token: str, endpoint: str = DEFAULT_ENDPOINT, timeout: int = 20):
        self.token = token.strip()
        self.endpoint = (endpoint or DEFAULT_ENDPOINT).strip().rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.attempts = 3  # 正式操作最多试 3 次；测试连接会临时调成 1，快速失败

    def _request(self, method: str, path: str, payload: dict | None = None,
                 params: dict | None = None) -> dict:
        url = f"{self.endpoint}{path}"
        headers = {"Authorization": f"Bearer {self.token}", "User-Agent": USER_AGENT}
        last_error: Exception | None = None
        for attempt in range(self.attempts):
            try:
                response = self.session.request(method, url, json=payload, params=params,
                                                headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
                time.sleep(0.8 * (attempt + 1))
                continue

            try:
                data = response.json()
            except ValueError:
                raise CloudflareError(f"HTTP{response.status_code}",
                                      (response.text or t("无法解析响应"))[:200],
                                      http_status=response.status_code) from None

            if data.get("success"):
                return data

            errors = data.get("errors") or []
            code = str(errors[0].get("code")) if errors else f"HTTP{response.status_code}"
            message = errors[0].get("message") if errors else response.reason or t("未知错误")
            error = CloudflareError(code, message or t("未知错误"),
                                    http_status=response.status_code)
            if error.retryable and attempt < self.attempts - 1:
                last_error = error
                time.sleep(0.8 * (attempt + 1))
                continue
            raise error

        if isinstance(last_error, CloudflareError):
            raise last_error
        raise CloudflareError("NetworkError", t("网络请求失败：{error}", error=last_error))

    # -- 业务 -------------------------------------------------------------
    def zone_id(self, domain: str, cache: dict) -> str:
        """域名 → zone id；同一个账号里查过一次就记住，迁移上百条时只查一次。"""
        if domain in cache:
            return cache[domain]
        data = self._request("GET", "/zones", params={"name": domain, "per_page": 50})
        for zone in data.get("result") or []:
            if zone.get("name", "").lower() == domain.lower():
                cache[domain] = str(zone.get("id", ""))
                return cache[domain]
        raise CloudflareError("ZoneNotFound",
                              t("Cloudflare 账号里没有域名 {domain}", domain=domain))

    def list_domains(self) -> list[str]:
        names: list[str] = []
        page = 1
        while True:
            data = self._request("GET", "/zones",
                                 params={"per_page": 50, "page": page, "order": "name"})
            names.extend(zone.get("name", "") for zone in data.get("result") or [])
            info = data.get("result_info") or {}
            if page >= int(info.get("total_pages") or 1):
                break
            page += 1
        return sorted({n for n in names if n})

    def list_records(self, domain: str, cache: dict) -> list[DNSRecord]:
        zone = self.zone_id(domain, cache)
        records: list[DNSRecord] = []
        page = 1
        while True:
            data = self._request("GET", f"/zones/{zone}/dns_records",
                                 params={"per_page": 100, "page": page})
            for item in data.get("result") or []:
                name = item.get("name", "")
                rr = "@" if name.lower() == domain.lower() else name.split(".")[0]
                if name.lower().endswith("." + domain.lower()):
                    rr = name[: -(len(domain) + 1)]
                ttl = int(item.get("ttl") or 1)
                records.append(DNSRecord(
                    record_id=str(item.get("id", "")),
                    domain=domain,
                    rr=rr or "@",
                    rtype=(item.get("type") or "").upper(),
                    value=item.get("content", ""),
                    ttl=ttl,
                    priority=item.get("priority"),
                    line="默认",
                    status="Enable",
                    extra={"proxied": bool(item.get("proxied")), "zone_id": zone},
                ))
            info = data.get("result_info") or {}
            if page >= int(info.get("total_pages") or 1):
                break
            page += 1
        return records

    def _payload(self, rr: str, rtype: str, value: str, ttl: int,
                 priority: int | None, proxied: bool) -> dict:
        payload = {
            "type": rtype,
            "name": rr,
            "content": value,
            "ttl": int(ttl) if int(ttl) > 1 else 1,
            "proxied": bool(proxied),
        }
        if rtype.upper() == "MX":
            payload["priority"] = int(priority if priority is not None else 10)
        return payload

    def create_record(self, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认", cache: dict | None = None) -> str:
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        payload = self._payload(rr, rtype, value, ttl, priority, False)
        payload["name"] = domain if rr == "@" else f"{rr}.{domain}"
        data = self._request("POST", f"/zones/{zone}/dns_records", payload)
        return str((data.get("result") or {}).get("id", ""))

    def modify_record(self, record_id: str, domain: str, rr: str, rtype: str, value: str,
                      ttl: int = 600, priority: int | None = None,
                      line: str = "默认", proxied: bool = False,
                      cache: dict | None = None) -> None:
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        payload = self._payload(rr, rtype, value, ttl, priority, proxied)
        payload["name"] = domain if rr == "@" else f"{rr}.{domain}"
        self._request("PUT", f"/zones/{zone}/dns_records/{record_id}", payload)

    def delete_record(self, domain: str, record_id: str, cache: dict | None = None) -> None:
        cache = cache if cache is not None else {}
        zone = self.zone_id(domain, cache)
        self._request("DELETE", f"/zones/{zone}/dns_records/{record_id}")


class CloudflareProvider(DnsProvider):
    provider = "cloudflare"
    label = "Cloudflare"
    supports_line = False
    supports_disable = False

    def __init__(self, account):
        super().__init__(account)
        self.client = CloudflareDNS(account.key_id, account.endpoint or DEFAULT_ENDPOINT)
        self._zones: dict[str, str] = {}

    def list_domains(self) -> list[str]:
        return self.client.list_domains()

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
        # 橙色云跟着记录本身走：从列表读到的 record.extra 里有这一位，
        # 不带 extra 的旧调用方只能按「不代理」写回，那是明确的默认值而不是猜的
        proxied = bool((extra or {}).get("proxied"))
        self.client.modify_record(record_id, domain, rr, rtype, value, ttl=ttl,
                                  priority=priority, proxied=proxied, cache=self._zones)

    def remove_record(self, record_id: str, domain: str) -> None:
        self.client.delete_record(domain, record_id, cache=self._zones)

    def set_enabled(self, record_id: str, domain: str, enable: bool) -> None:
        raise UnsupportedError(
            t("Cloudflare 不支持暂停单条解析，只能删除或改记录值"))
