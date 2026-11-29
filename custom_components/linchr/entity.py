"""可写实体的共用基类：设备信息与写后乐观状态。"""
from __future__ import annotations

import time as time_module
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, WEB_URL, WRITE_GRACE_SECONDS
from .coordinator import LinchrCoordinator, LinchrGunData
from .util import entity_id_for, entity_prefix as make_entity_prefix


class LinchrEntity(CoordinatorEntity[LinchrCoordinator]):
    """带设备信息与写操作本地覆盖的实体。"""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: LinchrCoordinator,
        device_id: str,
        *,
        platform: str,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._pending_value: Any = None
        self._pending_until = 0.0
        # entity_id 写死：以设备序列号为前缀，重命名设备或切换语言都不会变
        self.entity_id = entity_id_for(platform, self.entity_prefix, key)

    @property
    def entity_prefix(self) -> str:
        """实体 ID 前缀：序列号优先，缺失时退回 device_id。"""
        info = self.coordinator.device_info_raw(self._device_id) or {}
        return make_entity_prefix(info.get("deviceSN"), self._device_id)

    @property
    def gun(self) -> LinchrGunData | None:
        return (self.coordinator.data or {}).get(self._device_id)

    @property
    def available(self) -> bool:
        return super().available and self.gun is not None

    @property
    def pending_active(self) -> bool:
        return self._pending_value is not None and time_module.monotonic() < self._pending_until

    def set_pending(self, value: Any, seconds: int = WRITE_GRACE_SECONDS) -> None:
        """写成功后短暂显示目标值，等设备回读覆盖。"""
        self._pending_value = value
        self._pending_until = time_module.monotonic() + seconds

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.device_info_raw(self._device_id)
        serial = info.get("deviceSN")
        name = info.get("deviceName") or serial
        if serial and serial not in str(name):
            name = f"{name} {serial}"
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            manufacturer="领充 Linchr",
            model=info.get("modelname") or info.get("deviceName"),
            name=name,
            serial_number=serial,
            sw_version=info.get("version"),
            configuration_url=WEB_URL,
            via_device=(DOMAIN, self.coordinator.account_id),
        )
