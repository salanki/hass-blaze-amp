"""Number platform: per-output final analog gain (OUT-n.GAIN)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfSoundPressure
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BlazeAmpConfigEntry
from .const import GAIN_MAX, GAIN_MIN, GAIN_STEP
from .coordinator import BlazeAmpCoordinator
from .entity import BlazeAmpEntity
from .pyblazeamp import BlazeAmpError, OutputInfo


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BlazeAmpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        BlazeAmpGainNumber(coordinator, output)
        for output in coordinator.exposed_outputs
    )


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
        data = self.coordinator.data
        if data is not None and self._output in data.outputs:
            data.outputs[self._output].gain = clamped
            self.coordinator.async_set_updated_data(data)
