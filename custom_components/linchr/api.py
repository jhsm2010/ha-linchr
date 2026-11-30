"""领充云平台 HTTP 客户端。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from .const import (
    API_BASE,
    ORDER_LOOKBACK_DAYS,
    REQUEST_TIMEOUT,
    RESERVE_CHARGE_TYPE,
    RESERVE_TYPE,
    RESERVE_UPDATE_TYPE,
    USER_AGENT,
)
from .util import mask_phone

_LOGGER = logging.getLogger(__name__)


class LinchrError(Exception):
    """领充集成基础异常。"""


class LinchrAuthError(LinchrError):
    """账号或令牌无效。"""


class LinchrApiError(LinchrError):
    """接口调用失败。"""


class LinchrApi:
    """领充 APP 服务端（web.linchr.com.cn）客户端。"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        phone: str,
        password_md5: str,
        token: str | None = None,
        user_uuid: str | None = None,
    ) -> None:
        self._session = session
        self.phone = phone
        self._password_md5 = password_md5
        self._token: str | None = token
        self._login_lock = asyncio.Lock()
        self.user_uuid: str | None = user_uuid
        self.nickname: str | None = None

    @property
    def token(self) -> str | None:
        """当前令牌；由集成写回配置条目做缓存。"""
        return self._token

    def invalidate_token(self) -> None:
        """丢弃本地令牌，强制下次请求重新登录。"""
        self._token = None

    @property
    def account_label(self) -> str:
        return self.nickname or mask_phone(self.phone)

    async def async_login(self) -> None:
        """登录换取 token。并发场景下只登录一次。"""
        async with self._login_lock:
            await self._async_login()

    async def _async_login(self) -> None:
        payload = await self._request(
            "GET",
            "/User/LoginInByPassword",
            params={"phone": self.phone, "password": self._password_md5},
            auth=False,
        )
        data = payload.get("data") or {}
        token = data.get("token")
        if not token:
            raise LinchrAuthError("登录成功但未返回 token")
        self._token = token
        self.user_uuid = data.get("useruuid") or self.user_uuid
        self.nickname = data.get("nickname") or self.nickname
        _LOGGER.debug("领充账号 %s 登录成功", self.account_label)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        auth: bool = True,
        retry_on_auth: bool = True,
    ) -> dict[str, Any]:
        headers = {"accept": "application/json", "user-agent": USER_AGENT}
        token_used: str | None = None
        if auth:
            if self._token is None:
                await self.async_login()
            token_used = self._token
            headers["token"] = token_used

        try:
            async with self._session.request(
                method,
                API_BASE + path,
                params=params,
                json=json_body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as response:
                if response.status in (401, 403):
                    if auth and retry_on_auth:
                        return await self._retry_after_auth(
                            method, path, params, json_body, token_used
                        )
                    raise LinchrAuthError(f"HTTP {response.status}")
                try:
                    payload = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError) as err:
                    raise LinchrApiError(
                        f"{path} 返回非 JSON 数据（HTTP {response.status}）"
                    ) from err
                if response.status >= 400 or not isinstance(payload, dict):
                    raise LinchrApiError(f"{path} 请求失败（HTTP {response.status}）")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise LinchrApiError(f"连接领充服务器失败：{err}") from err

        if payload.get("code") != 1:
            message = str(payload.get("message") or f"code={payload.get('code')}")
            if auth and retry_on_auth and any(
                key in message for key in ("登录", "token", "Token", "过期", "失效", "未授权")
            ):
                return await self._retry_after_auth(
                    method, path, params, json_body, token_used
                )
            raise LinchrAuthError(message) if "登录" in message else LinchrApiError(message)
        return payload

    async def _retry_after_auth(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        json_body: dict[str, Any] | None,
        token_used: str | None,
    ) -> dict[str, Any]:
        """令牌过期时只重新登录一次；若其他并发请求已换新令牌则直接重试。"""
        if self._token and self._token != token_used:
            _LOGGER.debug("领充令牌已由其他请求刷新，直接重试 %s", path)
        else:
            _LOGGER.debug("领充令牌失效，重新登录后重试 %s", path)
            self._token = None
            await self.async_login()
        return await self._request(
            method, path, params=params, json_body=json_body, retry_on_auth=False
        )

    async def _get_data(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        payload = await self._request("GET", path, params=params)
        data = payload.get("data")
        if isinstance(data, dict):
            return data
        return {}

    async def async_get_devices(self) -> list[dict[str, Any]]:
        """获取账号下的充电桩列表。"""
        if self.user_uuid is None:
            await self.async_login()
        payload = await self._request(
            "GET", "/UserDevice/GetDeviceList", params={"uuid": self.user_uuid}
        )
        devices = payload.get("data") or []
        return [d for d in devices if isinstance(d, dict) and d.get("deviceid")]

    async def async_get_realtime(self, device_id: str) -> dict[str, Any]:
        """只读实时数据（电压/电流/功率/状态），单请求，用于高频轮询。"""
        data = await self._get_data(
            "/Statistics/GetChargingRealTimeData", {"deviceid": device_id}
        )
        if not data:
            raise LinchrApiError("读取充电实时数据失败")
        return data

    async def async_get_status_snapshot(self, device_id: str) -> dict[str, dict[str, Any]]:
        """周期电量、预约与四个开关，变化慢，可低频读取。"""
        paths = (
            ("power_info", "/charge/GetPowerInfo"),
            ("reserve", "/charge/GetReserveTime"),
            ("reserve_switch", "/charge/GetReserveSwitch"),
            ("nofeel_switch", "/charge/GetNoFeelSwitch"),
            ("lock_switch", "/charge/GetDeviceLockSwitch"),
            ("local_switch", "/charge/GetLocalChargingSwitch"),
        )
        results = await asyncio.gather(
            *(self._get_data(path, {"deviceid": device_id}) for _, path in paths),
            return_exceptions=True,
        )
        snapshot: dict[str, dict[str, Any]] = {}
        for (key, path), result in zip(paths, results):
            if isinstance(result, LinchrAuthError):
                raise result
            if isinstance(result, Exception):
                _LOGGER.debug("领充接口 %s 读取失败：%s", path, result)
                snapshot[key] = {}
                continue
            snapshot[key] = result
        return snapshot

    async def async_get_gun_snapshot(self, device_id: str) -> dict[str, dict[str, Any]]:
        """一次拉取某台桩的实时数据、周期电量、预约与四个开关。"""
        realtime = await self.async_get_realtime(device_id)
        snapshot = await self.async_get_status_snapshot(device_id)
        snapshot["realtime"] = realtime
        return snapshot

    async def async_get_orders(
        self, device_id: str, days: int = ORDER_LOOKBACK_DAYS, page_size: int = 30
    ) -> dict[str, Any]:
        """拉取最近 N 天充电订单（POST JSON）。"""
        if self.user_uuid is None:
            await self.async_login()
        end = datetime.now().astimezone()
        start = end - timedelta(days=days)
        body = {
            "pageIndex": 1,
            "pageCount": page_size,
            "starttime": start.strftime("%Y-%m-%d %H:%M:%S"),
            "endtime": end.strftime("%Y-%m-%d %H:%M:%S"),
            "deviceid": device_id,
            "uuid": self.user_uuid,
        }
        payload = await self._request("POST", "/Order/GetHistoryOrder", json_body=body)
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    async def async_get_order_page(
        self,
        device_id: str,
        start: datetime,
        end: datetime,
        page_index: int = 1,
        page_count: int = 100,
    ) -> dict[str, Any]:
        """按时间区间取一页订单，用于历史全量拉取。"""
        if self.user_uuid is None:
            await self.async_login()
        body = {
            "pageIndex": int(page_index),
            "pageCount": int(page_count),
            "starttime": start.strftime("%Y-%m-%d %H:%M:%S"),
            "endtime": end.strftime("%Y-%m-%d %H:%M:%S"),
            "deviceid": device_id,
            "uuid": self.user_uuid,
        }
        payload = await self._request("POST", "/Order/GetHistoryOrder", json_body=body)
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    async def async_get_traffic_card(self, device_code: str) -> dict[str, Any]:
        """物联网卡到期信息：querycardendtime?devicecode=<SN>&phone=<账号手机号>。"""
        if not device_code:
            return {}
        payload = await self._request(
            "GET",
            "/trafficcard/querycardendtime",
            params={"devicecode": device_code, "phone": self.phone},
        )
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    async def async_set_parameter(self, device_id: str, param_id: int, enabled: bool) -> None:
        """写开关：GET /charge/SetParameters?deviceid=&pointType=1&ID=&value=0|1。"""
        payload = await self._request(
            "GET",
            "/charge/SetParameters",
            params={
                "deviceid": device_id,
                "pointType": 1,
                "ID": param_id,
                "value": 1 if enabled else 0,
            },
        )
        if payload.get("data") is not True:
            raise LinchrApiError(f"参数 {param_id} 写入未被受理：{payload.get('message')}")

    async def async_set_reserve_window(
        self,
        device_id: str,
        start_hour: int,
        start_minute: int,
        end_hour: int,
        end_minute: int,
        reserve_type: int = RESERVE_TYPE,
    ) -> None:
        """写预约充电时段：POST /charge/SetReserveCharge（时分字段为两位字符串）。"""
        if self.user_uuid is None:
            await self.async_login()
        body = {
            "deviceid": device_id,
            "userid": self.user_uuid,
            "starthour": f"{int(start_hour):02d}",
            "startminute": f"{int(start_minute):02d}",
            "endhour": f"{int(end_hour):02d}",
            "endminute": f"{int(end_minute):02d}",
            "reserveType": int(reserve_type),
            "reserveUpdateType": RESERVE_UPDATE_TYPE,
            "reserveChargeType": RESERVE_CHARGE_TYPE,
        }
        payload = await self._request("POST", "/charge/SetReserveCharge", json_body=body)
        if payload.get("data") is not True:
            raise LinchrApiError(f"预约时段写入未被受理：{payload.get('message')}")

    async def async_start_charge(self, device_id: str) -> None:
        """开始充电：GET /charge/Charge?deviceid=&userid=&usernickname=。"""
        await self._async_charge_command("/charge/Charge", device_id, "启动充电")

    async def async_stop_charge(self, device_id: str) -> None:
        """停止充电：GET /charge/StopCharge?deviceid=&userid=&usernickname=。"""
        await self._async_charge_command("/charge/StopCharge", device_id, "停止充电")

    async def _async_charge_command(self, path: str, device_id: str, action: str) -> None:
        if self.user_uuid is None or self.nickname is None:
            await self.async_login()
        payload = await self._request(
            "GET",
            path,
            params={
                "deviceid": device_id,
                "userid": self.user_uuid,
                "usernickname": self.nickname or "",
            },
        )
        if payload.get("data") is not True:
            message = str(payload.get("message") or "设备未受理")
            raise LinchrApiError(f"{action}失败：{message}")
