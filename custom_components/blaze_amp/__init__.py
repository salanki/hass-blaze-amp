"""The Blaze / Origin amplifier integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CLIP_LATCH_SECONDS, DEFAULT_PORT
from .coordinator import BlazeAmpCoordinator, async_discover
from .pyblazeamp import BlazeAmpClient, BlazeAmpConnectionError

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class BlazeAmpRuntimeData:
    client: BlazeAmpClient
    coordinator: BlazeAmpCoordinator


BlazeAmpConfigEntry: TypeAlias = ConfigEntry[BlazeAmpRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: BlazeAmpConfigEntry) -> bool:
    client = BlazeAmpClient(
        entry.data[CONF_HOST],
        entry.data.get(CONF_PORT, DEFAULT_PORT),
        clip_latch_seconds=CLIP_LATCH_SECONDS,
    )
    try:
        info, outputs = await async_discover(client)
    except BlazeAmpConnectionError as err:
        await client.async_close()
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = BlazeAmpCoordinator(hass, client, info, outputs)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await client.async_close()
        raise

    @callback
    def _on_clip() -> None:
        if coordinator.data is not None:
            coordinator.async_set_updated_data(coordinator.data)

    await client.async_start_clip_subscription(_on_clip)

    entry.runtime_data = BlazeAmpRuntimeData(client=client, coordinator=coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BlazeAmpConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.client.async_close()
    return unload_ok
