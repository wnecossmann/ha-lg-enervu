"""Polling of the EnerVu portal."""
from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import date, datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    EnerVuAlerts,
    EnerVuAuthError,
    EnerVuClient,
    EnerVuDay,
    EnerVuError,
    EnerVuStrings,
    EnerVuSystem,
)
from .const import DAY_SWITCH_DELAY, DOMAIN, STALE_AFTER, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

ENERGY_FIELDS = (
    "pv_energy",
    "load_energy",
    "direct_energy",
    "grid_import_energy",
    "grid_export_energy",
    "battery_charge_energy",
    "battery_discharge_energy",
)

type EnerVuConfigEntry = ConfigEntry[EnerVuCoordinator]


@dataclass
class EnerVuData:
    """What the entities read."""

    day: EnerVuDay
    system: EnerVuSystem
    last_report: datetime | None  # timezone aware
    stale: bool
    strings: EnerVuStrings | None = None  # None: not read yet
    strings_stale: bool = True
    alerts: EnerVuAlerts | None = None  # None: not read yet


class EnerVuCoordinator(DataUpdateCoordinator[EnerVuData]):
    """Reads the current day every few minutes."""

    config_entry: EnerVuConfigEntry

    def __init__(self, hass: HomeAssistant, entry: EnerVuConfigEntry, client: EnerVuClient, system_id: int) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN}_{system_id}", update_interval=UPDATE_INTERVAL)
        self.client = client
        self.system_id = system_id
        self.system: EnerVuSystem | None = None
        self._polls = 0
        self._floor_day: date | None = None
        self._floor: dict[str, float] = {}
        self._strings: EnerVuStrings | None = None
        self._alerts = EnerVuAlerts()
        self._failing: set[str] = set()

    async def _extra[T](self, what: str, call: Awaitable[T]) -> T | None:
        """Read something the main values do not depend on; None if the portal fails on it.

        The string values and the messages come from other pages of the portal than the main
        values. A problem there must not take the main values away, so it is logged, once
        per run of failures, and the last value is kept.
        """
        try:
            result = await call
        except EnerVuAuthError:
            raise
        except EnerVuError as err:
            if what not in self._failing:
                self._failing.add(what)
                _LOGGER.warning("EnerVu: %s cannot be read: %s", what, err)
            return None
        self._failing.discard(what)
        return result

    async def _async_update_data(self) -> EnerVuData:
        now = dt_util.now()
        day = (now - DAY_SWITCH_DELAY).date()
        try:
            # The fault flag and the device facts change rarely: read them every sixth poll.
            if self.system is None or self._polls % 6 == 0:
                self.system = await self.client.async_get_system(self.system_id)
            self._polls += 1
            is_today = day == now.date()
            values = await self.client.async_get_day(self.system_id, day, is_today=is_today)
            strings = await self._extra("PV strings", self.client.async_get_strings(self.system_id, day, is_today))
            listed = await self._extra("alert list", self.client.async_get_alert_list(self.system_id))
            events = await self._extra("event list", self.client.async_get_events(self.system_id))
        except EnerVuAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except EnerVuError as err:
            raise UpdateFailed(str(err)) from err

        # The daily counters must never step back within a day: Home Assistant would read a
        # smaller value as a new day and count the whole total a second time.
        if self._floor_day != day:
            self._floor_day = day
            self._floor = {}
        for name in ENERGY_FIELDS:
            value = getattr(values, name)
            if value is None:
                continue
            value = max(value, self._floor.get(name, 0.0))
            self._floor[name] = value
            setattr(values, name, value)

        last_report = None
        if values.last_report is not None:
            last_report = values.last_report.replace(tzinfo=dt_util.get_default_time_zone())
        stale = last_report is None or now - last_report > STALE_AFTER

        if strings is not None:
            self._strings = strings
        strings_stale = True
        if self._strings is not None and self._strings.last_report is not None:
            strings_report = self._strings.last_report.replace(tzinfo=dt_util.get_default_time_zone())
            strings_stale = now - strings_report > STALE_AFTER

        # A list that could not be read keeps its last content; a new object each time, so
        # the entities never see a half-changed one.
        self._alerts = EnerVuAlerts(
            listed=listed if listed is not None else self._alerts.listed,
            events=events if events is not None else self._alerts.events,
        )
        return EnerVuData(
            day=values,
            system=self.system,
            last_report=last_report,
            stale=stale,
            strings=self._strings,
            strings_stale=strings_stale,
            alerts=self._alerts,
        )
