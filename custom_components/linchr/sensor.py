"""传感器实体：实时状态、功率、电量、预约与订单统计。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, WEB_URL
from .coordinator import LinchrCoordinator, LinchrGunData
from .util import STATUS_OPTIONS

PARALLEL_UPDATES = 0

PRICE_UNIT = "CNY/kWh"


def _float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, kw_only=True)
class LinchrSensorDescription(SensorEntityDescription):
    """带取值函数的传感器描述。"""

    value_fn: Callable[[LinchrGunData], Any]


SENSORS: tuple[LinchrSensorDescription, ...] = (
    LinchrSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=list(STATUS_OPTIONS),
        icon="mdi:ev-station",
        value_fn=lambda gun: gun.status_key,
    ),
    LinchrSensorDescription(
        key="power",
        translation_key="power",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:flash",
        value_fn=lambda gun: _float(gun.realtime.get("power")),
    ),
    LinchrSensorDescription(
        key="voltage",
        translation_key="voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda gun: _float(gun.realtime.get("voltage")),
    ),
    LinchrSensorDescription(
        key="current",
        translation_key="current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=lambda gun: _float(gun.realtime.get("electric")),
    ),
    LinchrSensorDescription(
        key="soc",
        translation_key="soc",
        native_unit_of_measurement="%",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:battery-charging",
        value_fn=lambda gun: gun.soc,
    ),
    LinchrSensorDescription(
        key="session_energy",
        translation_key="session_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        icon="mdi:lightning-bolt",
        value_fn=lambda gun: _float(gun.realtime.get("chargePower")),
    ),
    LinchrSensorDescription(
        key="session_duration",
        translation_key="session_duration",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:timer-outline",
        value_fn=lambda gun: gun.session_duration,
    ),
    LinchrSensorDescription(
        key="remaining_time",
        translation_key="remaining_time",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:hourglass",
        value_fn=lambda gun: gun.remaining_time,
    ),
    LinchrSensorDescription(
        key="price",
        translation_key="price",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        icon="mdi:cash",
        value_fn=lambda gun: _float(gun.realtime.get("price")),
    ),
    LinchrSensorDescription(
        key="reserve_window",
        translation_key="reserve_window",
        icon="mdi:calendar-clock",
        value_fn=lambda gun: gun.reserve_window,
    ),
    LinchrSensorDescription(
        key="last_connect",
        translation_key="last_connect",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:plug",
        value_fn=lambda gun: gun.last_connect,
    ),
    LinchrSensorDescription(
        key="period_energy",
        translation_key="period_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-bar",
        value_fn=lambda gun: _float(gun.power_info.get("power")),
    ),
    LinchrSensorDescription(
        key="period_count",
        translation_key="period_count",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:counter",
        value_fn=lambda gun: _float(gun.power_info.get("count")),
    ),
    LinchrSensorDescription(
        key="period_average",
        translation_key="period_average",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-line",
        value_fn=lambda gun: _float(gun.power_info.get("averagePower")),
    ),
    LinchrSensorDescription(
        key="week_energy",
        translation_key="week_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:calendar-week",
        value_fn=lambda gun: gun.week_energy,
    ),
    LinchrSensorDescription(
        key="week_sessions",
        translation_key="week_sessions",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:format-list-numbered",
        value_fn=lambda gun: gun.week_sessions,
    ),
    LinchrSensorDescription(
        key="last_session_energy",
        translation_key="last_session_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        icon="mdi:history",
        value_fn=lambda gun: gun.last_session_energy,
    ),
    LinchrSensorDescription(
        key="card_expiry",
        translation_key="card_expiry",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sim",
        value_fn=lambda gun: gun.card_expiry,
    ),
    LinchrSensorDescription(
        key="card_days_left",
        translation_key="card_days_left",
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:calendar-remove",
        value_fn=lambda gun: gun.card_days_left,
    ),
    LinchrSensorDescription(
        key="lifetime_energy",
        translation_key="lifetime_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=1,
        icon="mdi:battery-heart-variant",
        value_fn=lambda gun: gun.lifetime_energy,
    ),
    LinchrSensorDescription(
        key="lifetime_sessions",
        translation_key="lifetime_sessions",
        state_class=SensorStateClass.TOTAL,
        icon="mdi:counter",
        value_fn=lambda gun: gun.lifetime_sessions,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """为每台充电桩生成传感器。"""
    coordinator: LinchrCoordinator = entry.runtime_data
    async_add_entities(
        LinchrSensor(coordinator, device_id, description)
        for device_id in coordinator.data
        for description in SENSORS
    )


class LinchrSensor(CoordinatorEntity[LinchrCoordinator], SensorEntity):
    """单个桩上的一个传感器。"""

    _attr_has_entity_name = True
    entity_description: LinchrSensorDescription

    def __init__(
        self,
        coordinator: LinchrCoordinator,
        device_id: str,
        description: LinchrSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}-{description.key}"

    @property
    def _gun(self) -> LinchrGunData | None:
        return (self.coordinator.data or {}).get(self._device_id)

    @property
    def available(self) -> bool:
        return super().available and self._gun is not None

    @property
    def native_value(self) -> Any:
        gun = self._gun
        if gun is None:
            return None
        try:
            return self.entity_description.value_fn(gun)
        except (TypeError, ValueError, AttributeError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        gun = self._gun
        if gun is None:
            return None
        key = self.entity_description.key
        if key == "status":
            return {
                "gun_status": gun.realtime.get("gunStatus"),
                "charge_status": gun.realtime.get("chargeStatus"),
                "gun_name": gun.realtime.get("gunName"),
                "gun_type": gun.realtime.get("gunType"),
                "device_code": gun.realtime.get("deviceCode"),
                "last_connect_time": gun.realtime.get("lastConnectTime"),
            }
        if key == "lifetime_energy":
            return {
                "by_year": gun.lifetime_by_year,
                "window_years": gun.lifetime.get("years"),
                "first_session": gun.lifetime.get("first"),
                "last_session": gun.lifetime.get("last"),
                "updated": gun.lifetime.get("updated"),
            }
        if key == "card_days_left":
            return {
                "iccid": gun.info.get("iccid"),
                "alert": gun.traffic.get("falg"),
                "message": gun.traffic.get("info"),
                "checked_at": gun.traffic.get("time"),
            }
        return None

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.device_info_raw(self._device_id)
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            manufacturer="领充 Linchr",
            model=info.get("modelname") or info.get("deviceName"),
            name=info.get("deviceName") or info.get("deviceSN"),
            serial_number=info.get("deviceSN"),
            sw_version=info.get("version"),
            configuration_url=WEB_URL,
            via_device=(DOMAIN, self.coordinator.account_id),
        )
