"""Polling of the EnerVu portal."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import EnerVuAuthError, EnerVuClient, EnerVuDay, EnerVuError, EnerVuSystem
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

    async def _async_update_data(self) -> EnerVuData:
        now = dt_util.now()
        day = (now - DAY_SWITCH_DELAY).date()
        try:
            # The fault flag and the device facts change rarely: read them every sixth poll.
            if self.system is None or self._polls % 6 == 0:
                self.system = await self.client.async_get_system(self.system_id)
            self._polls += 1
            values = await self.client.async_get_day(self.system_id, day, is_today=day == now.date())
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
        return EnerVuData(day=values, system=self.system, last_report=last_report, stale=stale)
