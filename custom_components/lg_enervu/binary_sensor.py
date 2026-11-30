"""Fault flag of the LG EnerVu integration."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EnerVuConfigEntry, EnerVuCoordinator
from .entity import EnerVuEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: EnerVuConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the fault flag of one system."""
    async_add_entities([EnerVuFault(entry.runtime_data)])


class EnerVuFault(EnerVuEntity, BinarySensorEntity):
    """On while the portal shows an open event for the system."""

    _attr_translation_key = "fault"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: EnerVuCoordinator) -> None:
        super().__init__(coordinator, "fault")

    @property
    def is_on(self) -> bool:
        """True while a fault is open."""
        return self.coordinator.data.system.fault
