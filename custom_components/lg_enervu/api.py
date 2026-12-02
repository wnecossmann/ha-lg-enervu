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

The PV view of the same day carries `string1P` ... `string5P` (W) per quarter hour and
`pvStringCnt`, the number of strings the unit has.

Messages come from two places:
  the dashboard list (alertNtcList / alertErrList / alertfltList) names the systems that have
  an open notice / error / fault: system_id, system_name, generation, time_diff (age in hours);
  the event list of a system carries the events themselves: status (Open / Close), alert
  (Notice / Error / Alert), eventDevice, eventCode, eventName, description, tips,
  eventStartTime, eventEndTime, eventResult.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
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
MAX_STRINGS = 5
STRING_KEYS = tuple(f"string{number}P" for number in range(1, MAX_STRINGS + 1))
# Classes of messages: name here, list in the dashboard answer, `alert` value in the event list.
ALERT_LEVELS = ("notice", "error", "fault")
ALERT_LISTS = {"notice": "alertNtcList", "error": "alertErrList", "fault": "alertfltList"}
EVENT_LEVELS = {"notice": "notice", "error": "error", "alert": "fault", "fault": "fault"}
EVENT_ROWS = 20
# Texts are cut, so that what ends up in the attributes of an entity stays small.
TEXT_LIMIT = 200
ENTRY_TEXT_LIMIT = 100
ENTRY_FIELDS = 12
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


@dataclass
class EnerVuStrings:
    """Power of the PV strings in the latest quarter hour."""

    count: int = 0
    last_report: datetime | None = None  # naive, local time of the system
    power: dict[int, float] = field(default_factory=dict)  # string number -> W


@dataclass
class EnerVuEvent:
    """One line of a system's event list."""

    status: str = ""  # "Open" or "Close"
    level: str = ""  # "notice", "error", "fault" or what the portal sent
    device: str = ""
    code: str = ""
    name: str = ""
    description: str = ""
    tips: str = ""
    start: str = ""  # ISO time with offset, as the portal sends it
    end: str = ""
    result: str = ""

    @property
    def is_open(self) -> bool:
        """True while the portal has not closed the event."""
        return self.status.lower() == "open"

    def as_dict(self, brief: bool = False) -> dict[str, str]:
        """The filled fields, for display; `brief` leaves out the advice and the way it ended."""
        fields = {
            "start": self.start,
            "end": self.end,
            "status": self.status,
            "level": self.level,
            "device": self.device,
            "code": self.code,
            "text": self.name,
            "description": self.description,
        }
        if not brief:
            fields["tips"] = self.tips
            fields["result"] = self.result
        return {key: value for key, value in fields.items() if value}


@dataclass
class EnerVuAlerts:
    """Messages of one system: the dashboard list and the event list."""

    # level -> entries of the dashboard list that belong to the system; None: list not read
    listed: dict[str, list[dict[str, Any]]] | None = None
    # newest first; None: event list not read
    events: list[EnerVuEvent] | None = None

    def open_events(self, level: str) -> list[EnerVuEvent]:
        """Events of one level the portal has not closed yet."""
        return [event for event in self.events or [] if event.is_open and event.level == level]

    def count(self, level: str) -> int | None:
        """Number of open messages of one level, None if nothing could be read."""
        if self.listed is None and self.events is None:
            return None
        # The dashboard list may name a system once however many events are open, so the
        # event list counts as well: the larger figure is the number of open messages.
        return max(len((self.listed or {}).get(level, [])), len(self.open_events(level)))

    @property
    def latest(self) -> EnerVuEvent | None:
        """The event that started last."""
        return self.events[0] if self.events else None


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


def _short(value: Any, limit: int = TEXT_LIMIT) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _short_time(value: Any) -> str:
    """ISO time without the fraction of a second: 06:18:51.000+01:00 becomes 06:18:51+01:00."""
    text = _short(value, 40)
    head, dot, tail = text.partition(".")
    return head + tail.lstrip("0123456789") if dot else text


def _started(event: EnerVuEvent) -> datetime:
    """Start of an event in UTC, for sorting; events without a readable time sort last."""
    try:
        when = datetime.fromisoformat(event.start)
    except ValueError:
        return datetime.min
    return when.replace(tzinfo=None) - (when.utcoffset() or timedelta(0))


def parse_strings(data: dict[str, Any]) -> EnerVuStrings:
    """Turn the `data` object of the PV view (15 minutes) into an EnerVuStrings."""
    try:
        count = int(data.get("pvStringCnt") or 0)
    except (TypeError, ValueError):
        count = 0
    result = EnerVuStrings(count=max(0, min(count, MAX_STRINGS)))
    records = [r for r in (data.get("energyList") or []) if isinstance(r, dict) and _parse_time(r.get("dateTime"))]
    records.sort(key=lambda r: str(r.get("dateTime")))
    # Same rule as in parse_day: the newest record that carries a value. The records of this
    # view carry the house load too, so at night the newest record counts with zero for
    # every string, which is right.
    filled = [r for r in records if any(_num(r, key) for key in POWER_KEYS + STRING_KEYS)]
    if filled:
        last = filled[-1]
        result.last_report = _parse_time(last.get("dateTime"))
        result.power = {number: _num(last, f"string{number}P") for number in range(1, result.count + 1)}
    return result


def parse_alert_list(system_id: int, data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Entries of the dashboard lists that belong to one system, by level.

    The lists were empty whenever they were looked at; the portal's page reads system_id,
    system_name, generation and time_diff from an entry. Every simple value of an entry is
    kept, so the first real entry shows what else there is.
    """
    result: dict[str, list[dict[str, Any]]] = {}
    for level, list_name in ALERT_LISTS.items():
        entries = data.get(list_name)
        kept: list[dict[str, Any]] = []
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            try:
                if int(entry.get("system_id", entry.get("systemId"))) != int(system_id):
                    continue
            except (TypeError, ValueError):
                continue  # an entry without a system cannot be said to be ours
            simple: dict[str, Any] = {}
            for key, value in entry.items():
                if value is None or value == "" or isinstance(value, (dict, list)):
                    continue
                simple[str(key)] = value if isinstance(value, (bool, int, float)) else _short(value, ENTRY_TEXT_LIMIT)
                if len(simple) >= ENTRY_FIELDS:
                    break
            kept.append(simple)
        result[level] = kept
    return result


def parse_events(data: dict[str, Any]) -> list[EnerVuEvent]:
    """Turn the `data` object of a system's event list into events, newest first."""
    events: list[EnerVuEvent] = []
    for item in data.get("eventList") or []:
        if not isinstance(item, dict):
            continue
        level = _short(item.get("alert"), 20).lower()
        events.append(
            EnerVuEvent(
                status=_short(item.get("status"), 20),
                level=EVENT_LEVELS.get(level, level),
                device=_short(item.get("eventDevice"), 40),
                code=_short(item.get("eventCode"), 20),
                name=_short(item.get("eventName")),
                description=_short(item.get("description")),
                tips=_short(item.get("tips")),
                start=_short_time(item.get("eventStartTime")),
                end=_short_time(item.get("eventEndTime")),
                result=_short(item.get("eventResult"), 40),
            )
        )
    events.sort(key=_started, reverse=True)
    return events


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

    async def _get_json_once(
        self, path: str, params: dict[str, str] | None, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        headers = {**JSON_HEADERS, "User-Agent": USER_AGENT}
        data = None
        if body is not None:
            # The portal's page asks for its lists with a POST that carries JSON.
            headers["Content-Type"] = "application/json"
            data = json.dumps(body)
        try:
            async with self._session.request(
                "GET" if body is None else "POST",
                BASE_URL + path,
                params=params,
                data=data,
                headers=headers,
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

    async def _get_json(
        self, path: str, params: dict[str, str] | None = None, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Read JSON from the portal; with `body` the request is a POST that carries it as JSON."""
        if not self._signed_in:
            await self.login()
        try:
            return await self._get_json_once(path, params, body)
        except _SessionExpired:
            _LOGGER.debug("EnerVu session expired, signing in again")
        await self.login()
        try:
            return await self._get_json_once(path, params, body)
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

    async def async_get_strings(self, system_id: int, day: date, is_today: bool) -> EnerVuStrings:
        """Number of PV strings and their power in the latest quarter hour of a day."""
        stamp = day.strftime("%Y%m%d")
        payload = await self._get_json(
            f"/v2/installer/systems/{int(system_id)}/ess/pv/production/energy",
            {
                "startDate": stamp,
                "endDate": stamp,
                "todayYn": "Y" if is_today else "N",
                "callbackId": "1",
                "type": "15minutes",
            },
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise EnerVuError("PV strings: unexpected answer")
        return parse_strings(data)

    async def async_get_alert_list(self, system_id: int) -> dict[str, list[dict[str, Any]]]:
        """Entries of the dashboard's notice, error and fault lists that belong to a system."""
        payload = await self._get_json("/v2/installer/dashboard/alert-list", body={})
        data = payload.get("data")
        if not isinstance(data, dict):
            raise EnerVuError("alert list: unexpected answer")
        return parse_alert_list(system_id, data)

    async def async_get_events(self, system_id: int, rows: int = EVENT_ROWS) -> list[EnerVuEvent]:
        """The open events of a system and its latest closed ones, newest first.

        The portal sorts open events to the top and by start time below that, so one page
        holds every open event (unless there are more than `rows`) and the newest closed ones.
        """
        payload = await self._get_json(
            f"/v2/installer/systems/{int(system_id)}/event",
            body={
                "systemId": "0",
                "targetRow": "1",
                "orderVal": "",
                "orderType": "",
                "rowSize": str(int(rows)),
                "status": "",
                "alert": "",
                "device": "",
                "description": "",
            },
        )
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("eventList"), list):
            raise EnerVuError("event list: unexpected answer")
        return parse_events(data)
