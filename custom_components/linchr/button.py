"""按钮：开始充电 / 停止充电（走领充 APP 同款接口）。"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LinchrError
from .coordinator import LinchrCoordinator
from .entity import LinchrEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

# 设备收到指令后要十几秒才在实时数据里体现，分两次回读
POLL_AFTER_COMMAND = (5, 20)


@dataclass(frozen=True, kw_only=True)
class LinchrButtonDescription(ButtonEntityDescription):
    """按钮是启动还是停止。"""

    start: bool


BUTTONS: tuple[LinchrButtonDescription, ...] = (
    LinchrButtonDescription(
        key="start_charge",
        translation_key="start_charge",
        start=True,
        icon="mdi:play-circle",
    ),
    LinchrButtonDescription(
        key="stop_charge",
        translation_key="stop_charge",
        start=False,
        icon="mdi:stop-circle",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台充电桩生成开始/停止两个按钮。"""
    coordinator: LinchrCoordinator = entry.runtime_data
    async_add_entities(
        LinchrChargeButton(coordinator, device_id, description)
        for device_id in coordinator.data
        for description in BUTTONS
    )


class LinchrChargeButton(LinchrEntity, ButtonEntity):
    """点一下即下发一次启动/停止指令。"""

    entity_description: LinchrButtonDescription

    def __init__(
        self,
        coordinator: LinchrCoordinator,
        device_id: str,
        description: LinchrButtonDescription,
    ) -> None:
        super().__init__(coordinator, device_id, platform="button", key=description.key)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}-{description.key}"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        gun = self.gun
        if gun is None:
            return None
        return {
            "charging": gun.charging,
            "charge_status": gun.realtime.get("chargeStatus"),
            "gun_status": gun.realtime.get("gunStatus"),
        }

    async def async_press(self) -> None:
        start = self.entity_description.start
        try:
            if start:
                await self.coordinator.api.async_start_charge(self._device_id)
            else:
                await self.coordinator.api.async_stop_charge(self._device_id)
        except LinchrError as err:
            raise HomeAssistantError(str(err)) from err

        _LOGGER.info(
            "%s %s：%s", self.gun.name if self.gun else self._device_id,
            "启动充电" if start else "停止充电", "指令已下发",
        )
        self.coordinator.invalidate_device_cache(self._device_id)
        self.async_write_ha_state()
        self.hass.async_create_background_task(
            self._async_follow_up(), name="linchr-charge-follow-up"
        )

    async def _async_follow_up(self) -> None:
        """设备状态有延迟，隔几秒回读两次，让实体尽快跟上。"""
        try:
            for delay in POLL_AFTER_COMMAND:
                await asyncio.sleep(delay)
                await self.coordinator.async_request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 后台回读失败不影响按钮
            _LOGGER.debug("充电指令后回读失败", exc_info=True)
