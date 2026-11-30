"""Client for the LG EnerVu web portal (https://enervu.lg-ess.com).

The portal has no documented API. This client signs in the way the web page does and reads the
JSON the portal's own charts are drawn from. It depends on aiohttp only, so it can be tested
without Home Assistant.

Quarter-hour records (type=15minutes) carry mean power in W per interval:
  direct_consump_p  PV power used directly in the house
  battChgP          PV power into the battery
  grid_p_sell       power fed into the grid
  grid_p_buy        power drawn from the grid
  battDisP          battery discharge power
  consumption_p     house load
  battSoc           battery state of charge in %
The day's `energyBalance` carries the running totals in Wh.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
import json
import logging
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://enervu.lg-ess.com"
START_PATH = "/v2/installer/main.do"
LOGIN_PATH = "/v2/account/login.do"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HomeAssistant-LG-EnerVu"
TIMEOUT = aiohttp.ClientTimeout(total=60, connect=15)
POWER_KEYS = ("direct_consump_p", "battChgP", "battDisP", "grid_p_sell", "grid_p_buy", "consumption_p")
JSON_HEADERS = {
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*",
}


class EnerVuError(Exception):
    """The portal could not be reached or answered unexpectedly."""


class EnerVuAuthError(EnerVuError):
    """The portal rejected the sign-in."""


class _SessionExpired(EnerVuError):
    """The portal answered like a signed-out session."""


@dataclass
class EnerVuDay:
    """Values of one day as the portal reports them."""

    day: date
    last_report: datetime | None = None  # naive, local time of the system
    # mean power of the latest quarter hour, W
    pv_power: float | None = None
    load_power: float | None = None
    grid_import_power: float | None = None
    grid_export_power: float | None = None
    battery_charge_power: float | None = None
    battery_discharge_power: float | None = None
    battery_soc: float | None = None
    # running totals of the day, kWh
    pv_energy: float | None = None
    load_energy: float | None = None
    direct_energy: float | None = None
    grid_import_energy: float | None = None
    grid_export_energy: float | None = None
    battery_charge_energy: float | None = None
    battery_discharge_energy: float | None = None
    records: int = 0


@dataclass
class EnerVuSystem:
    """Static facts and the fault flag of a system."""

    system_id: int
    name: str = ""
    serial: str = ""
    device_type: str = ""
    fault: bool = False
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


def _num(record: dict[str, Any], key: str) -> float:
    try:
        return float(record.get(key) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _parse_time(text: str) -> datetime | None:
    text = str(text or "")
    if len(text) < 12:
        return None
    try:
        return datetime(int(text[:4]), int(text[4:6]), int(text[6:8]), int(text[8:10]), int(text[10:12]))
    except ValueError:
        return None


def parse_day(day: date, data: dict[str, Any]) -> EnerVuDay:
    """Turn the `data` object of a 15-minute answer into an EnerVuDay."""
    result = EnerVuDay(day=day)
    records = [r for r in (data.get("energyList") or []) if _parse_time(r.get("dateTime"))]
    records.sort(key=lambda r: str(r.get("dateTime")))
    result.records = len(records)
    # The portal opens the record of a quarter hour with zeros and fills it in a few minutes
    # later. A house never draws exactly nothing, so an all-zero record is "not reported yet":
    # take the newest record that carries a value.
    filled = [r for r in records if any(_num(r, key) for key in POWER_KEYS)]
    if filled:
        last = filled[-1]
        result.last_report = _parse_time(last.get("dateTime"))
        result.pv_power = _num(last, "direct_consump_p") + _num(last, "battChgP") + _num(last, "grid_p_sell")
        result.load_power = _num(last, "consumption_p")
        result.grid_import_power = _num(last, "grid_p_buy")
        result.grid_export_power = _num(last, "grid_p_sell")
        result.battery_charge_power = _num(last, "battChgP")
        result.battery_discharge_power = _num(last, "battDisP")
        if last.get("battSoc") is not None:
            result.battery_soc = _num(last, "battSoc")
    balance = data.get("energyBalance") or {}
    if balance:
        result.pv_energy = _num(balance, "totalPvE") / 1000.0
        result.load_energy = _num(balance, "totalConsumpE") / 1000.0
        result.direct_energy = _num(balance, "totalDirectConsumpE") / 1000.0
        result.grid_import_energy = _num(balance, "totalGridEBuy") / 1000.0
        result.grid_export_energy = _num(balance, "totalGridESell") / 1000.0
        result.battery_charge_energy = _num(balance, "totalBattChg") / 1000.0
        result.battery_discharge_energy = _num(balance, "totalBattDis") / 1000.0
    elif not records:
        # A day without any record yet (just after midnight): everything starts at zero.
        result.pv_energy = result.load_energy = result.direct_energy = 0.0
        result.grid_import_energy = result.grid_export_energy = 0.0
        result.battery_charge_energy = result.battery_discharge_energy = 0.0
    return result


class EnerVuClient:
    """Signed-in access to one EnerVu account."""

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._signed_in = False

    async def login(self) -> None:
        """Sign in. Raises EnerVuAuthError if the portal rejects the account."""
        self._signed_in = False
        headers = {"User-Agent": USER_AGENT}
        try:
            async with self._session.get(BASE_URL + START_PATH, headers=headers, timeout=TIMEOUT) as resp:
                await resp.read()
            async with self._session.post(
                BASE_URL + LOGIN_PATH,
                data={"emailAddress": self._email, "pwd": self._password, "redirectUrl": ""},
                headers={**headers, "Referer": BASE_URL + START_PATH},
                timeout=TIMEOUT,
            ) as resp:
                status = resp.status
                landed_on = resp.url.path
                await resp.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise EnerVuError(f"sign-in failed: {type(err).__name__}") from err
        if status >= 500:
            raise EnerVuError(f"sign-in failed: HTTP {status}")
        # A good sign-in is redirected to the dashboard; a rejected one shows the sign-in page again.
        if status >= 400 or landed_on.endswith(LOGIN_PATH):
            raise EnerVuAuthError("the portal rejected e-mail address or password")
        self._signed_in = True

    async def _get_json_once(self, path: str, params: dict[str, str] | None) -> dict[str, Any]:
        try:
            async with self._session.get(
                BASE_URL + path,
                params=params,
                headers={**JSON_HEADERS, "User-Agent": USER_AGENT},
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as resp:
                status = resp.status
                content_type = resp.headers.get("Content-Type", "")
                text = await resp.text(errors="replace")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise EnerVuError(f"{path}: {type(err).__name__}") from err
        if status in (301, 302, 303, 401, 403) or (status == 200 and "json" not in content_type.lower()):
            raise _SessionExpired(f"{path}: HTTP {status}")
        if status != 200:
            raise EnerVuError(f"{path}: HTTP {status}")
        try:
            payload = json.loads(text)
        except ValueError as err:
            raise _SessionExpired(f"{path}: no JSON") from err
        if not isinstance(payload, dict):
            raise EnerVuError(f"{path}: unexpected answer")
        if payload.get("result") not in (None, "OK"):
            raise EnerVuError(f"{path}: {payload.get('result')} {payload.get('resultMessage') or ''}".strip())
        return payload

    async def _get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        if not self._signed_in:
            await self.login()
        try:
            return await self._get_json_once(path, params)
        except _SessionExpired:
            _LOGGER.debug("EnerVu session expired, signing in again")
        await self.login()
        try:
            return await self._get_json_once(path, params)
        except _SessionExpired as err:
            # Signed in a moment ago and still no data: the account cannot see this system.
            raise EnerVuError(f"no access after sign-in ({err})") from err

    async def async_get_system(self, system_id: int) -> EnerVuSystem:
        """Name, serial number and fault flag of a system."""
        payload = await self._get_json(f"/v2/installer/systems/{int(system_id)}/tree")
        tree = (payload.get("data") or {}).get("treeList") or {}
        ess_list = tree.get("esslist") or []
        ess = ess_list[0] if ess_list else {}
        if not tree or (not ess and not tree.get("system_name")):
            raise EnerVuError(f"system {system_id} not found in this account")
        return EnerVuSystem(
            system_id=int(system_id),
            name=str(tree.get("system_name") or ""),
            serial=str(ess.get("ess_serial_no") or ""),
            device_type=str(ess.get("device_type") or ""),
            fault=tree.get("event_yn") == "Y" or ess.get("event_yn") == "Y",
            raw=tree,
        )

    async def async_get_day(self, system_id: int, day: date, is_today: bool) -> EnerVuDay:
        """Quarter-hour records and running totals of one day."""
        stamp = day.strftime("%Y%m%d")
        payload = await self._get_json(
            f"/v2/installer/systems/{int(system_id)}/production/energy/total",
            {
                "startDate": stamp,
                "endDate": stamp,
                "todayYn": "Y" if is_today else "N",
                "callbackId": "1",
                "type": "15minutes",
            },
        )
        return parse_day(day, payload.get("data") or {})
