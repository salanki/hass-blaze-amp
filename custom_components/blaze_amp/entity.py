"""Base entity for the Blaze / Origin amplifier integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BlazeAmpCoordinator


class BlazeAmpEntity(CoordinatorEntity[BlazeAmpCoordinator]):
    """Common device wiring for all amp entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: BlazeAmpCoordinator, key: str) -> None:
        super().__init__(coordinator)
        info = coordinator.info
        self._attr_unique_id = f"{info.serial}_{key}"

    @property
    def device_info(self) -> DeviceInfo:
        info = self.coordinator.info
        connections = set()
        if info.mac:
            connections.add((CONNECTION_NETWORK_MAC, format_mac(info.mac)))
        return DeviceInfo(
            identifiers={(DOMAIN, info.serial)},
            name=info.device_name or info.model_name,
            manufacturer=info.vendor,
            model=info.model_name,
            sw_version=info.firmware,
            serial_number=info.serial,
            connections=connections,
        )
