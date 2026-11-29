"""纯函数工具：不依赖 Home Assistant，可独立单测。"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, time as dt_time
from typing import Any

# chargeStatus 语义（云平台返回的充电状态码）
CHARGE_STATUS_MAP: dict[int, str] = {
    0: "idle",
    1: "charging",
    2: "charging",
    3: "finished",
    4: "fault",
    5: "fault",
}

# gunStatus 仅在 chargeStatus 缺失时兜底；4 对应"插枪待机"，需按实车校准
GUN_STATUS_MAP: dict[int, str] = {
    0: "idle",
    1: "idle",
    2: "plugged",
    3: "charging",
    4: "plugged",
}

STATUS_OPTIONS = ["idle", "plugged", "charging", "finished", "fault"]

_DURATION_RE = re.compile(r"^(?:(\d+)\s*小时)?(?:(\d+)\s*分钟)?(?:(\d+)\s*秒)?$")
_ISO_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?([+-]\d{2}:?\d{2}|Z)?$"
)


def password_to_md5(password: str) -> str:
    """领充 APP 登录口令为密码的 MD5 小写十六进制。"""
    return hashlib.md5(password.strip().encode("utf-8")).hexdigest()


def mask_phone(phone: str) -> str:
    """手机号脱敏，用于实体名与日志。"""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 7:
        return digits or "未知账号"
    return f"{digits[:3]}****{digits[-4:]}"


def parse_duration_minutes(value: Any) -> float | None:
    """把 "12:46:51" / "0小时0分钟" / "1小时5分钟30秒" 解析为分钟。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        try:
            numbers = [int(p) for p in parts]
        except ValueError:
            return None
        while len(numbers) < 3:
            numbers.append(0)
        hours, minutes, seconds = numbers[0], numbers[1], numbers[2]
        return round((hours * 3600 + minutes * 60 + seconds) / 60, 1)
    if text in ("0", "无"):
        return 0.0
    match = _DURATION_RE.match(text)
    if not match or not any(match.groups()):
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return round((hours * 3600 + minutes * 60 + seconds) / 60, 1)


def parse_iso_datetime(value: Any) -> datetime | None:
    """解析 "2026-11-29T23:08:52.9587166+08:00" 这类 7 位小数秒时间。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = _ISO_RE.match(text)
    if not match:
        return None
    base, fraction, zone = match.group(1), match.group(2) or "", match.group(3) or ""
    fraction = (fraction + "000000")[:6]
    zone = "+00:00" if zone == "Z" else zone.replace(":", "")
    if zone and len(zone) == 5:
        zone = f"{zone[:3]}:{zone[3:]}"
    normalized = f"{base.replace(' ', 'T')}.{fraction}{zone}"
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def reserve_window(reserve: dict[str, Any] | None) -> str | None:
    """把预约起止时分拼成 "22:10-00:00"。"""
    if not reserve:
        return None
    keys = ("starthour", "startminute", "endhour", "endminute")
    values = [reserve.get(key) for key in keys]
    if any(v is None for v in values):
        return None
    try:
        start_h, start_m, end_h, end_m = (int(v) for v in values)
    except (TypeError, ValueError):
        return None
    return f"{start_h:02d}:{start_m:02d}-{end_h:02d}:{end_m:02d}"


def switch_is_on(switch: dict[str, Any] | None) -> bool | None:
    """开关接口 data.value 为 "0"/"1" 字符串。"""
    if not switch:
        return None
    value = switch.get("value")
    if value is None:
        return None
    return str(value).strip() == "1"


def reserve_clock(reserve: dict[str, Any] | None, *, start: bool) -> dt_time | None:
    """从 GetReserveTime 的 data 取开始或结束的 datetime.time。"""
    if not reserve:
        return None
    hour_key, minute_key = ("starthour", "startminute") if start else ("endhour", "endminute")
    hour, minute = reserve.get(hour_key), reserve.get(minute_key)
    if hour is None or minute is None:
        return None
    try:
        return dt_time(int(hour) % 24, int(minute) % 60)
    except (TypeError, ValueError):
        return None


def order_stats(orders: dict[str, Any] | None) -> tuple[float, int, float | None]:
    """返回（总电量 kWh，订单数，最近一单电量）。"""
    if not orders:
        return 0.0, 0, None
    items = orders.get("orderList") or []
    total_power = 0.0
    counted = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            total_power += float(item.get("power") or 0)
            counted += 1
        except (TypeError, ValueError):
            continue
    last_power = None
    for item in items:
        if isinstance(item, dict) and item.get("power") is not None:
            try:
                last_power = float(item.get("power"))
            except (TypeError, ValueError):
                last_power = None
            break
    return round(total_power, 3), counted, last_power


def gun_status_key(realtime: dict[str, Any] | None) -> str | None:
    """综合功率、chargeStatus、gunStatus 得出对外状态键。"""
    if not realtime:
        return None
    try:
        power = float(realtime.get("power") or 0)
    except (TypeError, ValueError):
        power = 0.0
    if power >= 0.1:
        return "charging"
    charge_status = realtime.get("chargeStatus")
    mapped: str | None = None
    if isinstance(charge_status, (int, float)):
        mapped = CHARGE_STATUS_MAP.get(int(charge_status))
    if mapped in ("charging", "finished", "fault"):
        return mapped
    gun_status = realtime.get("gunStatus")
    if isinstance(gun_status, (int, float)):
        # gunStatus=4 时观察到 lastConnectTime 与插枪事件同步更新，判定为"已插枪待机"
        if int(gun_status) == 4:
            return "plugged"
        fallback = GUN_STATUS_MAP.get(int(gun_status))
        if fallback:
            return fallback
    return mapped


_CARD_EXPIRY_RE = re.compile(
    r"到期时间[:：]\s*(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})"
)


def parse_card_expiry(text: str | None) -> datetime | None:
    """从流量卡提示文案里取 "到期时间:09/30/2027 23:59:59"。"""
    if not text:
        return None
    match = _CARD_EXPIRY_RE.search(str(text))
    if not match:
        return None
    month, day, year, hour, minute, second = (int(x) for x in match.groups())
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def days_until(target: datetime | None, now: datetime | None = None) -> int | None:
    """距目标时间还有多少天（已过期为负数）。"""
    if target is None:
        return None
    reference = now or datetime.now()
    return int((target - reference).days)


def history_start_year(band_year: int | None, years: int, now_year: int) -> int:
    """累计统计的起始年份。

    years > 0：近 N 个自然年（含今年），但不早于设备入网年；
    years = 0：从入网年起全部年份（无入网时间时回退近 3 年）。
    """
    if years > 0:
        start = now_year - years + 1
        if band_year:
            start = max(start, band_year)
    else:
        start = band_year if band_year else now_year - 2
    return min(start, now_year)


def order_statistic_points(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """订单 → 长期统计数据点（每单一点，按时间升序，sum 为累计电量）。

    返回 ``{"start": datetime, "state": 本单电量, "sum": 累计电量}``。
    """
    points: list[tuple[datetime, float]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        raw = row.get("starttime")
        if not isinstance(raw, str) or len(raw) < 19:
            continue
        try:
            start = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S").astimezone()
        except ValueError:
            continue
        try:
            energy = float(row.get("power") or 0)
        except (TypeError, ValueError):
            energy = 0.0
        if energy <= 0:
            continue
        points.append((start, energy))

    points.sort(key=lambda item: item[0])
    data: list[dict[str, Any]] = []
    total = 0.0
    seen: set[datetime] = set()
    for start, energy in points:
        if start in seen:  # 同一秒多单合并为一点
            continue
        seen.add(start)
        value = round(energy, 3)
        total = round(total + value, 3)
        data.append({"start": start, "state": value, "sum": total})
    return data


def statistic_object_id(device_id: str) -> str:
    """外部统计 id 的 object_id 部分，只保留小写字母数字下划线。"""
    cleaned = re.sub(r"[^a-z0-9_]", "_", str(device_id).lower()).strip("_")
    return f"{cleaned[:64]}_energy"


def summarize_orders(rows: list[dict[str, Any]] | None) -> dict[str, Any]:
    """汇总全部订单：总电量、总单数、按年分布、首末时间。"""
    total = 0.0
    sessions = 0
    by_year: dict[str, dict[str, float | int]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            power = float(row.get("power") or 0)
        except (TypeError, ValueError):
            power = 0.0
        total += power
        sessions += 1
        year = str(row.get("starttime") or "")[:4]
        if year.isdigit():
            bucket = by_year.setdefault(year, {"energy": 0.0, "sessions": 0})
            bucket["energy"] = round(bucket["energy"] + power, 3)
            bucket["sessions"] = int(bucket["sessions"]) + 1
    stamps = [
        r.get("starttime")
        for r in (rows or [])
        if isinstance(r, dict) and r.get("starttime")
    ]
    return {
        "total_energy": round(total, 3),
        "sessions": sessions,
        "by_year": by_year,
        "first": min(stamps) if stamps else None,
        "last": max(stamps) if stamps else None,
    }


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_entity_part(value: str) -> str:
    """把序列号等字符串转成 entity_id 片段。"""
    return _SLUG_RE.sub("_", (value or "").lower()).strip("_")


def entity_prefix(serial: str | None, device_id: str) -> str:
    """实体 ID 前缀：序列号优先，缺失时退回 device_id 前 12 位。"""
    prefix = slugify_entity_part(serial or "")
    return prefix or slugify_entity_part(device_id)[:12]


def entity_key_from_unique_id(unique_id: str, device_id: str) -> str | None:
    """从 unique_id 还原 description.key（兼容开关的 control- 前缀）。"""
    remainder = (unique_id or "").removeprefix(f"{device_id}-")
    if remainder == unique_id or not remainder:
        return None
    return remainder.removeprefix("control-")


def entity_id_for(platform: str, prefix: str, key: str) -> str:
    """拼接固定 entity_id：<平台>.<序列号>_<键>。"""
    return f"{platform}.{prefix}_{key}"
