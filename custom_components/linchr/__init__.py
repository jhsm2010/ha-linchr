"""领充充电桩 Home Assistant 集成入口。"""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry

from .api import LinchrApi, LinchrApiError, LinchrAuthError
from .const import (
    CONF_HISTORY_YEARS,
    CONF_PASSWORD_MD5,
    CONF_PHONE,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_USER_UUID,
    DEFAULT_HISTORY_YEARS,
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
    api = LinchrApi(
        session,
        entry.data[CONF_PHONE],
        entry.data[CONF_PASSWORD_MD5],
        token=entry.data.get(CONF_TOKEN),
        user_uuid=entry.data.get(CONF_USER_UUID),
    )
    try:
        # 缓存令牌+uuid 可用时零登录；令牌过期会在请求内自动重登
        await api.async_get_devices()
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

    # 首次配置：本地无历史缓存时后台拉取全部年份充电记录
    await coordinator.async_ensure_lifetime()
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
    """仅扫描间隔或历史年限变化时重载，避免令牌写回触发无谓重启。"""
    coordinator: LinchrCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return
    interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    years = int(entry.options.get(CONF_HISTORY_YEARS, DEFAULT_HISTORY_YEARS))
    if (
        coordinator.update_interval != timedelta(seconds=interval)
        or coordinator.history_years != years
    ):
        await hass.config_entries.async_reload(entry.entry_id)
