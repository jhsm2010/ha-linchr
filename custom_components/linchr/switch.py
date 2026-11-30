"""可写开关：充电总开关、预约充电、无感充电、设备锁定、本地充电。"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LinchrError
from .const import (
    CHARGE_COMMAND_GRACE_SECONDS,
    CHARGE_POLL_AFTER_COMMAND,
    PARAM_DEVICE_LOCK,
    PARAM_LOCAL_CHARGING,
    PARAM_NOFEEL,
    PARAM_RESERVE,
    WRITE_GRACE_SECONDS,
)
from .coordinator import LinchrCoordinator
from .entity import LinchrEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class LinchrSwitchDescription(SwitchEntityDescription):
    """对应 SetParameters 的参数 ID 与快照里的开关键。"""

    param_id: int
    state_key: str


SWITCHES: tuple[LinchrSwitchDescription, ...] = (
    LinchrSwitchDescription(
        key="reserve_enabled",
        translation_key="reserve_enabled",
        param_id=PARAM_RESERVE,
        state_key="reserve",
        icon="mdi:calendar-clock",
    ),
    LinchrSwitchDescription(
        key="nofeel_enabled",
        translation_key="nofeel_enabled",
        param_id=PARAM_NOFEEL,
        state_key="nofeel",
        icon="mdi:contactless-payment",
    ),
    LinchrSwitchDescription(
        key="lock_enabled",
        translation_key="lock_enabled",
        param_id=PARAM_DEVICE_LOCK,
        state_key="lock",
        icon="mdi:lock",
    ),
    LinchrSwitchDescription(
        key="local_charging_enabled",
        translation_key="local_charging_enabled",
        param_id=PARAM_LOCAL_CHARGING,
        state_key="local",
        icon="mdi:power-plug",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台充电桩生成开关（含充电总开关）。"""
    coordinator: LinchrCoordinator = entry.runtime_data
    entities: list = []
    for device_id in coordinator.data:
        entities.append(LinchrChargeSwitch(coordinator, device_id))
        entities.extend(
            LinchrSwitch(coordinator, device_id, description)
            for description in SWITCHES
        )
    async_add_entities(entities)


class LinchrSwitch(LinchrEntity, SwitchEntity):
    """通过 SetParameters 下发 0/1 的开关。"""

    entity_description: LinchrSwitchDescription

    def __init__(
        self,
        coordinator: LinchrCoordinator,
        device_id: str,
        description: LinchrSwitchDescription,
    ) -> None:
        super().__init__(coordinator, device_id, platform="switch", key=description.key)
        self.entity_description = description
        # 与旧版二进制传感器区分，避免 unique_id 冲突
        self._attr_unique_id = f"{device_id}-control-{description.key}"

    @property
    def is_on(self) -> bool | None:
        if self.pending_active:
            return bool(self._pending_value)
        gun = self.gun
        if gun is None:
            return None
        return gun.switches.get(self.entity_description.state_key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_write(False)

    async def _async_write(self, enabled: bool) -> None:
        try:
            await self.coordinator.api.async_set_parameter(
                self._device_id, self.entity_description.param_id, enabled
            )
        except LinchrError as err:
            raise HomeAssistantError(f"设置失败：{err}") from err
        self.set_pending(enabled)
        self.async_write_ha_state()
        # 重接口有缓存，写入后先失效，下一轮立刻回读真值
        self.coordinator.invalidate_device_cache(self._device_id)
        # 设备参数回读存在延迟（抓包中写入后立即读取仍是旧值），稍后再拉真值
        self.hass.async_create_background_task(
            self._async_delayed_refresh(), name="linchr-delayed-refresh"
        )

    async def _async_delayed_refresh(self) -> None:
        try:
            await asyncio.sleep(WRITE_GRACE_SECONDS)
            self.coordinator.invalidate_device_cache(self._device_id)
            await self.coordinator.async_request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 后台刷新失败不影响实体
            _LOGGER.debug("写后延迟刷新失败", exc_info=True)


class LinchrChargeSwitch(LinchrEntity, SwitchEntity):
    """充电总开关：开=开始充电，关=停止充电，状态跟着设备回读走。"""

    _attr_translation_key = "charge_switch"
    _attr_icon = "mdi:ev-plug-type2"

    def __init__(self, coordinator: LinchrCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id, platform="switch", key="charge_switch")
        self._attr_unique_id = f"{device_id}-charge_switch"

    @property
    def is_on(self) -> bool | None:
        if self.pending_active:
            return bool(self._pending_value)
        gun = self.gun
        if gun is None:
            return None
        return gun.charging

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        gun = self.gun
        if gun is None:
            return None
        return {
            "charge_status": gun.realtime.get("chargeStatus"),
            "gun_status": gun.realtime.get("gunStatus"),
            "power": gun.realtime.get("power"),
            "start_time": gun.realtime.get("startTime"),
            "pending": self.pending_active,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_switch_charge(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_switch_charge(False)

    async def _async_switch_charge(self, start: bool) -> None:
        try:
            if start:
                await self.coordinator.api.async_start_charge(self._device_id)
            else:
                await self.coordinator.api.async_stop_charge(self._device_id)
        except LinchrError as err:
            # 云端拒绝时立即回读真值，避免开关停在错误位置
            raise HomeAssistantError(str(err)) from err

        # 指令已受理，先按目标状态显示，等设备回读覆盖
        self.set_pending(start, CHARGE_COMMAND_GRACE_SECONDS)
        self.async_write_ha_state()
        self.coordinator.invalidate_device_cache(self._device_id)
        self.hass.async_create_background_task(
            self._async_follow_up(), name="linchr-charge-follow-up"
        )

    async def _async_follow_up(self) -> None:
        """设备上报有延迟，隔几秒回读几次，让开关尽快回到真实状态。"""
        try:
            for delay in CHARGE_POLL_AFTER_COMMAND:
                await asyncio.sleep(delay)
                await self.coordinator.async_request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 后台回读失败不影响实体
            _LOGGER.debug("充电开关回读失败", exc_info=True)

