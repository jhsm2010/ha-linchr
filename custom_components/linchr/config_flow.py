"""配置流程：手机号 + 密码登录领充账号。"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import LinchrApi, LinchrApiError, LinchrAuthError
from .const import (
    CONF_PASSWORD,
    CONF_PASSWORD_IS_MD5,
    CONF_PASSWORD_MD5,
    CONF_PHONE,
    CONF_HISTORY_YEARS,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_USER_UUID,
    DEFAULT_HISTORY_YEARS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_HISTORY_YEARS,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .util import mask_phone, password_to_md5

_LOGGER = logging.getLogger(__name__)


def _years_key() -> vol.All:
    return vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_HISTORY_YEARS))


def _build_schema(
    phone: str | None = None,
    default_is_md5: bool = False,
) -> vol.Schema:
    phone_key = vol.Required(CONF_PHONE, default=phone) if phone else vol.Required(CONF_PHONE)
    return vol.Schema(
        {
            phone_key: str,
            vol.Required(CONF_PASSWORD): str,
            vol.Optional(CONF_PASSWORD_IS_MD5, default=default_is_md5): bool,
        }
    )


def _resolve_password_md5(user_input: dict[str, Any]) -> str:
    password = str(user_input[CONF_PASSWORD]).strip()
    if user_input.get(CONF_PASSWORD_IS_MD5):
        return password.lower()
    return password_to_md5(password)


async def _validate_credentials(
    flow: ConfigFlow, phone: str, password_md5: str
) -> tuple[str | None, list[dict[str, Any]], str | None]:
    """登录并取设备列表，返回 (错误键, 设备列表, 账号 uuid)。"""
    api = LinchrApi(async_get_clientsession(flow.hass), phone, password_md5)
    try:
        await api.async_login()
        devices = await api.async_get_devices()
    except LinchrAuthError:
        return "invalid_auth", [], None
    except LinchrApiError:
        return "cannot_connect", [], None
    except Exception:  # noqa: BLE001 - 配置流程需要兜底
        _LOGGER.exception("领充登录出现未预期错误")
        return "unknown", [], None
    if not devices:
        return "no_devices", [], None
    return None, devices, api.user_uuid


class LinchrConfigFlow(ConfigFlow, domain=DOMAIN):
    """领充账号登录配置。"""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            phone = str(user_input[CONF_PHONE]).strip()
            password_md5 = _resolve_password_md5(user_input)
            error, _devices, user_uuid = await _validate_credentials(
                self, phone, password_md5
            )
            if error:
                errors["base"] = error
            else:
                await self.async_set_unique_id(user_uuid or phone)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"领充 {mask_phone(phone)}",
                    data={
                        CONF_PHONE: phone,
                        CONF_PASSWORD_MD5: password_md5,
                        CONF_USER_UUID: user_uuid,
                    },
                    options={
                        CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                        CONF_HISTORY_YEARS: int(
                            user_input.get(CONF_HISTORY_YEARS, DEFAULT_HISTORY_YEARS)
                        ),
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema().extend(
                {
                    vol.Optional(
                        CONF_HISTORY_YEARS, default=DEFAULT_HISTORY_YEARS
                    ): _years_key()
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry: ConfigEntry | None = getattr(self, "_reauth_entry", None)
        if entry is None:
            return self.async_abort(reason="reauth_failed")
        errors: dict[str, str] = {}
        if user_input is not None:
            phone = str(user_input[CONF_PHONE]).strip()
            password_md5 = _resolve_password_md5(user_input)
            error, _devices, _uuid = await _validate_credentials(
                self, phone, password_md5
            )
            if error:
                errors["base"] = error
            else:
                new_data = {
                    key: value
                    for key, value in entry.data.items()
                    if key != CONF_TOKEN
                }
                new_data[CONF_PHONE] = phone
                new_data[CONF_PASSWORD_MD5] = password_md5
                return self.async_update_reload_and_abort(entry, data=new_data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_build_schema(phone=entry.data.get(CONF_PHONE)),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LinchrOptionsFlow()


class LinchrOptionsFlow(OptionsFlow):
    """扫描间隔设置。"""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        current = int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        years = int(options.get(CONF_HISTORY_YEARS, DEFAULT_HISTORY_YEARS))
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): vol.All(
                        vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
                    ),
                    vol.Required(CONF_HISTORY_YEARS, default=years): _years_key(),
                }
            ),
        )
