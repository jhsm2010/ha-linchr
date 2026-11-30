"""预约时段实体：开始 / 结束时间，写入 SetReserveCharge。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import time as dt_time

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LinchrError
from .const import RESERVE_TYPE
from .coordinator import LinchrCoordinator
from .entity import LinchrEntity
from .util import reserve_clock

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class LinchrTimeDescription(TimeEntityDescription):
    """是开始时间还是结束时间。"""

    is_start: bool


TIMES: tuple[LinchrTimeDescription, ...] = (
    LinchrTimeDescription(
        key="reserve_start",
        translation_key="reserve_start",
        is_start=True,
        icon="mdi:clock-start",
    ),
    LinchrTimeDescription(
        key="reserve_end",
        translation_key="reserve_end",
        is_start=False,
        icon="mdi:clock-end",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台充电桩生成预约开始/结束时间实体。"""
    coordinator: LinchrCoordinator = entry.runtime_data
    async_add_entities(
        LinchrReserveTime(coordinator, device_id, description)
        for device_id in coordinator.data
        for description in TIMES
    )


class LinchrReserveTime(LinchrEntity, TimeEntity):
    """预约充电时段的一端。"""

    entity_description: LinchrTimeDescription

    def __init__(
        self,
        coordinator: LinchrCoordinator,
        device_id: str,
        description: LinchrTimeDescription,
    ) -> None:
        super().__init__(coordinator, device_id, platform="time", key=description.key)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}-{description.key}"

    @property
    def native_value(self) -> dt_time | None:
        if self.pending_active:
            return self._pending_value
        gun = self.gun
        if gun is None:
            return None
        return reserve_clock(gun.reserve, start=self.entity_description.is_start)

    async def async_set_value(self, value: dt_time) -> None:
        gun = self.gun
        if gun is None:
            raise HomeAssistantError("充电桩数据尚未就绪")

        start = reserve_clock(gun.reserve, start=True) or dt_time(22, 0)
        end = reserve_clock(gun.reserve, start=False) or dt_time(6, 0)
        if self.entity_description.is_start:
            start = value
        else:
            end = value

        try:
            await self.coordinator.api.async_set_reserve_window(
                self._device_id,
                start.hour,
                start.minute,
                end.hour,
                end.minute,
                reserve_type=int(gun.reserve.get("reserveType") or RESERVE_TYPE),
            )
        except LinchrError as err:
            raise HomeAssistantError(f"写入预约时段失败：{err}") from err

        self.set_pending(value)
        self.coordinator.invalidate_device_cache(self._device_id)
        # 本地同步另一端的显示，避免两个实体短暂不一致
        gun.reserve.update(
            {
                "starthour": start.hour,
                "startminute": start.minute,
                "endhour": end.hour,
                "endminute": end.minute,
            }
        )
        self.coordinator.async_set_updated_data(self.coordinator.data)
