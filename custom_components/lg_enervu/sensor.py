"""Sensors of the LG EnerVu integration."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import MAX_STRINGS
from .coordinator import EnerVuConfigEntry, EnerVuCoordinator, EnerVuData
from .entity import EnerVuEntity

# Entries shown in the attributes of a message sensor. Home Assistant does not record
# attributes above 16 kB, so the lists stay short.
MAX_EVENTS = 10
MAX_LISTED = 5


@dataclass(frozen=True, kw_only=True)
class EnerVuSensorDescription(SensorEntityDescription):
    """A sensor and where its value comes from."""

    value_fn: Callable[[EnerVuData], float | datetime | str | None]
    attributes_fn: Callable[[EnerVuData], dict[str, Any] | None] | None = None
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


def _open_messages(key: str, level: str) -> EnerVuSensorDescription:
    """Number of open messages of one level; the messages themselves are the attributes."""

    def attributes(data: EnerVuData) -> dict[str, Any] | None:
        if data.alerts is None:
            return None
        return {
            # the events themselves: time, code and text
            "open_events": [event.as_dict(brief=True) for event in data.alerts.open_events(level)[:MAX_EVENTS]],
            # what the portal's dashboard list says about this system
            "dashboard_entries": (data.alerts.listed or {}).get(level, [])[:MAX_LISTED],
        }

    return EnerVuSensorDescription(
        key=key,
        translation_key=key,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.alerts.count(level) if data.alerts is not None else None,
        attributes_fn=attributes,
    )


def _last_event_attributes(data: EnerVuData) -> dict[str, Any] | None:
    if data.alerts is None or data.alerts.latest is None:
        return None
    attributes: dict[str, Any] = dict(data.alerts.latest.as_dict())
    attributes["recent_events"] = [event.as_dict(brief=True) for event in (data.alerts.events or [])[:MAX_EVENTS]]
    return attributes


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
    _open_messages("open_notices", "notice"),
    _open_messages("open_errors", "error"),
    _open_messages("open_faults", "fault"),
    EnerVuSensorDescription(
        key="last_event",
        translation_key="last_event",
        entity_category=EntityCategory.DIAGNOSTIC,
        # The event's name as the portal gives it, code in front: "(P215)Over Temperature Protection".
        value_fn=lambda data: (data.alerts.latest.name or data.alerts.latest.code or None)
        if data.alerts is not None and data.alerts.latest is not None
        else None,
        attributes_fn=_last_event_attributes,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: EnerVuConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create the sensors of one system."""
    coordinator = entry.runtime_data
    async_add_entities(EnerVuSensor(coordinator, description) for description in SENSORS)

    # One sensor per PV string the unit has. The number comes from the portal; if it could
    # not be read at start, the sensors are added as soon as it is known.
    known = 0

    @callback
    def add_string_sensors() -> None:
        nonlocal known
        strings = coordinator.data.strings
        count = min(strings.count, MAX_STRINGS) if strings is not None else 0
        if count > known:
            async_add_entities(EnerVuStringSensor(coordinator, number) for number in range(known + 1, count + 1))
            known = count

    add_string_sensors()
    entry.async_on_unload(coordinator.async_add_listener(add_string_sensors))


class EnerVuSensor(EnerVuEntity, SensorEntity):
    """One value from the portal."""

    entity_description: EnerVuSensorDescription

    def __init__(self, coordinator: EnerVuCoordinator, description: EnerVuSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | str | None:
        """Current value."""
        data = self.coordinator.data
        if self.entity_description.live and data.stale:
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Details of the value, for the message sensors."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class EnerVuStringSensor(EnerVuEntity, SensorEntity):
    """Power of one PV string, mean of the latest quarter hour."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: EnerVuCoordinator, number: int) -> None:
        super().__init__(coordinator, f"pv_string_{number}_power")
        self._attr_translation_key = f"pv_string_{number}_power"
        self._number = number

    @property
    def native_value(self) -> float | None:
        """Current value; unknown when the portal has no recent record."""
        data = self.coordinator.data
        if data.strings is None or data.strings_stale:
            return None
        return data.strings.power.get(self._number)
