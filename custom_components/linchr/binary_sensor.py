"""二进制传感器：是否正在充电。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import LinchrCoordinator, LinchrGunData
from .entity import LinchrEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LinchrBinarySensorDescription(BinarySensorEntityDescription):
    """带取值函数的二进制传感器描述。"""

    is_on_fn: Callable[[LinchrGunData], bool | None]


BINARY_SENSORS: tuple[LinchrBinarySensorDescription, ...] = (
    LinchrBinarySensorDescription(
        key="charging",
        translation_key="charging",
        device_class=BinarySensorDeviceClass.POWER,
        is_on_fn=lambda gun: gun.charging,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台充电桩生成二进制传感器。"""
    coordinator: LinchrCoordinator = entry.runtime_data
    async_add_entities(
        LinchrBinarySensor(coordinator, device_id, description)
        for device_id in coordinator.data
        for description in BINARY_SENSORS
    )


class LinchrBinarySensor(LinchrEntity, BinarySensorEntity):
    """单个桩上的一个二进制传感器。"""

    entity_description: LinchrBinarySensorDescription

    def __init__(
        self,
        coordinator: LinchrCoordinator,
        device_id: str,
        description: LinchrBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, device_id, platform="binary_sensor", key=description.key)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}-{description.key}"

    @property
    def is_on(self) -> bool | None:
        gun = self.gun
        if gun is None:
            return None
        try:
            return self.entity_description.is_on_fn(gun)
        except (TypeError, ValueError, AttributeError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        gun = self.gun
        if gun is None or self.entity_description.key != "charging":
            return None
        return {
            "charge_status": gun.realtime.get("chargeStatus"),
            "gun_status": gun.realtime.get("gunStatus"),
        }
