"""Diagnostic sensors: power state, Dante clock, sample rate, IP."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfFrequency
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BlazeAmpConfigEntry
from .coordinator import BlazeAmpCoordinator
from .entity import BlazeAmpEntity
from .pyblazeamp import AmpStatus


def _power_state(state: str | None) -> str:
    v = (state or "").strip().lower()
    return v if v in ("on", "standby") else "unknown"


@dataclass(frozen=True, kw_only=True)
class BlazeAmpSensorDescription(SensorEntityDescription):
    value_fn: Callable[[AmpStatus], str | int | None]


SENSORS: tuple[BlazeAmpSensorDescription, ...] = (
    BlazeAmpSensorDescription(
        key="power_state",
        translation_key="power_state",
        device_class=SensorDeviceClass.ENUM,
        options=["on", "standby", "unknown"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: _power_state(s.state),
    ),
    BlazeAmpSensorDescription(
        key="dante_clock",
        translation_key="dante_clock",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.dante_clock,
    ),
    BlazeAmpSensorDescription(
        key="sample_rate",
        translation_key="sample_rate",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.sample_rate,
    ),
    BlazeAmpSensorDescription(
        key="dante_ip",
        translation_key="dante_ip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.dante_ip,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BlazeAmpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        BlazeAmpSensor(coordinator, desc) for desc in SENSORS
    )


class BlazeAmpSensor(BlazeAmpEntity, SensorEntity):
    entity_description: BlazeAmpSensorDescription

    def __init__(
        self,
        coordinator: BlazeAmpCoordinator,
        description: BlazeAmpSensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | int | None:
        data = self.coordinator.data
        if data is None:
            return None
        return self.entity_description.value_fn(data)
