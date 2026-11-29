"""领充充电桩 Home Assistant 集成入口。"""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry

from .api import LinchrApi, LinchrApiError, LinchrAuthError
from .const import (
    CONF_PASSWORD_MD5,
    CONF_PHONE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    WEB_URL,
)
from .coordinator import LinchrCoordinator
from .util import mask_phone

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.TIME]

type LinchrConfigEntry = ConfigEntry[LinchrCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: LinchrConfigEntry) -> bool:
    """登录领充账号，初始化协调器并加载实体平台。"""
    session = async_get_clientsession(hass)
    api = LinchrApi(session, entry.data[CONF_PHONE], entry.data[CONF_PASSWORD_MD5])
    try:
        await api.async_login()
    except LinchrAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except LinchrApiError as err:
        raise ConfigEntryNotReady(str(err)) from err

    scan_interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    coordinator = LinchrCoordinator(hass, entry, api, scan_interval)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    # 账号设备作为父节点，各充电桩挂在其下
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, coordinator.account_id)},
        name=f"领充账号 {mask_phone(api.phone)}",
        manufacturer="领充 Linchr",
        model="云平台账号",
        entry_type=dr.DeviceEntryType.SERVICE,
        configuration_url=WEB_URL,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LinchrConfigEntry) -> bool:
    """卸载实体平台。"""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """保留旧版本条目迁移入口。"""
    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: LinchrConfigEntry, device: DeviceEntry
) -> bool:
    """仅允许删除已不在账号下的充电桩。"""
    coordinator: LinchrCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return True
    identifiers = {ident[1] for ident in device.identifiers if ident[0] == DOMAIN}
    return not (identifiers & set(coordinator.data or {}))


async def _async_options_updated(hass: HomeAssistant, entry: LinchrConfigEntry) -> None:
    """扫描间隔变更后重载。"""
    await hass.config_entries.async_reload(entry.entry_id)
