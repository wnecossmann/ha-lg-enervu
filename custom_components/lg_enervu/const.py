"""Constants of the LG EnerVu integration."""
from datetime import timedelta

DOMAIN = "lg_enervu"

CONF_SYSTEM_ID = "system_id"

# The portal publishes one record per quarter hour, a few minutes after the interval.
UPDATE_INTERVAL = timedelta(minutes=5)

# The last quarter hours of a day arrive after midnight. Keep reading the old day this long,
# so its final totals are recorded before the daily counters start again.
DAY_SWITCH_DELAY = timedelta(minutes=25)

# Power values older than this are reported as unknown instead of frozen.
STALE_AFTER = timedelta(minutes=75)
