"""Switch platform: amp power and per-output mute."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BlazeAmpConfigEntry
from .coordinator import BlazeAmpCoordinator
from .entity import BlazeAmpEntity
from .pyblazeamp import BlazeAmpError, OutputInfo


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
