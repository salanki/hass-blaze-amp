"""Binary sensors: amp signal presence and per-output clip detection."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BlazeAmpConfigEntry
from .coordinator import BlazeAmpCoordinator
from .entity import BlazeAmpEntity
from .pyblazeamp import AmpStatus, OutputInfo


@dataclass(frozen=True, kw_only=True)
class BlazeAmpBinarySensorDescription(BinarySensorEntityDescription):
    value_fn: Callable[[AmpStatus], bool | None]


AMP_SENSORS: tuple[BlazeAmpBinarySensorDescription, ...] = (
    BlazeAmpBinarySensorDescription(
        key="signal_in",
        translation_key="signal_in",
        device_class=BinarySensorDeviceClass.SOUND,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.signal_in,
    ),
    BlazeAmpBinarySensorDescription(
        key="signal_out",
        translation_key="signal_out",
        device_class=BinarySensorDeviceClass.SOUND,
        value_fn=lambda s: s.signal_out,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BlazeAmpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[BinarySensorEntity] = [
        BlazeAmpSignalSensor(coordinator, desc) for desc in AMP_SENSORS
    ]
    entities.extend(
        BlazeAmpClipSensor(coordinator, output)
        for output in coordinator.exposed_outputs
    )
    async_add_entities(entities)


class BlazeAmpSignalSensor(BlazeAmpEntity, BinarySensorEntity):
    """Amp-level signal presence (SYSTEM.STATUS.SIGNAL_IN / SIGNAL_OUT)."""

    entity_description: BlazeAmpBinarySensorDescription

    def __init__(
        self,
        coordinator: BlazeAmpCoordinator,
        description: BlazeAmpBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        return self.entity_description.value_fn(data)


class BlazeAmpClipSensor(BlazeAmpEntity, BinarySensorEntity):
    """Per-output clip indicator.

    Clip flags arrive only via the SUBSCRIBE stream (they are not pollable) and
    are momentary, so the client latches a clip for a short window. The sensor
    reports that latched 'recently clipped' state.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: BlazeAmpCoordinator, output: OutputInfo) -> None:
        super().__init__(coordinator, f"out_{output.number}_clip")
        self._output = output.number
        self._attr_name = f"{output.name} recent clip"

    @property
    def is_on(self) -> bool:
        return self.coordinator.client.clip_active(self._output)
