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
| Last report | time of the latest value in the portal |
| Fault | on while the portal shows an open event |

The daily totals can be used in the Energy dashboard (solar production, battery, return to grid).

Power values turn *unknown* when the portal has had no new record for 75 minutes.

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
