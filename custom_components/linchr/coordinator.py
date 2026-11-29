"""数据协调器：轮询领充云平台并缓存为实体可用的数据结构。"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import LinchrApi, LinchrApiError, LinchrAuthError, LinchrError
from .const import DOMAIN, ORDER_REFRESH_SECONDS
from .util import (
    gun_status_key,
    order_stats,
    parse_duration_minutes,
    parse_iso_datetime,
    reserve_window,
    switch_is_on,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class LinchrGunData:
    """一台桩（单枪）的合并快照。"""

    info: dict[str, Any]
    realtime: dict[str, Any]
    power_info: dict[str, Any]
    reserve: dict[str, Any]
    switches: dict[str, bool | None] = field(default_factory=dict)
    orders: dict[str, Any] = field(default_factory=dict)
    orders_at: datetime | None = None

    @property
    def device_id(self) -> str:
        return str(self.info.get("deviceid"))

    @property
    def name(self) -> str:
        return str(self.info.get("deviceName") or self.info.get("deviceSN") or self.device_id)

    @property
    def status_key(self) -> str | None:
        return gun_status_key(self.realtime)

    @property
    def charging(self) -> bool:
        try:
            if float(self.realtime.get("power") or 0) >= 0.1:
                return True
        except (TypeError, ValueError):
            pass
        charge_status = self.realtime.get("chargeStatus")
        return isinstance(charge_status, (int, float)) and int(charge_status) in (1, 2)

    @property
    def soc(self) -> float | None:
        value = self.realtime.get("soc")
        try:
            soc = float(value) if value is not None else None
        except (TypeError, ValueError):
            return None
        if soc is None:
            return None
        # 交流桩无 BMS 时 SOC 恒为 0，未充电阶段不暴露 0 值以免误导
        if soc == 0 and not self.charging:
            return None
        return soc

    @property
    def session_duration(self) -> float | None:
        return parse_duration_minutes(self.realtime.get("chargeTime"))

    @property
    def remaining_time(self) -> float | None:
        return parse_duration_minutes(self.realtime.get("remainingTime"))

    @property
    def last_connect(self) -> datetime | None:
        return parse_iso_datetime(self.realtime.get("lastConnectTime"))

    @property
    def reserve_window(self) -> str | None:
        return reserve_window(self.reserve)

    @property
    def week_energy(self) -> float:
        return order_stats(self.orders)[0]

    @property
    def week_sessions(self) -> int:
        return order_stats(self.orders)[1]

    @property
    def last_session_energy(self) -> float | None:
        return order_stats(self.orders)[2]


class LinchrCoordinator(DataUpdateCoordinator[dict[str, LinchrGunData]]):
    """按扫描间隔刷新所有桩。"""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: LinchrApi,
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}-{api.account_label}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.api = api
        self.entry = entry
        self.account_id = api.user_uuid or api.phone
        self._device_info: dict[str, dict[str, Any]] = {}
        self._orders_cache: dict[str, tuple[datetime, dict[str, Any]]] = {}
        self._known_ids: set[str] = set()
        self._initialized = False

    # ---- 对外辅助 ----
    def device_info_raw(self, device_id: str) -> dict[str, Any]:
        return self._device_info.get(device_id, {})

    # ---- 刷新 ----
    async def _async_update_data(self) -> dict[str, LinchrGunData]:
        try:
            devices = await self.api.async_get_devices()
        except LinchrAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LinchrApiError as err:
            raise UpdateFailed(str(err)) from err

        self._device_info = {str(d["deviceid"]): d for d in devices}
        new_ids = set(self._device_info) - self._known_ids
        if self._initialized and new_ids:
            _LOGGER.info("领充账号下发现新充电桩 %s，重新加载集成", new_ids)
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

        device_ids = list(self._device_info)
        results = await asyncio.gather(
            *(self._async_fetch_gun(device_id) for device_id in device_ids),
            return_exceptions=True,
        )

        data: dict[str, LinchrGunData] = {}
        failures: list[str] = []
        for device_id, result in zip(device_ids, results):
            if isinstance(result, LinchrAuthError):
                raise ConfigEntryAuthFailed(str(result)) from result
            if isinstance(result, Exception):
                failures.append(f"{device_id}: {result}")
                continue
            data[device_id] = result
        if not data:
            raise UpdateFailed("；".join(failures) or "未读取到任何充电桩数据")
        if failures:
            _LOGGER.debug("部分充电桩刷新失败：%s", "；".join(failures))

        self._known_ids = set(self._device_info)
        self._initialized = True
        return data

    async def _async_fetch_gun(self, device_id: str) -> LinchrGunData:
        snapshot = await self.api.async_get_gun_snapshot(device_id)
        orders, orders_at = await self._async_orders(device_id)
        return LinchrGunData(
            info=self._device_info[device_id],
            realtime=snapshot.get("realtime", {}),
            power_info=snapshot.get("power_info", {}),
            reserve=snapshot.get("reserve", {}),
            switches={
                "reserve": switch_is_on(snapshot.get("reserve_switch")),
                "nofeel": switch_is_on(snapshot.get("nofeel_switch")),
                "lock": switch_is_on(snapshot.get("lock_switch")),
                "local": switch_is_on(snapshot.get("local_switch")),
            },
            orders=orders,
            orders_at=orders_at,
        )

    async def _async_orders(self, device_id: str) -> tuple[dict[str, Any], datetime | None]:
        cached = self._orders_cache.get(device_id)
        now = datetime.now(timezone.utc)
        if cached and (now - cached[0]).total_seconds() < ORDER_REFRESH_SECONDS:
            return cached[1], cached[0]
        try:
            orders = await self.api.async_get_orders(device_id)
        except LinchrAuthError:
            raise
        except LinchrError as err:
            _LOGGER.debug("读取 %s 充电订单失败：%s", device_id, err)
            if cached:
                return cached[1], cached[0]
            return {}, None
        self._orders_cache[device_id] = (now, orders)
        return orders, now
