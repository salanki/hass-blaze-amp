"""The Blaze / Origin amplifier integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er

from .const import CLIP_LATCH_SECONDS, DEFAULT_PORT
from .coordinator import (
    BlazeAmpCoordinator,
    async_discover,
    async_discover_zones,
    async_zones_lost_to_bridges,
)
from .pyblazeamp import AmpInfo, BlazeAmpClient, BlazeAmpConnectionError, OutputInfo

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
        zones = await async_discover_zones(client, outputs)
        lost_zones = await async_zones_lost_to_bridges(client, outputs, zones)
    except BlazeAmpConnectionError as err:
        await client.async_close()
        raise ConfigEntryNotReady(str(err)) from err

    _remove_bridged_entities(hass, entry, info, outputs, lost_zones)
    coordinator = BlazeAmpCoordinator(hass, client, info, outputs, zones)

    @callback
    def _on_clip() -> None:
        # Clip flags are momentary and pushed off the poll cycle. Wake the clip
        # entities to re-read the latch without resetting the poll timer or
        # marking polled status data as freshly updated.
        coordinator.async_update_listeners()

    try:
        await coordinator.async_config_entry_first_refresh()
        await client.async_start_clip_subscription(_on_clip)
        entry.runtime_data = BlazeAmpRuntimeData(client=client, coordinator=coordinator)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await client.async_close()
        raise
    return True


@callback
def _remove_bridged_entities(
    hass: HomeAssistant,
    entry: BlazeAmpConfigEntry,
    info: AmpInfo,
    outputs: list[OutputInfo],
    lost_zones: list[str],
) -> None:
    """Drop entities left over from before an output was bridged.

    A channel taken over by its odd partner (BTL / 70V / 100V) no longer
    affects the audio, so its gain / mute / clip entities are not created; nor
    are the zone gain / mute of a zone that partner was the last active output
    of. Remove any the registry still holds from earlier setups; they come back
    if the bridge is undone and the entry reloads.
    """
    stale = {
        f"{info.serial}_out_{o.takes_over}_{suffix}"
        for o in outputs
        if o.takes_over is not None
        for suffix in ("gain", "mute", "clip")
    } | {
        f"{info.serial}_zone_{letter.lower()}_{suffix}"
        for letter in lost_zones
        for suffix in ("gain", "mute")
    }
    if not stale:
        return
    ent_reg = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if entity.unique_id in stale:
            _LOGGER.debug("Removing %s: output is bridged", entity.entity_id)
            ent_reg.async_remove(entity.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: BlazeAmpConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.client.async_close()
    return unload_ok
