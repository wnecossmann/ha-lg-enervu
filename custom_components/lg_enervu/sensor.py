"""Sensors of the LG EnerVu integration."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EnerVuConfigEntry, EnerVuCoordinator, EnerVuData
from .entity import EnerVuEntity


@dataclass(frozen=True, kw_only=True)
class EnerVuSensorDescription(SensorEntityDescription):
    """A sensor and where its value comes from."""

    value_fn: Callable[[EnerVuData], float | datetime | None]
    live: bool = False  # value of the latest quarter hour: unknown when the portal has no recent record


def _power(key: str, attr: str) -> EnerVuSensorDescription:
    return EnerVuSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda data: getattr(data.day, attr),
        live=True,
    )


def _energy(key: str, attr: str) -> EnerVuSensorDescription:
    return EnerVuSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        # Running total of the day; it starts again at zero each day.
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
        value_fn=lambda data: getattr(data.day, attr),
    )


SENSORS: tuple[EnerVuSensorDescription, ...] = (
    _power("pv_power", "pv_power"),
    _power("load_power", "load_power"),
    _power("grid_import_power", "grid_import_power"),
    _power("grid_export_power", "grid_export_power"),
    _power("battery_charge_power", "battery_charge_power"),
    _power("battery_discharge_power", "battery_discharge_power"),
    EnerVuSensorDescription(
        key="battery_soc",
        translation_key="battery_soc",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda data: data.day.battery_soc,
        live=True,
    ),
    _energy("pv_energy", "pv_energy"),
    _energy("load_energy", "load_energy"),
    _energy("direct_energy", "direct_energy"),
    _energy("grid_import_energy", "grid_import_energy"),
    _energy("grid_export_energy", "grid_export_energy"),
    _energy("battery_charge_energy", "battery_charge_energy"),
    _energy("battery_discharge_energy", "battery_discharge_energy"),
    EnerVuSensorDescription(
        key="last_report",
        translation_key="last_report",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.last_report,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: EnerVuConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the sensors of one system."""
    coordinator = entry.runtime_data
    async_add_entities(EnerVuSensor(coordinator, description) for description in SENSORS)


class EnerVuSensor(EnerVuEntity, SensorEntity):
    """One value from the portal."""

    entity_description: EnerVuSensorDescription

    def __init__(self, coordinator: EnerVuCoordinator, description: EnerVuSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | None:
        """Current value."""
        data = self.coordinator.data
        if self.entity_description.live and data.stale:
            return None
        return self.entity_description.value_fn(data)
