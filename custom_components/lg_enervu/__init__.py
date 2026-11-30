"""LG EnerVu: values of an LG ESS storage inverter from the EnerVu web portal."""
from __future__ import annotations

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import EnerVuClient
from .const import CONF_SYSTEM_ID
from .coordinator import EnerVuConfigEntry, EnerVuCoordinator

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: EnerVuConfigEntry) -> bool:
    """Set up one EnerVu system."""
    # A session of its own: the portal keeps the sign-in in cookies.
    session = async_create_clientsession(hass)
    client = EnerVuClient(session, entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
    coordinator = EnerVuCoordinator(hass, entry, client, int(entry.data[CONF_SYSTEM_ID]))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EnerVuConfigEntry) -> bool:
    """Unload one EnerVu system."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
