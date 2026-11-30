"""静态一致性测试：manifest、翻译文件与实体翻译键。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "linchr"

spec = importlib.util.spec_from_file_location("linchr_util2", COMPONENT / "util.py")
assert spec and spec.loader
util = importlib.util.module_from_spec(spec)
spec.loader.exec_module(util)


def _load(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class ManifestTests(unittest.TestCase):
    def test_manifest(self):
        manifest = _load(COMPONENT / "manifest.json")
        self.assertEqual(manifest["domain"], "linchr")
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(manifest["iot_class"], "cloud_polling")
        self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")

    def test_component_files_exist(self):
        for name in (
            "__init__.py",
            "api.py",
            "config_flow.py",
            "coordinator.py",
            "entity.py",
            "sensor.py",
            "binary_sensor.py",
            "switch.py",
            "time.py",
            "util.py",
            "strings.json",
            "translations/en.json",
            "translations/zh-Hans.json",
        ):
            self.assertTrue((COMPONENT / name).is_file(), name)


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.strings = _load(COMPONENT / "strings.json")
        self.zh = _load(COMPONENT / "translations" / "zh-Hans.json")
        self.en = _load(COMPONENT / "translations" / "en.json")

    def test_zh_hans_matches_strings(self):
        self.assertEqual(self.zh, self.strings)

    def test_entity_keys_match_code(self):
        entity = self.strings["entity"]
        for module, platform in (
            ("sensor.py", "sensor"),
            ("binary_sensor.py", "binary_sensor"),
            ("switch.py", "switch"),
            ("time.py", "time"),
        ):
            source = (COMPONENT / module).read_text(encoding="utf-8")
            keys = set(re.findall(r'translation_key="(\w+)"', source))
            keys |= set(re.findall(r'_attr_translation_key\s*=\s*"(\w+)"', source))
            translated = set(entity.get(platform, {}))
            self.assertEqual(keys - translated, set(), f"{platform} 缺少翻译")
            self.assertEqual(translated - keys, set(), f"{platform} 多出翻译")

    def test_enum_options_translated(self):
        states = set(self.strings["entity"]["sensor"]["status"]["state"])
        self.assertEqual(states, set(util.STATUS_OPTIONS))
        for lang in (self.zh, self.en):
            self.assertEqual(set(lang["entity"]["sensor"]["status"]["state"]), states)

    def test_error_and_abort_keys(self):
        errors = set(self.strings["config"]["error"])
        self.assertTrue({"invalid_auth", "cannot_connect", "no_devices"} <= errors)


class EntityIdTests(unittest.TestCase):
    def test_every_platform_passes_key(self):
        for module in ("sensor.py", "binary_sensor.py", "switch.py", "time.py"):
            source = (COMPONENT / module).read_text(encoding="utf-8")
            self.assertRegex(
                source,
                r"super\(\)\.__init__\(\s*coordinator,\s*device_id,\s*platform=\"\w+\",\s*key=",
                f"{module} 未传入 platform/key",
            )

    def test_migration_runs_after_platform_setup(self):
        source = (COMPONENT / "__init__.py").read_text(encoding="utf-8")
        forward = source.index("async_forward_entry_setups")
        migrate = source.index("_async_migrate_entity_ids(hass, entry)")
        self.assertLess(forward, migrate)


class ChargeButtonTests(unittest.TestCase):
    def setUp(self):
        self.api = (COMPONENT / "api.py").read_text(encoding="utf-8")
        self.switch = (COMPONENT / "switch.py").read_text(encoding="utf-8")
        self.init = (COMPONENT / "__init__.py").read_text(encoding="utf-8")

    def test_charge_endpoints(self):
        self.assertIn('"/charge/Charge"', self.api)
        self.assertIn('"/charge/StopCharge"', self.api)

    def test_charge_command_params(self):
        body = self.api.split("async def _async_charge_command")[1]
        for param in ("deviceid", "userid", "usernickname"):
            self.assertIn(f'"{param}"', body)

    def test_no_button_platform(self):
        self.assertNotIn("Platform.BUTTON", self.init)
        self.assertFalse((COMPONENT / "button.py").exists())

    def test_charge_switch_reads_device_state(self):
        self.assertIn("return gun.charging", self.switch)
        self.assertIn('key="charge_switch"', self.switch)

    def test_charge_switch_entity_id(self):
        prefix = util.entity_prefix(
            "9324080003303101050349A0", "2535c329-6118-4ba1-96fc-58abbadf8d4f"
        )
        self.assertEqual(
            util.entity_id_for("switch", prefix, "charge_switch"),
            "switch.9324080003303101050349a0_charge_switch",
        )


class PollingTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("linchr_const", COMPONENT / "const.py")
        assert spec and spec.loader
        self.const = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.const)

    def test_scan_interval_bounds(self):
        c = self.const
        self.assertLessEqual(c.MIN_SCAN_INTERVAL, c.DEFAULT_SCAN_INTERVAL)
        self.assertLessEqual(c.DEFAULT_SCAN_INTERVAL, c.MAX_SCAN_INTERVAL)
        self.assertLess(c.MIN_SCAN_INTERVAL, 60)  # 必须能比云端 1 分钟上报更快

    def test_cache_ttls_are_slower_than_realtime(self):
        c = self.const
        self.assertGreaterEqual(c.HEAVY_REFRESH_SECONDS, 60)
        self.assertGreaterEqual(c.TRAFFIC_REFRESH_SECONDS, 3600)
        self.assertLess(c.ORDER_REFRESH_SECONDS, c.TRAFFIC_REFRESH_SECONDS)

    def test_realtime_poll_is_single_request(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        body = source.split("async def _async_fetch_gun")[1].split("async def _async_heavy")[0]
        self.assertIn("async_get_realtime", body)
        self.assertNotIn("async_get_status_snapshot", body)


if __name__ == "__main__":
    unittest.main()
