"""Config flow for the Blaze / Origin amplifier integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT

from .const import DEFAULT_PORT, DOMAIN, P_DEVICE_NAME, P_SERIAL
from .pyblazeamp import BlazeAmpClient, BlazeAmpError


def _schema(host: str = "", port: int = DEFAULT_PORT) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=host): str,
            vol.Optional(CONF_PORT, default=port): vol.All(
                int, vol.Range(min=1, max=65535)
            ),
        }
    )


async def _probe(host: str, port: int) -> tuple[str, str]:
    """Connect and return ``(serial, device_name)``; raises on failure."""
    client = BlazeAmpClient(host, port)
    try:
        data = await client.async_get([P_SERIAL, P_DEVICE_NAME])
    finally:
        await client.async_close()
    serial = data.get(P_SERIAL)
    if not serial:
        raise BlazeAmpError("no serial returned")
    return serial, data.get(P_DEVICE_NAME) or host


class BlazeAmpConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST]
            port = user_input.get(CONF_PORT, DEFAULT_PORT)
            try:
                serial, name = await _probe(host, port)
            except (BlazeAmpError, OSError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured(
                    updates={CONF_HOST: host, CONF_PORT: port}
                )
                return self.async_create_entry(
                    title=name,
                    data={CONF_HOST: host, CONF_PORT: port},
                )

        return self.async_show_form(
            step_id="user", data_schema=_schema(), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            host = user_input[CONF_HOST]
            port = user_input.get(CONF_PORT, DEFAULT_PORT)
            try:
                serial, _ = await _probe(host, port)
            except (BlazeAmpError, OSError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_PORT: port}
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(
                entry.data.get(CONF_HOST, ""),
                entry.data.get(CONF_PORT, DEFAULT_PORT),
            ),
            errors=errors,
        )
