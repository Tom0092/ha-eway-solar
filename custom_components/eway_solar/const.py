"""Constants for the Eway solar micro-inverter integration."""
from datetime import timedelta

DOMAIN = "eway_solar"

CONF_MODEL = "model"
CONF_SERIAL = "serial"

# The inverter publishes to /<model>/<serial>/data/post. Both parts are visible
# in the Easy PV app under Equipment Details, but the config flow discovers them
# from the wildcard below so nobody has to type them.
# NB the LEADING SLASH is significant. The device publishes to
# "/<model>/<serial>/data/post", which MQTT treats as five levels with an empty
# first one, so "+/+/data/post" (four levels) never matches. Caught only by
# testing against a real inverter.
# manifest.json subscribes to the same topic for MQTT discovery.
DISCOVERY_TOPIC = "/+/+/data/post"


def data_topic(model: str, serial: str) -> str:
    return f"/{model}/{serial}/data/post"


# The inverter publishes about once a minute while the panels deliver, and at
# dusk it simply stops, with no last message to say so. After this long
# without one it is taken to have gone quiet.
OFFLINE_AFTER = timedelta(minutes=10)

# Silence means something else at night than by day. Above this solar elevation
# in degrees the inverter should be running, so it is a lost connection and the
# power is unknown; below it the power really is zero. Measured on a VN2T08EU
# over the eleven darkest days of the year: it was on the air from 1.3 degrees
# in the morning and until 1.9 degrees in the evening at the latest.
DAYLIGHT_ELEVATION = 5
# How often a silent inverter is looked at again, as day turns into night.
DAYLIGHT_CHECK = timedelta(minutes=5)

# Dispatcher signal, sent when the inverter connects or goes quiet.
SIGNAL_CONNECTION = "eway_solar_connection_{}"


# Per-MPPT-channel measurements. The device reports one JSON object per channel
# in a list, tagged with "sort".
#   key: (json field, unit, device_class, state_class, icon)
# The names are in strings.json, under "panel_" and the key.
CHANNEL_SENSORS = {
    "power": ("genPower", "W", "power", "measurement", None),
    "voltage": ("inputVoltage", "V", "voltage", "measurement", None),
    # NB the firmware capitalises this one differently to every other field.
    "current": ("InputCurrent", "A", "current", "measurement", None),
    "temperature": ("temperature", "°C", "temperature", "measurement", None),
    # errCode is reported per channel, not once for the inverter, so a fault on
    # one panel alone is invisible if you only read the first object.
    "error_code": ("errCode", None, None, None, "mdi:alert-circle-outline"),
    # The energy counters are per channel too; the device-wide figures are
    # their sum. Per panel they show how differently oriented panels compare.
    "energy_today": ("genPowerToDay", "Wh", "energy", "total_increasing", None),
    "energy_total": ("genPowerTotal", "kWh", "energy", "total_increasing", None),
}


def describe_fault(code) -> str:
    """Render errCode readably WITHOUT inventing meanings for the numbers.

    EasyCharging publish no code table. The VN2T08EU/VN2T10EU/VN2T06EU manual
    documents only LED flash patterns (green = exporting normally; red
    short-short-long = recoverable warning; red long-short-short = probable
    hardware fault), and the Easy PV app fetches its alarm text from the vendor
    cloud rather than holding it locally.

    So 0 is the only value whose meaning is certain - the inverter reports it
    continuously while exporting normally. Everything else is shown verbatim and
    labelled as unmapped, because a plausible-looking wrong translation of a
    fault code is worse than no translation at all.
    """
    try:
        code = int(code)
    except (TypeError, ValueError):
        return f"Unknown ({code!r})"
    if code == 0:
        return "OK"
    return f"Fault code {code} (meaning not published by the vendor)"

# Whole-inverter measurements, taken from the first channel object since they
# describe the AC side or the device as a whole. The names are in strings.json.
DEVICE_SENSORS = {
    "grid_voltage": ("gridVoltage", "V", "voltage", "measurement", None),
    "grid_frequency": ("gridFreq", "Hz", "frequency", "measurement", None),
    "energy_today": ("genPowerToDay", "Wh", "energy", "total_increasing", None),
    "energy_total": ("genPowerTotal", "kWh", "energy", "total_increasing", None),
    "wifi_signal": ("rssi", "dBm", "signal_strength", "measurement", None),
    # "duration" is the inverter's lifetime operating time, not the time since
    # it last started: it picks up in the morning where it stopped the evening
    # before. The key stays "uptime" so existing entities keep their IDs.
    "uptime": ("duration", "s", "duration", "measurement", None),
    "error_code": ("errCode", None, None, None, "mdi:alert-circle-outline"),
}

# These two look device-wide but are reported PER MPPT CHANNEL, so they have to be
# added up. Measured on a 2-panel VN2T08EU-016212C: channel 1 reported 1853 Wh /
# 199.8 kWh while channel 2 simultaneously reported 1431 Wh / 164.457 kWh, and the
# gap widens over time as the panels are not identically oriented. Reading either
# channel alone silently loses most of the other one - the figures stay plausible,
# they are just too low, which is the worst way for it to be wrong.
# Everything else in DEVICE_SENSORS really is identical across channels.
SUMMED_DEVICE_FIELDS = {"genPowerToDay", "genPowerTotal"}

# Listed under Diagnostic on the device page. "Fault" is not among them: it says
# the same as the error codes in words, and is the one to look at.
DIAGNOSTIC_FIELDS = {"rssi", "duration", "errCode"}

# How many of the latest messages the diagnostics download includes. About
# ten minutes' worth, enough to see the counters fall to zero at dusk.
RECENT_MESSAGES = 10
