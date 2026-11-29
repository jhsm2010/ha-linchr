"""纯函数单元测试（不依赖 Home Assistant）。

运行：
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
UTIL_PATH = ROOT / "custom_components" / "linchr" / "util.py"

spec = importlib.util.spec_from_file_location("linchr_util", UTIL_PATH)
assert spec and spec.loader
util = importlib.util.module_from_spec(spec)
sys.modules["linchr_util"] = util
spec.loader.exec_module(util)


class PasswordTests(unittest.TestCase):
    def test_md5_of_common_password(self):
        self.assertEqual(
            util.password_to_md5("123456"),
            "e10adc3949ba59abbe56e057f20f883e",
        )

    def test_md5_strips_spaces(self):
        self.assertEqual(util.password_to_md5(" 123456 "), util.password_to_md5("123456"))

    def test_mask_phone(self):
        self.assertEqual(util.mask_phone("13373926316"), "133****6316")


class DurationTests(unittest.TestCase):
    def test_colon_format(self):
        self.assertEqual(util.parse_duration_minutes("12:46:51"), 766.9)

    def test_chinese_minutes(self):
        self.assertEqual(util.parse_duration_minutes("0小时0分钟"), 0.0)
        self.assertEqual(util.parse_duration_minutes("1小时5分钟30秒"), 65.5)

    def test_empty(self):
        self.assertIsNone(util.parse_duration_minutes(None))
        self.assertIsNone(util.parse_duration_minutes(""))
        self.assertIsNone(util.parse_duration_minutes("abc"))


class DatetimeTests(unittest.TestCase):
    def test_seven_digit_fraction(self):
        parsed = util.parse_iso_datetime("2026-11-29T23:08:52.9587166+08:00")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.isoformat(), "2026-11-29T23:08:52.958716+08:00")

    def test_plain_and_zulu(self):
        self.assertEqual(
            util.parse_iso_datetime("2026-11-29T15:08:52Z").isoformat(),
            "2026-11-29T15:08:52+00:00",
        )
        self.assertIsNone(util.parse_iso_datetime("not a time"))


class SwitchAndReserveTests(unittest.TestCase):
    def test_switch(self):
        self.assertTrue(util.switch_is_on({"value": "1"}))
        self.assertFalse(util.switch_is_on({"value": "0"}))
        self.assertIsNone(util.switch_is_on({}))
        self.assertIsNone(util.switch_is_on(None))

    def test_reserve_window(self):
        reserve = {
            "starthour": 22,
            "startminute": 10,
            "endhour": 0,
            "endminute": 0,
        }
        self.assertEqual(util.reserve_window(reserve), "22:10-00:00")
        self.assertIsNone(util.reserve_window({}))

    def test_reserve_clock(self):
        reserve = {
            "starthour": 22,
            "startminute": 10,
            "endhour": 0,
            "endminute": 30,
        }
        self.assertEqual(str(util.reserve_clock(reserve, start=True)), "22:10:00")
        self.assertEqual(str(util.reserve_clock(reserve, start=False)), "00:30:00")
        self.assertIsNone(util.reserve_clock({}, start=True))
        self.assertIsNone(util.reserve_clock(None, start=False))


class OrderTests(unittest.TestCase):
    ORDERS = {
        "total": 3,
        "orderList": [
            {"starttime": "2026-11-29 01:38:32", "power": 14.606},
            {"starttime": "2026-11-22 22:10:03", "power": 16.831},
            {"starttime": "2026-11-22 12:27:59", "power": 3.81},
        ],
    }

    def test_stats(self):
        total, count, last = util.order_stats(self.ORDERS)
        self.assertEqual(count, 3)
        self.assertAlmostEqual(total, 35.247, places=3)
        self.assertAlmostEqual(last, 14.606, places=3)

    def test_empty(self):
        self.assertEqual(util.order_stats(None), (0.0, 0, None))


class StatusTests(unittest.TestCase):
    def test_plugged_waiting(self):
        self.assertEqual(
            util.gun_status_key({"power": 0.0, "chargeStatus": 0, "gunStatus": 4}),
            "plugged",
        )

    def test_charging_by_power(self):
        self.assertEqual(
            util.gun_status_key({"power": 3.4, "chargeStatus": 0, "gunStatus": 2}),
            "charging",
        )

    def test_charge_status_finished(self):
        self.assertEqual(
            util.gun_status_key({"power": 0.0, "chargeStatus": 3, "gunStatus": 4}),
            "finished",
        )

    def test_missing(self):
        self.assertIsNone(util.gun_status_key({}))

    def test_all_outputs_are_valid_enum_options(self):
        samples = [
            {"power": 0, "chargeStatus": 0, "gunStatus": 4},
            {"power": 3, "chargeStatus": 1},
            {"power": 0, "chargeStatus": 3},
            {"power": 0, "chargeStatus": 4},
            {"power": 0, "gunStatus": 4},
        ]
        for sample in samples:
            value = util.gun_status_key(sample)
            self.assertIn(value, util.STATUS_OPTIONS)


if __name__ == "__main__":
    unittest.main()
