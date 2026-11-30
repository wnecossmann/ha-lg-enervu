"""Common base of the EnerVu entities."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EnerVuCoordinator


class EnerVuEntity(CoordinatorEntity[EnerVuCoordinator]):
    """An entity of one EnerVu system."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EnerVuCoordinator, key: str) -> None:
        super().__init__(coordinator)
        system = coordinator.data.system
        self._attr_unique_id = f"{coordinator.system_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(coordinator.system_id))},
            name="LG ESS",
            manufacturer="LG Electronics",
            model=system.device_type or None,
            serial_number=system.serial or None,
            configuration_url="https://enervu.lg-ess.com",
        )
