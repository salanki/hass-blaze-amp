"""Switch platform: amp power, per-output mute and per-zone mute."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BlazeAmpConfigEntry
from .coordinator import BlazeAmpCoordinator
from .entity import BlazeAmpEntity
from .pyblazeamp import BlazeAmpCommandError, BlazeAmpError, OutputInfo, ZoneInfo


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BlazeAmpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[SwitchEntity] = [BlazeAmpPowerSwitch(coordinator)]
    entities.extend(
        BlazeAmpMuteSwitch(coordinator, output)
        for output in coordinator.exposed_outputs
    )
    entities.extend(
        BlazeAmpZoneMuteSwitch(coordinator, zone) for zone in coordinator.exposed_zones
    )
    async_add_entities(entities)


class BlazeAmpPowerSwitch(BlazeAmpEntity, SwitchEntity):
    """Amp-level power (POWER_ON / POWER_OFF), state from SYSTEM.STATUS.STATE."""

    _attr_translation_key = "power"
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, coordinator: BlazeAmpCoordinator) -> None:
        super().__init__(coordinator, "power")

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        state = (data.state or "").strip().upper()
        if state == "ON":
            return True
        if state == "STANDBY":
            return False
        return None  # unexpected/missing state -> unknown, not "off"

    async def async_turn_on(self, **kwargs: Any) -> None:
        try:
            await self.coordinator.client.async_power_on()
        except BlazeAmpError as err:
            raise HomeAssistantError(f"Failed to power on: {err}") from err
        self._optimistic_state("ON")

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self.coordinator.client.async_power_off()
        except BlazeAmpError as err:
            raise HomeAssistantError(f"Failed to power off: {err}") from err
        self._optimistic_state("STANDBY")

    def _optimistic_state(self, state: str) -> None:
        data = self.coordinator.data
        if data is not None:
            self.coordinator.async_set_updated_data(replace(data, state=state))


class BlazeAmpMuteSwitch(BlazeAmpEntity, SwitchEntity):
    """Per-output mute (OUT-n.MUTE)."""

    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_icon = "mdi:volume-mute"

    def __init__(self, coordinator: BlazeAmpCoordinator, output: OutputInfo) -> None:
        super().__init__(coordinator, f"out_{output.number}_mute")
        self._output = output.number
        self._attr_name = f"{output.name} mute"

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        state = data.outputs.get(self._output)
        return state.mute if state is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_mute(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_mute(False)

    async def _set_mute(self, mute: bool) -> None:
        try:
            await self.coordinator.client.async_set_output_mute(self._output, mute)
        except BlazeAmpError as err:
            raise HomeAssistantError(f"Failed to set mute: {err}") from err
        self.coordinator.apply_optimistic_output(self._output, mute=mute)


class BlazeAmpZoneMuteSwitch(BlazeAmpEntity, SwitchEntity):
    """Zone mute (ZONE-x.MUTE), for one zone or a stereo-linked pair.

    Writes go to the primary zone. When the amp has mute disabled for the zone
    (``MUTE_ENABLE`` off) the state is still shown, but changes are rejected.
    """

    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:volume-mute"

    def __init__(self, coordinator: BlazeAmpCoordinator, zone: ZoneInfo) -> None:
        super().__init__(coordinator, f"zone_{zone.letter.lower()}_mute")
        self._zone = zone.letter
        self._zone_name = zone.name
        self._attr_name = f"{zone.name} zone mute"

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        state = data.zones.get(self._zone)
        return state.mute if state is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_mute(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_mute(False)

    def _disabled_error(self) -> HomeAssistantError:
        return HomeAssistantError(f"{self._zone_name}: mute is disabled for this zone")

    async def _set_mute(self, mute: bool) -> None:
        data = self.coordinator.data
        state = data.zones.get(self._zone) if data is not None else None
        if state is not None and state.mute_locked:
            raise self._disabled_error()
        try:
            await self.coordinator.client.async_set_zone_mute(self._zone, mute)
        except BlazeAmpCommandError as err:
            if err.code == "E128":
                raise self._disabled_error() from err
            raise HomeAssistantError(f"Failed to set zone mute: {err}") from err
        except BlazeAmpError as err:
            raise HomeAssistantError(f"Failed to set zone mute: {err}") from err
        self.coordinator.apply_optimistic_zone(self._zone, mute=mute)
