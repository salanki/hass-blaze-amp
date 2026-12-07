"""Number platform: per-output gain (OUT-n.GAIN) and per-zone gain (ZONE-x.GAIN)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfSoundPressure
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BlazeAmpConfigEntry
from .const import GAIN_MAX, GAIN_MIN, GAIN_STEP, ZONE_GAIN_MAX, ZONE_GAIN_MIN
from .coordinator import BlazeAmpCoordinator
from .entity import BlazeAmpEntity
from .pyblazeamp import (
    BlazeAmpCommandError,
    BlazeAmpError,
    OutputInfo,
    ZoneInfo,
    ZoneState,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BlazeAmpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[NumberEntity] = [
        BlazeAmpGainNumber(coordinator, output)
        for output in coordinator.exposed_outputs
    ]
    entities.extend(
        BlazeAmpZoneGainNumber(coordinator, zone)
        for zone in coordinator.exposed_zones
    )
    async_add_entities(entities)


class BlazeAmpGainNumber(BlazeAmpEntity, NumberEntity):
    """Final analog output gain in dB.

    The protocol accepts unclamped values, so the slider is bounded to a safe
    musical range and the value is clamped again before writing.
    """

    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = GAIN_MIN
    _attr_native_max_value = GAIN_MAX
    _attr_native_step = GAIN_STEP
    _attr_native_unit_of_measurement = UnitOfSoundPressure.DECIBEL
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:tune-vertical"

    def __init__(self, coordinator: BlazeAmpCoordinator, output: OutputInfo) -> None:
        super().__init__(coordinator, f"out_{output.number}_gain")
        self._output = output.number
        self._attr_name = f"{output.name} gain"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is None:
            return None
        state = data.outputs.get(self._output)
        return state.gain if state is not None else None

    async def async_set_native_value(self, value: float) -> None:
        clamped = min(GAIN_MAX, max(GAIN_MIN, value))
        try:
            await self.coordinator.client.async_set_output_gain(self._output, clamped)
        except BlazeAmpError as err:
            raise HomeAssistantError(f"Failed to set gain: {err}") from err
        self.coordinator.apply_optimistic_output(self._output, gain=clamped)


class BlazeAmpZoneGainNumber(BlazeAmpEntity, NumberEntity):
    """Zone gain in dB (ZONE-x.GAIN), for one zone or a stereo-linked pair.

    The range follows the zone's own GAIN_MIN/GAIN_MAX. Reads and writes go to
    the primary zone. While a GPIO wall volume control owns the zone the value
    is still shown, but changes are rejected.
    """

    _attr_mode = NumberMode.SLIDER
    _attr_native_step = GAIN_STEP
    _attr_native_unit_of_measurement = UnitOfSoundPressure.DECIBEL
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:volume-high"

    def __init__(self, coordinator: BlazeAmpCoordinator, zone: ZoneInfo) -> None:
        super().__init__(coordinator, f"zone_{zone.letter.lower()}_gain")
        self._zone = zone.letter
        self._zone_name = zone.name
        self._attr_name = f"{zone.name} zone gain"

    @property
    def _state(self) -> ZoneState | None:
        data = self.coordinator.data
        return data.zones.get(self._zone) if data is not None else None

    @property
    def native_min_value(self) -> float:
        state = self._state
        if state is None or state.gain_min is None:
            return ZONE_GAIN_MIN
        return state.gain_min

    @property
    def native_max_value(self) -> float:
        state = self._state
        if state is None or state.gain_max is None:
            return ZONE_GAIN_MAX
        return state.gain_max

    @property
    def native_value(self) -> float | None:
        state = self._state
        return state.gain if state is not None else None

    def _locked_error(self) -> HomeAssistantError:
        return HomeAssistantError(
            f"{self._zone_name} gain is controlled by a wall volume control"
        )

    async def async_set_native_value(self, value: float) -> None:
        state = self._state
        if state is not None and state.gain_locked:
            raise self._locked_error()
        clamped = min(self.native_max_value, max(self.native_min_value, value))
        try:
            await self.coordinator.client.async_set_zone_gain(self._zone, clamped)
        except BlazeAmpCommandError as err:
            if err.code == "E126":
                raise self._locked_error() from err
            raise HomeAssistantError(f"Failed to set zone gain: {err}") from err
        except BlazeAmpError as err:
            raise HomeAssistantError(f"Failed to set zone gain: {err}") from err
        self.coordinator.apply_optimistic_zone(self._zone, gain=clamped)
