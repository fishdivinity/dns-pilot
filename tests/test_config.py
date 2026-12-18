"""配置读写与密钥加密的测试。

每个用例都把 APPDATA、CLOUD_DNSMGR_CONFIG 指到临时目录，
否则会读写开发机上真实的账号配置。

临时目录建在仓库内的 .tmp-tests/ 下，不依赖系统临时目录：
受限环境（如 CI 的沙箱工作区）里系统临时目录不一定可写。
"""

import json
import os
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

from dnsmanager import config
from dnsmanager.models import Account

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMP_ROOT = REPO_ROOT / ".tmp-tests"


class ConfigTestBase(unittest.TestCase):
    def setUp(self):
        TEMP_ROOT.mkdir(exist_ok=True)
        # 不用 tempfile.mkdtemp：它在 Windows 上会建一个 0o700 的目录，
        # 收缩后的目录没有可继承的权限，在受限环境里连子目录都建不了。
        self._tmp_path = TEMP_ROOT / f"case-{uuid.uuid4().hex}"
        self._tmp_path.mkdir()
        self.addCleanup(shutil.rmtree, self._tmp_path, True)
        self.appdata = self._tmp_path / "appdata"
        self.appdata.mkdir()
        self.target = self._tmp_path / "custom" / "config.json"
        env = {
            "APPDATA": str(self.appdata),
            "CLOUD_DNSMGR_CONFIG": str(self.target),
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("ALIYUN_DNSMGR_CONFIG", None)


class PathTest(ConfigTestBase):
    def test_config_path_follows_environment(self):
        self.assertEqual(config.config_path(), str(self.target))
        self.assertEqual(config.data_dir(), os.path.dirname(str(self.target)))


class SecretTest(ConfigTestBase):
    def test_roundtrip(self):
        plain = "s3cr3t-密钥"
        stored = config.protect_secret(plain)
        self.assertNotEqual(stored, plain)
        self.assertEqual(config.unprotect_secret(stored), plain)

    def test_plaintext_and_b64_are_readable(self):
        # 旧配置里可能直接存明文，读的时候要原样返回，不能当成坏数据丢掉
        self.assertEqual(config.unprotect_secret("plain-key"), "plain-key")
        self.assertEqual(config.unprotect_secret("b64:YWJj"), "abc")

    def test_broken_secret_returns_empty(self):
        self.assertEqual(config.unprotect_secret("dpapi:not-base64!!"), "")


class SaveLoadTest(ConfigTestBase):
    def test_roundtrip(self):
        account = Account(id="a1", provider="aliyun", label="主号",
                          key_id="AKID1234567890", secret="secret-value")
        config.save_config({"accounts": [account], "overwrite": False,
                            "source": "src.com", "target": "dst.com",
                            "theme": "dark", "language": "en"})

        loaded = config.load_config()
        self.assertEqual(loaded["theme"], "dark")
        self.assertEqual(loaded["language"], "en")
        self.assertFalse(loaded["overwrite"])
        self.assertEqual(loaded["source"], "src.com")
        self.assertEqual(len(loaded["accounts"]), 1)
        self.assertEqual(loaded["accounts"][0].secret, "secret-value")
        self.assertEqual(loaded["accounts"][0].label, "主号")

    def test_resolvers_setting_roundtrips(self):
        payload = {
            "enabled": ["223.5.5.5", "10.0.0.53"],
            "custom": [{"label": "家里宽带的 DNS", "address": "10.0.0.53",
                        "doh": "", "reference": True, "line": "电信"}],
        }
        config.save_config({"accounts": [], "resolvers": payload})
        loaded = config.load_config()
        self.assertEqual(loaded["resolvers"], payload)

    def test_saved_file_does_not_contain_plaintext_secret(self):
        config.save_config({"accounts": [Account(id="a1", provider="aliyun", label="主号",
                                                 key_id="AKID1234567890",
                                                 secret="secret-value")]})
        text = self.target.read_text(encoding="utf-8")
        self.assertNotIn("secret-value", text)

    def test_missing_config_returns_defaults(self):
        loaded = config.load_config()
        self.assertEqual(loaded["accounts"], [])
        self.assertEqual(loaded["theme"], "auto")
        self.assertEqual(loaded["language"], "auto")
        self.assertTrue(loaded["overwrite"])

    def test_unknown_provider_falls_back_to_default_label(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.target.write_text(json.dumps({"accounts": [
            {"id": "a1", "provider": "missing", "key_id": "k"}
        ]}), encoding="utf-8")
        loaded = config.load_config()
        self.assertEqual(loaded["accounts"][0].label, "账号")

    def test_legacy_single_account_is_migrated(self):
        legacy = self.appdata / config.APP_NAME / config.CONFIG_FILE
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({
            "access_key_id": "AKIDlegacy",
            "access_key_secret": config.protect_secret("legacy-secret"),
        }), encoding="utf-8")

        loaded = config.load_config()
        self.assertEqual(len(loaded["accounts"]), 1)
        self.assertEqual(loaded["accounts"][0].key_id, "AKIDlegacy")
        self.assertEqual(loaded["accounts"][0].secret, "legacy-secret")


if __name__ == "__main__":
    unittest.main()
