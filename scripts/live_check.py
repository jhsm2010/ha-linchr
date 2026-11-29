"""只读自检脚本：验证领充接口与实体取值，不依赖 Home Assistant。

用法（密码为 APP 明文密码，脚本自动做 MD5）：
    python scripts/live_check.py --phone 13800000000 --password "明文密码"

或直接传抓包得到的 32 位 MD5：
    python scripts/live_check.py --phone 13800000000 --password-md5 c8af8856...

脚本只发只读请求，不会启动/停止充电，也不会修改任何开关。
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import pathlib
import sys

import aiohttp

ROOT = pathlib.Path(__file__).resolve().parents[1]
API_BASE = "https://web.linchr.com.cn/v1/appserver/api"
UA = {"accept": "application/json", "user-agent": "Dart/3.3 (dart:io)"}

spec = importlib.util.spec_from_file_location(
    "linchr_util", ROOT / "custom_components" / "linchr" / "util.py"
)
assert spec and spec.loader
util = importlib.util.module_from_spec(spec)
sys.modules["linchr_util"] = util
spec.loader.exec_module(util)


async def main(args: argparse.Namespace) -> int:
    password_md5 = args.password_md5 or util.password_to_md5(args.password)
    async with aiohttp.ClientSession(headers=UA) as session:

        async def request(method: str, path: str, *, params=None, body=None, token=None):
            headers = {"token": token} if token else {}
            async with session.request(
                method, API_BASE + path, params=params, json=body, headers=headers, timeout=20
            ) as resp:
                payload = await resp.json(content_type=None)
                if payload.get("code") != 1:
                    raise SystemExit(f"{path} 失败：HTTP {resp.status} {payload.get('message')}")
                return payload

        login = await request(
            "GET",
            "/User/LoginInByPassword",
            params={"phone": args.phone, "password": password_md5},
        )
        token = login["data"]["token"]
        uuid = login["data"]["useruuid"]
        print(f"[登录] {util.mask_phone(args.phone)} uuid={uuid}")

        devices = (await request("GET", "/UserDevice/GetDeviceList", params={"uuid": uuid}, token=token))["data"]
        if not devices:
            print("该账号下没有充电桩")
            return 1

        for device in devices:
            device_id = device["deviceid"]
            print(f"\n[充电桩] {device.get('deviceName')} / {device.get('deviceSN')} / {device_id}")

            snapshot = {}
            for key, path in (
                ("realtime", "/Statistics/GetChargingRealTimeData"),
                ("power_info", "/charge/GetPowerInfo"),
                ("reserve", "/charge/GetReserveTime"),
                ("reserve_switch", "/charge/GetReserveSwitch"),
                ("nofeel_switch", "/charge/GetNoFeelSwitch"),
                ("lock_switch", "/charge/GetDeviceLockSwitch"),
                ("local_switch", "/charge/GetLocalChargingSwitch"),
            ):
                try:
                    snapshot[key] = (
                        await request("GET", path, params={"deviceid": device_id}, token=token)
                    )["data"]
                except SystemExit as exc:
                    print(f"  ! {path} 读取失败：{exc}")
                    snapshot[key] = {}

            realtime = snapshot["realtime"]
            try:
                power = float(realtime.get("power") or 0)
            except (TypeError, ValueError):
                power = 0.0
            charging = power >= 0.1 or realtime.get("chargeStatus") in (1, 2)
            soc_raw = realtime.get("soc")
            soc = None if soc_raw in (0, 0.0, "0") and not charging else soc_raw
            values = {
                "status": util.gun_status_key(realtime),
                "power": realtime.get("power"),
                "voltage": realtime.get("voltage"),
                "current": realtime.get("electric"),
                "soc": soc,
                "session_energy": realtime.get("chargePower"),
                "session_duration": util.parse_duration_minutes(realtime.get("chargeTime")),
                "remaining_time": util.parse_duration_minutes(realtime.get("remainingTime")),
                "price": realtime.get("price"),
                "reserve_window": util.reserve_window(snapshot["reserve"]),
                "last_connect": util.parse_iso_datetime(realtime.get("lastConnectTime")),
                "period_energy": snapshot["power_info"].get("power"),
                "period_count": snapshot["power_info"].get("count"),
                "period_average": snapshot["power_info"].get("averagePower"),
            }
            switches = {
                "reserve_enabled": util.switch_is_on(snapshot["reserve_switch"]),
                "nofeel_enabled": util.switch_is_on(snapshot["nofeel_switch"]),
                "lock_enabled": util.switch_is_on(snapshot["lock_switch"]),
                "local_charging_enabled": util.switch_is_on(snapshot["local_switch"]),
            }
            for key, value in {**values, **switches}.items():
                print(f"  {key:<18} = {value}")

            print(
                f"  raw: gunStatus={realtime.get('gunStatus')} "
                f"chargeStatus={realtime.get('chargeStatus')} gunType={realtime.get('gunType')}"
            )
            if args.orders:
                orders = (
                    await request(
                        "POST",
                        "/Order/GetHistoryOrder",
                        body={
                            "pageIndex": 1,
                            "pageCount": 10,
                            "starttime": args.start,
                            "endtime": args.end,
                            "deviceid": device_id,
                            "uuid": uuid,
                        },
                        token=token,
                    )
                )["data"]
                total, count, last = util.order_stats(orders)
                print(f"  近 7 天：{count} 单 / {total} kWh / 最近一单 {last} kWh（接口 total={orders.get('total')}）")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="领充接口只读自检")
    parser.add_argument("--phone", required=True)
    parser.add_argument("--password", default="")
    parser.add_argument("--password-md5", default="")
    parser.add_argument("--orders", action="store_true", help="同时校验订单接口")
    parser.add_argument("--start", default="2025-11-30 00:00:00")
    parser.add_argument("--end", default="2026-11-30 23:59:59")
    arguments = parser.parse_args()
    if not arguments.password and not arguments.password_md5:
        parser.error("--password 或 --password-md5 至少给一个")
    raise SystemExit(asyncio.run(main(arguments)))
