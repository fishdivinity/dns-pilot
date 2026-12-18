r"""配置读取与保存，以及「数据保存位置」的管理。

数据放在哪里由三层决定，从具体到通用：
  1. 环境变量 CLOUD_DNSMGR_CONFIG 指向的配置文件（便携版 / 多份配置并存的场景）
  2. 程序目录下的 data_location.txt（「设置…」里换过目录后写下的指针）
  3. 默认规则：程序目录可写就用程序目录，否则用 %APPDATA%\CloudDnsManager

密钥不落明文：Windows 上用 DPAPI 按当前用户加密，换一台机器或换一个用户都解不开。
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import uuid

from .models import Account
from .providers import PROVIDER_LABELS

APP_NAME = "CloudDnsManager"
APP_TITLE = "云 DNS 管理器"
OLD_APP_NAME = "AliyunDnsManager"
CONFIG_FILE = "config.json"
POINTER_FILE = "data_location.txt"


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
def app_dir() -> str:
    """程序所在目录（项目根目录）。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def appdata_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_NAME)


def pointer_path() -> str:
    return os.path.join(app_dir(), POINTER_FILE)


_WRITABLE: dict[str, bool] = {}


def _is_writable(path: str) -> bool:
    """真的写一个文件再删掉：只查 os.access 在 Windows 上会被权限继承骗过去。

    结果按路径记住：这个判断带写盘副作用，而 data_dir() 在每次读写配置时都会被
    调到，没有配置文件的那次启动会把「建目录 → 写探针 → 删探针」重复好几遍。
    """
    if path in _WRITABLE:
        return _WRITABLE[path]
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        _WRITABLE[path] = True
    except Exception:
        _WRITABLE[path] = False
    return _WRITABLE[path]


def read_pointer() -> str:
    try:
        with open(pointer_path(), encoding="utf-8") as fh:
            return fh.read().strip()
    except Exception:
        return ""


def data_dir() -> str:
    """配置目录：优先用户指定的位置，否则安装目录，再否则用户目录。"""
    override = os.environ.get("CLOUD_DNSMGR_CONFIG") or os.environ.get("ALIYUN_DNSMGR_CONFIG")
    if override:
        return os.path.dirname(os.path.abspath(override))

    pointed = read_pointer()
    if pointed and os.path.isdir(pointed):
        return pointed

    root = app_dir()
    if os.path.exists(os.path.join(root, CONFIG_FILE)):
        return root
    if os.path.exists(os.path.join(appdata_dir(), CONFIG_FILE)):
        return appdata_dir()
    return root if _is_writable(root) else appdata_dir()


def config_path() -> str:
    override = os.environ.get("CLOUD_DNSMGR_CONFIG") or os.environ.get("ALIYUN_DNSMGR_CONFIG")
    if override:
        return override
    return os.path.join(data_dir(), CONFIG_FILE)


def set_data_dir(path: str) -> None:
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(path, exist_ok=True)
    with open(pointer_path(), "w", encoding="utf-8") as fh:
        fh.write(path)


def move_config(new_dir: str) -> str:
    """把当前配置复制到新目录（目标已存在则不覆盖），返回新配置路径。"""
    old_path = config_path()
    new_path = os.path.join(new_dir, CONFIG_FILE)
    if os.path.exists(old_path) and not os.path.exists(new_path):
        shutil.copy2(old_path, new_path)
    return new_path


# ---------------------------------------------------------------------------
# DPAPI 加密
# ---------------------------------------------------------------------------
def _dpapi(data: bytes, protect: bool) -> bytes:
    """调用 Windows DPAPI（crypt32）。protect=True 加密，False 解密。

    0x1 是 CRYPTPROTECT_UI_FORBIDDEN：不让系统弹任何提示框，
    否则 pythonw 下解密失败会卡在一个看不见的对话框上。
    """
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    func = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    func.restype = wintypes.BOOL
    func.argtypes = [
        ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
    ]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not func(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def protect_secret(text: str) -> str:
    """加密一个密钥，返回带前缀的字符串，前缀决定怎么解回来。

    dpapi: 只在本机本用户可解；DPAPI 不可用时退回 b64:，配置仍能读写，
    （这不是加密，只是防止误读），解不开时也不会把配置文件写坏。
    """
    if not text:
        return ""
    try:
        return "dpapi:" + base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")
    except Exception:
        return "b64:" + base64.b64encode(text.encode("utf-8")).decode("ascii")


def unprotect_secret(text: str) -> str:
    """把 protect_secret 的结果还原成明文；解不开就返回空串。

    静默返回空串是刻意的：配置损坏时界面还能打开，用户能在「编辑账号」里重填，
    比直接抛异常导致程序起不来更好用。
    """
    if not text:
        return ""
    try:
        if text.startswith("dpapi:"):
            return _dpapi(base64.b64decode(text[6:]), False).decode("utf-8")
        if text.startswith("b64:"):
            return base64.b64decode(text[4:]).decode("utf-8")
        return text
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# 配置文件
# ---------------------------------------------------------------------------
def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def _account_to_raw(account: Account) -> dict:
    return {
        "id": account.id,
        "provider": account.provider,
        "label": account.label,
        "key_id": account.key_id,
        "secret": protect_secret(account.secret),
        "endpoint": account.endpoint,
        "extra": account.extra,
    }


def _raw_to_account(item: dict) -> Account:
    provider = item.get("provider", "aliyun")
    return Account(
        id=item.get("id") or uuid.uuid4().hex,
        provider=provider,
        label=item.get("label") or PROVIDER_LABELS.get(provider, "账号"),
        key_id=item.get("key_id", ""),
        secret=unprotect_secret(item.get("secret", "")),
        endpoint=item.get("endpoint", ""),
        extra=item.get("extra") or {},
    )


def _old_config_paths() -> list[str]:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return [
        os.path.join(base, OLD_APP_NAME, CONFIG_FILE),
        os.path.join(base, APP_NAME, CONFIG_FILE),
    ]


def _migrate_legacy() -> dict:
    """把旧版单账号（阿里云）配置转换成账号列表。"""
    for path in _old_config_paths():
        old = _read_json(path)
        key_id = old.get("access_key_id", "")
        secret = unprotect_secret(old.get("access_key_secret", ""))
        if not key_id and not secret:
            continue
        account = Account(id=uuid.uuid4().hex, provider="aliyun", label="阿里云",
                          key_id=key_id, secret=secret, endpoint=old.get("endpoint", ""))
        return {
            "accounts": [_account_to_raw(account)],
            "overwrite": bool(old.get("overwrite", True)),
            "source": old.get("source", ""),
            "target": old.get("target", ""),
        }
    return {}


def load_config() -> dict:
    """读配置；当前没有配置文件时，尝试把旧版单账号配置迁移过来。

    迁移只认「有 Key 或 Secret」的旧配置，且写盘失败不影响本次启动。
    """
    raw = _read_json(config_path())
    migrated = False
    if not raw:
        raw = _migrate_legacy()
        migrated = bool(raw)
    config: dict = {
        "accounts": [_raw_to_account(item) for item in raw.get("accounts", [])],
        "overwrite": bool(raw.get("overwrite", True)),
        "source": raw.get("source", "") or "",
        "target": raw.get("target", "") or "",
        "theme": raw.get("theme", "auto") or "auto",
        "language": raw.get("language", "auto") or "auto",
        # 解析器设置按原样带出去，由 checkrules.load_resolver_settings 校验和补默认值；
        # 这里不拆开写，旧配置缺这个字段时 load 侧会回落到内置默认启用集。
        "resolvers": raw.get("resolvers") if isinstance(raw.get("resolvers"), dict) else {},
    }
    if migrated:
        with contextlib.suppress(Exception):
            save_config(config)
    return config


def save_config(data: dict) -> str:
    """写配置：先写 .tmp 再 os.replace 覆盖。

    直接往正式文件里写，写到一半断电就会留下一个残缺的 JSON，
    下次启动所有账号都丢失；替换是原子的，最坏情况只是这次改动没生效。
    """
    path = config_path()
    payload = {
        "version": 2,
        "accounts": [_account_to_raw(account) for account in data.get("accounts", [])],
        "overwrite": bool(data.get("overwrite", True)),
        "source": data.get("source", ""),
        "target": data.get("target", ""),
        "theme": data.get("theme", "auto") or "auto",
        "language": data.get("language", "auto") or "auto",
        "resolvers": data.get("resolvers") if isinstance(data.get("resolvers"), dict) else {},
    }
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path
