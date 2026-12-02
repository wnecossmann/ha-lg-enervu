# LG EnerVu for Home Assistant

Reads an LG ESS storage inverter from the LG EnerVu web portal (`enervu.lg-ess.com`).

It is meant for the older LG ESS units that only report to the portal and have no local
interface. If your unit works with the *LG EnerVu Plus* app, a local integration is the
better choice.

## What you get

Updated every five minutes; the portal itself publishes one value per quarter hour, a few
minutes late.

| Sensor | Unit |
| --- | --- |
| PV power, house load, grid import, grid export, battery charge power, battery discharge power | W (mean of the latest quarter hour) |
| Battery state of charge | % |
| PV production, house consumption, direct consumption, grid import, grid export, battery charged, battery discharged — each "today" | kWh, running total of the day |
| PV string 1, 2, … power — one sensor per string the unit has | W (mean of the latest quarter hour) |
| Last report | time of the latest value in the portal |
| Fault | on while the portal shows an open event |
| Open notices, open errors, open faults | number of open messages of that level |
| Last event | name of the event that started last, as the portal words it |

The daily totals can be used in the Energy dashboard (solar production, battery, return to grid).

Power values turn *unknown* when the portal has had no new record for 75 minutes.

### Messages

The portal sorts its messages into notices, errors and faults. For each level there is a
sensor with the number of open messages. It reads two places and shows the larger figure:
the notice, error and fault lists of the portal's dashboard (only entries of your system
count) and the event list of the system. The attributes carry the details:

- `open_events` — the open events of that level with start time, device, code, text and description
- `dashboard_entries` — what the dashboard list says about your system

*Last event* shows the event that started last, open or closed. Its attributes carry start
and end time, status, level, device, code, description and the portal's advice, and under
`recent_events` the ten latest events. Home Assistant keeps the history of this sensor, so
shutdowns can be traced back even after the portal has closed the event. Texts longer than
200 characters are cut.

The string values and the messages come from other pages of the portal than the main values.
If one of them cannot be read, a warning is written to the log, that sensor keeps its last
value and the other sensors carry on.

## Set-up

1. Add this repository to the Home Assistant Marketplace (or HACS) by its GitHub link and install it.
2. Settings → Devices & services → Add integration → **LG EnerVu**.
3. Enter the e-mail address and password of your EnerVu account and the system number.
   The system number is the number the portal uses for your system in its requests (as in systems/123 – the figure is the system number).

The integration signs in as an installer account (`/v2/installer/...`).

## Limits

- The portal has no documented API. The integration signs in like the web page and reads
  the data the portal's charts use. A change of the portal can break it.
- Values are quarter-hour means, not live readings.
- Not affiliated with LG.
