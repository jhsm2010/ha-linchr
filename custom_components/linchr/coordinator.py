"""数据协调器：轮询领充云平台、鉴权自愈、全部年份历史汇总。"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import LinchrApi, LinchrApiError, LinchrAuthError, LinchrError
from .const import (
    AUTH_RETRY_LIMIT,
    CARD_WARNING_DAYS,
    CONF_HISTORY_YEARS,
    CONF_TOKEN,
    CONF_USER_UUID,
    DEFAULT_HISTORY_YEARS,
    DOMAIN,
    HEAVY_REFRESH_SECONDS,
    LIFETIME_MAX_PAGES_PER_YEAR,
    LIFETIME_REFRESH_SECONDS,
    ORDER_REFRESH_SECONDS,
    STORAGE_KEY_TEMPLATE,
    STORAGE_VERSION,
    TRAFFIC_REFRESH_SECONDS,
)
from .statistics import async_import_orders
from .util import (
    days_until,
    gun_status_key,
    history_start_year,
    order_stats,
    parse_card_expiry,
    parse_duration_minutes,
    parse_iso_datetime,
    reserve_window,
    summarize_orders,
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
    traffic: dict[str, Any] = field(default_factory=dict)
    lifetime: dict[str, Any] = field(default_factory=dict)
    polled_at: datetime | None = None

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

    # ---- 物联网卡 ----
    @property
    def card_expiry(self) -> datetime | None:
        return parse_card_expiry(self.traffic.get("info"))

    @property
    def card_days_left(self) -> int | None:
        return days_until(self.card_expiry)

    # ---- 全部年份历史 ----
    @property
    def lifetime_energy(self) -> float | None:
        value = self.lifetime.get("total_energy")
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def lifetime_sessions(self) -> int | None:
        value = self.lifetime.get("sessions")
        return int(value) if isinstance(value, (int, float)) else None

    @property
    def lifetime_by_year(self) -> dict[str, Any]:
        value = self.lifetime.get("by_year")
        return value if isinstance(value, dict) else {}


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
        self._heavy_cache: dict[str, tuple[datetime, dict[str, dict[str, Any]]]] = {}
        self._traffic_cache: dict[str, tuple[datetime, dict[str, Any]]] = {}
        self._known_ids: set[str] = set()
        self._initialized = False
        self._auth_failures = 0
        self._store: Store = Store(
            hass, STORAGE_VERSION, STORAGE_KEY_TEMPLATE.format(entry_id=entry.entry_id)
        )
        self._lifetime: dict[str, Any] = {}
        self._lifetime_task: asyncio.Task | None = None
        self._lifetime_loaded = False
        self._card_notified: dict[str, str] = {}
        self._history_years = int(
            entry.options.get(CONF_HISTORY_YEARS, DEFAULT_HISTORY_YEARS)
        )

    # ---- 对外辅助 ----
    @property
    def history_years(self) -> int:
        return self._history_years

    def device_info_raw(self, device_id: str) -> dict[str, Any]:
        return self._device_info.get(device_id, {})

    def lifetime_for(self, device_id: str) -> dict[str, Any]:
        devices = self._lifetime.get("devices")
        if isinstance(devices, dict):
            summary = devices.get(device_id)
            if isinstance(summary, dict):
                return summary
        return {}

    # ---- 刷新 ----
    async def _async_update_data(self) -> dict[str, LinchrGunData]:
        try:
            devices = await self._async_devices_with_retry()
        except ConfigEntryAuthFailed:
            raise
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
        self._sync_token()
        self._notify_card_expiry(data)
        return data

    # ---- 通知 ----
    def _notify_card_expiry(self, data: dict[str, LinchrGunData]) -> None:
        """物联网卡剩余天数不足阈值时，每天在 HA 消息中心提示一次。"""
        today = datetime.now().date().isoformat()
        for device_id, gun in data.items():
            days = gun.card_days_left
            if days is None or days > CARD_WARNING_DAYS:
                continue
            if self._card_notified.get(device_id) == today:
                continue
            expiry = gun.card_expiry
            persistent_notification.async_create(
                self.hass,
                (
                    f"充电桩「{gun.name}」的物联网卡将于 "
                    f"{expiry:%Y-%m-%d %H:%M} 到期，还剩 {days} 天。"
                    f"\nICCID：{gun.info.get('iccid') or '—'}"
                    "\n到期后设备将无法远程控制，请及时在领充 APP 续费。"
                ),
                title="充电桩物联网卡即将到期",
                notification_id=f"linchr_{self.entry.entry_id}_{device_id}_card",
            )
            self._card_notified[device_id] = today
            _LOGGER.info("物联网卡剩余 %s 天，已发送到期提醒", days)

    def _notify_auth_failed(self, detail: str) -> None:
        persistent_notification.async_create(
            self.hass,
            (
                f"领充账号连续 {AUTH_RETRY_LIMIT} 次自动登录失败：{detail}\n"
                "集成已暂停刷新。请检查网络，或在集成卡片上点「重新认证」更新密码。"
            ),
            title="领充账号登录失败",
            notification_id=f"linchr_{self.entry.entry_id}_auth",
        )

    def _dismiss_auth_notice(self) -> None:
        persistent_notification.async_dismiss(
            self.hass, f"linchr_{self.entry.entry_id}_auth"
        )

    async def _async_devices_with_retry(self) -> list[dict[str, Any]]:
        """鉴权失效时先自动重新登录再试；连续失败才走重新认证流程。"""
        try:
            return await self.api.async_get_devices()
        except LinchrAuthError as err:
            self._auth_failures += 1
            if self._auth_failures >= AUTH_RETRY_LIMIT:
                self._auth_failures = 0
                self._notify_auth_failed(str(err))
                raise ConfigEntryAuthFailed(f"连续 {AUTH_RETRY_LIMIT} 次登录失败：{err}") from err

            _LOGGER.warning(
                "领充令牌失效（%s），第 %s 次自动重新登录", err, self._auth_failures
            )
            self.api.invalidate_token()
            try:
                await self.api.async_login()
                devices = await self.api.async_get_devices()
            except LinchrAuthError as retry_err:
                raise UpdateFailed(f"自动重新登录失败：{retry_err}") from retry_err
            except LinchrApiError as retry_err:
                raise UpdateFailed(f"自动重新登录失败：{retry_err}") from retry_err
            self._auth_failures = 0
            self._dismiss_auth_notice()
            _LOGGER.info("领充自动重新登录成功")
            return devices

    def _sync_token(self) -> None:
        """令牌与 uuid 变化时写入配置条目，减少下次启动的登录次数。"""
        token = self.api.token
        uuid = self.api.user_uuid
        data = dict(self.entry.data)
        changed = False
        if token and data.get(CONF_TOKEN) != token:
            data[CONF_TOKEN] = token
            changed = True
        if uuid and data.get(CONF_USER_UUID) != uuid:
            data[CONF_USER_UUID] = uuid
            changed = True
        if changed:
            self.hass.config_entries.async_update_entry(self.entry, data=data)

    async def _async_fetch_gun(self, device_id: str) -> LinchrGunData:
        # 实时数据每轮都拉；重接口与物联网卡按缓存周期取，避免把一轮扫描拖长
        realtime_task = self.api.async_get_realtime(device_id)
        heavy_task = self._async_heavy(device_id)
        traffic_task = self._async_traffic(device_id)
        orders_task = self._async_orders(device_id)
        realtime, heavy, traffic, orders_pair = await asyncio.gather(
            realtime_task, heavy_task, traffic_task, orders_task
        )
        orders, orders_at = orders_pair
        info = self._device_info[device_id]
        return LinchrGunData(
            info=info,
            realtime=realtime,
            power_info=heavy.get("power_info", {}),
            reserve=heavy.get("reserve", {}),
            switches={
                "reserve": switch_is_on(heavy.get("reserve_switch")),
                "nofeel": switch_is_on(heavy.get("nofeel_switch")),
                "lock": switch_is_on(heavy.get("lock_switch")),
                "local": switch_is_on(heavy.get("local_switch")),
            },
            orders=orders,
            orders_at=orders_at,
            traffic=traffic,
            lifetime=self.lifetime_for(device_id),
            polled_at=datetime.now(timezone.utc),
        )

    async def _async_heavy(self, device_id: str) -> dict[str, dict[str, Any]]:
        """周期电量/预约/开关快照，按 HEAVY_REFRESH_SECONDS 缓存。"""
        cached = self._heavy_cache.get(device_id)
        now = datetime.now(timezone.utc)
        if cached and (now - cached[0]).total_seconds() < HEAVY_REFRESH_SECONDS:
            return cached[1]
        try:
            snapshot = await self.api.async_get_status_snapshot(device_id)
        except LinchrAuthError:
            raise
        except LinchrError as err:
            _LOGGER.debug("读取 %s 状态快照失败：%s", device_id, err)
            return cached[1] if cached else {}
        self._heavy_cache[device_id] = (now, snapshot)
        return snapshot

    async def _async_traffic(self, device_id: str) -> dict[str, Any]:
        """物联网卡到期信息，按 TRAFFIC_REFRESH_SECONDS 缓存。"""
        cached = self._traffic_cache.get(device_id)
        now = datetime.now(timezone.utc)
        if cached and (now - cached[0]).total_seconds() < TRAFFIC_REFRESH_SECONDS:
            return cached[1]
        info = self._device_info.get(device_id) or {}
        try:
            traffic = await self.api.async_get_traffic_card(str(info.get("deviceSN") or ""))
        except LinchrAuthError:
            raise
        except LinchrError as err:
            _LOGGER.debug("读取物联网卡信息失败：%s", err)
            return cached[1] if cached else {}
        self._traffic_cache[device_id] = (now, traffic)
        return traffic

    def invalidate_device_cache(self, device_id: str) -> None:
        """写入后清掉重接口缓存，下一轮立刻回读真值。"""
        self._heavy_cache.pop(device_id, None)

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

    # ---- 全部年份历史 ----
    async def async_ensure_lifetime(self) -> None:
        """首次配置时载入本地缓存，缺失或过期则后台全量拉取所有年份。"""
        if not self._lifetime_loaded:
            stored = await self._store.async_load()
            if isinstance(stored, dict) and isinstance(stored.get("devices"), dict):
                self._lifetime = stored
            self._lifetime_loaded = True
            self._apply_lifetime()

        if not self._lifetime_needs_refresh():
            return
        if self._lifetime_task is not None and not self._lifetime_task.done():
            return
        _LOGGER.info("开始拉取领充全部年份充电记录")
        self._lifetime_task = self.hass.async_create_background_task(
            self._async_refresh_lifetime(), name="linchr-lifetime-history"
        )

    def _lifetime_needs_refresh(self) -> bool:
        # 缓存里没有成功写入统计的标记时，即使汇总还在有效期内也要重算一次，
        # 否则升级到带统计功能的版本后永远补不上统计表。
        if "recorder" in self.hass.config.components and not self._lifetime.get(
            "stats_written"
        ):
            return True
        if int(self._lifetime.get("years") or 0) != self._history_years:
            return True
        updated = parse_iso_datetime(self._lifetime.get("updated"))
        if updated is None:
            return True
        if updated.tzinfo is None:
            updated = updated.astimezone()
        return (datetime.now(timezone.utc) - updated).total_seconds() >= LIFETIME_REFRESH_SECONDS

    async def _async_refresh_lifetime(self) -> None:
        devices = dict(self._device_info)
        if not devices:
            try:
                devices = {str(d["deviceid"]): d for d in await self.api.async_get_devices()}
            except LinchrError as err:
                _LOGGER.debug("拉取历史前获取设备列表失败：%s", err)
                return

        summaries: dict[str, dict[str, Any]] = {}
        rows_by_device: dict[str, list[dict[str, Any]]] = {}
        for device_id, info in devices.items():
            try:
                rows = await self._async_fetch_all_orders(device_id, info)
            except LinchrAuthError:
                raise
            except LinchrError as err:
                _LOGGER.debug("拉取 %s 全部历史失败：%s", device_id, err)
                continue
            summary = summarize_orders(rows)
            summary["updated"] = datetime.now().isoformat(timespec="seconds")
            summaries[device_id] = summary
            rows_by_device[device_id] = rows
            _LOGGER.info(
                "领充历史汇总 %s：%s 单 / %s kWh",
                device_id,
                summary["sessions"],
                summary["total_energy"],
            )

        if not summaries:
            return
        self._lifetime = {
            "updated": datetime.now().isoformat(timespec="seconds"),
            "years": self._history_years,
            "devices": summaries,
        }
        await self._store.async_save(self._lifetime)
        self._apply_lifetime()
        if self.data:
            self.async_set_updated_data(self.data)

        # 明细写入长期统计，供折线图卡片使用（实体本身不变）
        written = 0
        for device_id, rows in rows_by_device.items():
            info = devices.get(device_id) or {}
            name = str(info.get("deviceName") or info.get("deviceSN") or device_id)
            try:
                if await async_import_orders(self.hass, device_id, name, rows):
                    written += 1
            except Exception as err:  # noqa: BLE001 - 统计写入失败不影响实体
                _LOGGER.warning("写入 %s 充电明细统计失败：%s", device_id, err)

        # 记一次尝试结果：成功记时间，失败记 failed，避免每次启动都重拉
        self._lifetime["stats_written"] = (
            datetime.now().isoformat(timespec="seconds") if written else "failed"
        )
        await self._store.async_save(self._lifetime)

    async def _async_fetch_all_orders(
        self, device_id: str, info: dict[str, Any]
    ) -> list[dict[str, Any]]:
        now = datetime.now()
        band = parse_iso_datetime(info.get("bandTime"))
        start_year = history_start_year(band.year if band else None, self._history_years, now.year)
        rows: list[dict[str, Any]] = []
        for year in range(start_year, now.year + 1):
            collected = 0
            for page in range(1, LIFETIME_MAX_PAGES_PER_YEAR + 1):
                data = await self.api.async_get_order_page(
                    device_id,
                    datetime(year, 1, 1),
                    datetime(year, 12, 31, 23, 59, 59),
                    page_index=page,
                    page_count=100,
                )
                items = data.get("orderList") or []
                total = int(data.get("total") or 0)
                if not items:
                    # 该年没有记录，直接跳过剩余分页
                    if page == 1:
                        _LOGGER.debug("领充 %s 在 %s 年无充电记录，跳过", device_id, year)
                    break
                rows.extend(items)
                collected += len(items)
                if collected >= total:
                    break
        return rows

    def _apply_lifetime(self) -> None:
        for device_id, gun in (self.data or {}).items():
            gun.lifetime = self.lifetime_for(device_id)
