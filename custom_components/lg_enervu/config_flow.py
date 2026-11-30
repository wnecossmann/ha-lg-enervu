"""Set-up dialog of the LG EnerVu integration."""
from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import EnerVuAuthError, EnerVuClient, EnerVuError, EnerVuSystem
from .const import CONF_SYSTEM_ID, DOMAIN

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_SYSTEM_ID): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }
)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})


class EnerVuConfigFlow(ConfigFlow, domain=DOMAIN):
    """Asks for the portal account and the system number."""

    VERSION = 1

    async def _async_check(self, email: str, password: str, system_id: int) -> tuple[EnerVuSystem | None, str | None]:
        client = EnerVuClient(async_create_clientsession(self.hass), email, password)
        try:
            await client.login()
            return await client.async_get_system(system_id), None
        except EnerVuAuthError:
            return None, "invalid_auth"
        except EnerVuError as err:
            _LOGGER.warning("EnerVu check failed: %s", err)
            return None, "system_not_found" if "not found" in str(err) or "no access" in str(err) else "cannot_connect"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error while checking the EnerVu account")
            return None, "unknown"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """First and only step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            system_id = int(user_input[CONF_SYSTEM_ID])
            await self.async_set_unique_id(str(system_id))
            self._abort_if_unique_id_configured()
            system, error = await self._async_check(email, user_input[CONF_PASSWORD], system_id)
            if system is not None:
                return self.async_create_entry(
                    title=system.name or f"LG ESS {system_id}",
                    data={CONF_EMAIL: email, CONF_PASSWORD: user_input[CONF_PASSWORD], CONF_SYSTEM_ID: system_id},
                )
            errors["base"] = error or "unknown"
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The portal rejected the stored password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            system, error = await self._async_check(
                entry.data[CONF_EMAIL], user_input[CONF_PASSWORD], int(entry.data[CONF_SYSTEM_ID])
            )
            if system is not None:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]})
            errors["base"] = error or "unknown"
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
        )
