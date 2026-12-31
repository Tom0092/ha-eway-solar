"""Sensors built from the inverter's MQTT telemetry.

One payload arrives as a JSON list with one object per MPPT channel, tagged
with "sort". Channel entities are created on first sight rather than from
configuration, so the same code handles the 1-, 2- and 4-panel variants of this
inverter family without the user telling it which they own.
"""
from __future__ import annotations

import json
import logging
import re
from collections import deque

from astral import Observer
from astral.sun import elevation
from homeassistant.components import mqtt
from homeassistant.components.sensor import RestoreSensor, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import (
    CHANNEL_SENSORS,
    CONF_MODEL,
    CONF_SERIAL,
    DAYLIGHT_CHECK,
    DAYLIGHT_ELEVATION,
    DEVICE_SENSORS,
    DIAGNOSTIC_FIELDS,
    DOMAIN,
    OFFLINE_AFTER,
    RECENT_MESSAGES,
    SIGNAL_CONNECTION,
    SUMMED_DEVICE_FIELDS,
    data_topic,
    describe_fault,
)
from .telemetry import MAX_CHANNELS, DailyYield, LifetimeYield, parse_message

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    model = entry.data[CONF_MODEL]
    serial = entry.data[CONF_SERIAL]
    topic = data_topic(model, serial)

    device = device_info(model, serial)
    runtime = hass.data[DOMAIN][entry.entry_id]

    entities: dict[str, EwaySensor] = {}
    for key, (field, unit, dcl, scl, icon) in DEVICE_SENSORS.items():
        entities[key] = _sensor(field, serial, device, key, unit, dcl, scl, icon)
    # Total across all channels: the device never reports this itself, and it
    # is the figure most dashboards want.
    entities["power_total"] = EwaySensor(serial, device, "power_total", "W", "power",
                                         "measurement", None)
    # A readable fault line covering every channel, so you do not have to know
    # which panel to look at or what a bare integer means.
    entities["fault"] = EwaySensor(serial, device, "fault", None, None, None,
                                   "mdi:alert-circle-outline")

    def _channel_sensors(ch: int) -> list[EwaySensor]:
        new = {
            f"ch{ch}_{key}": _sensor(field, serial, device, key, unit, dcl, scl, icon,
                                     panel=ch)
            for key, (field, unit, dcl, scl, icon) in CHANNEL_SENSORS.items()
        }
        entities.update(new)
        return list(new.values())

    # Channels seen before a restart come back at once. Waiting for a message
    # would leave them unavailable until sunrise after a restart at night.
    known_channels = _registered_channels(hass, entry, serial)
    for ch in known_channels:
        _channel_sensors(ch)
    async_add_entities(entities.values())

    # For the diagnostics download: the latest messages as they arrived, and
    # what was made of them.
    recent: deque[dict] = deque(maxlen=RECENT_MESSAGES)

    daily: dict[int, DailyYield] = {}
    lifetime: dict[int, LifetimeYield] = {}
    last_faults: list[tuple[int, int | str]] = []
    unreadable = False
    cancel_quiet: CALLBACK_TYPE | None = None
    quiet_in_daylight = False

    @callback
    def _set_connected(connected: bool) -> None:
        if runtime.get("connected") is not connected:
            runtime["connected"] = connected
            async_dispatcher_send(hass, SIGNAL_CONNECTION.format(entry.entry_id))

    @callback
    def _went_quiet(_now) -> None:
        nonlocal cancel_quiet, quiet_in_daylight
        cancel_quiet = None
        _set_connected(False)
        quiet_in_daylight = _is_daylight(hass)
        for ent in entities.values():
            ent.went_quiet(quiet_in_daylight)

    @callback
    def _check_daylight(_now) -> None:
        """Night falls, or the day begins, while the inverter is silent."""
        if runtime.get("connected") is False and _is_daylight(hass) != quiet_in_daylight:
            _went_quiet(_now)

    @callback
    def _on_message(msg: mqtt.ReceiveMessage) -> None:
        nonlocal cancel_quiet, last_faults, unreadable
        try:
            payload = parse_message(msg.payload)
        except ValueError as err:
            # Once, not every minute: whatever sends this will keep doing so.
            if not unreadable:
                _LOGGER.warning("Ignoring unreadable messages on %s: %s", msg.topic, err)
            unreadable = True
            recent.append({"received": dt_util.utcnow().isoformat(),
                           "unreadable": msg.payload[:400]})
            return
        unreadable = False
        # As it was sent, including fields this integration does not know.
        recent.append({"received": dt_util.utcnow().isoformat(),
                       "payload": json.loads(msg.payload)})
        if not payload:
            return

        # Every message puts off the point at which the inverter counts as quiet.
        if cancel_quiet is not None:
            cancel_quiet()
        cancel_quiet = async_call_later(hass, OFFLINE_AFTER, _went_quiet)
        _set_connected(True)

        # Channels appear the first time the inverter reports them, so a panel
        # added later shows up without reconfiguring anything.
        new: list[EwaySensor] = []
        for obj in payload:
            if obj["sort"] not in known_channels:
                known_channels.add(obj["sort"])
                new += _channel_sensors(obj["sort"])
        if new:
            async_add_entities(new)

        # Both energy counters go through a tracker per channel that keeps them
        # from falling: the daily one can drop to zero before the day is over,
        # and "Energy total" is total_increasing, where Home Assistant takes any
        # drop of more than 10% as a meter reset and would count the whole
        # lifetime yield again once the real value returns.
        today = dt_util.now().date()
        for obj in payload:
            ch = obj["sort"]
            if "genPowerToDay" in obj:
                daily.setdefault(ch, DailyYield()).update_on(today, obj["genPowerToDay"])
            if "genPowerTotal" in obj:
                lifetime.setdefault(ch, LifetimeYield()).update(obj["genPowerTotal"])
        counted = {
            "genPowerToDay": {ch: d.value for ch, d in daily.items()
                              if d.day == today and d.value is not None},
            "genPowerTotal": {ch: t.value for ch, t in lifetime.items()
                              if t.value is not None},
        }

        for obj in payload:
            ch = obj["sort"]
            for key, (field, *_rest) in CHANNEL_SENSORS.items():
                value = counted[field].get(ch) if field in counted else obj.get(field)
                if value is not None:
                    entities[f"ch{ch}_{key}"].set_value(value)

        # The energy counters are summed over every channel seen (today, for the
        # daily one), not just this message, so a channel missing from one
        # message dents neither. The rest of DEVICE_SENSORS (grid voltage,
        # frequency, rssi, operating time, errCode) genuinely describes the
        # whole inverter and comes from the first object.
        first = payload[0]
        for key, (field, *_rest) in DEVICE_SENSORS.items():
            if field in SUMMED_DEVICE_FIELDS:
                if counted[field]:
                    entities[key].set_value(round(sum(counted[field].values()), 3))
            elif field in first:
                entities[key].set_value(first[field])

        entities["power_total"].set_value(
            round(sum(o.get("genPower", 0) for o in payload), 2))

        faults = [(o["sort"], o["errCode"]) for o in payload
                  if o.get("errCode") not in (None, 0, "0", "")]
        entities["fault"].set_value(
            "; ".join(f"panel {ch}: {describe_fault(c)}" for ch, c in faults)
            if faults else "OK"
        )
        if faults and faults != last_faults:
            # Logged loudly with the raw payload: matching these numbers against
            # whatever the Easy PV app calls them at the same moment is the only
            # route to a real code table, since the vendor publishes none. Only
            # when the fault changes, as it is repeated with every message.
            _LOGGER.warning(
                "Eway %s reported a fault: %s (raw: %r)", serial,
                ", ".join(f"panel {ch} code {c}" for ch, c in faults),
                msg.payload[:400],
            )
        last_faults = faults

    runtime.update(
        messages=recent, daily=daily, lifetime=lifetime, entities=entities)

    @callback
    def _cancel_quiet() -> None:
        if cancel_quiet is not None:
            cancel_quiet()

    entry.async_on_unload(_cancel_quiet)
    # Counts from here too, in case Home Assistant starts while it is dark.
    cancel_quiet = async_call_later(hass, OFFLINE_AFTER, _went_quiet)
    entry.async_on_unload(
        async_track_time_interval(hass, _check_daylight, DAYLIGHT_CHECK))

    unsub = await mqtt.async_subscribe(hass, topic, _on_message)
    entry.async_on_unload(unsub)

    # At midnight today's counters start again from zero, rather than showing
    # yesterday's yield until the inverter wakes up after sunrise.
    @callback
    def _midnight(_now) -> None:
        for ent in entities.values():
            if isinstance(ent, EnergySensor):
                ent.new_day()

    entry.async_on_unload(
        async_track_time_change(hass, _midnight, hour=0, minute=0, second=0))
    _LOGGER.debug("Subscribed to %s (unsub=%r)", topic, unsub)


def device_info(model: str, serial: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, serial)},
        name=f"Eway {model}",
        manufacturer="EasyCharging",
        model=model,
        serial_number=serial,
    )


def _is_daylight(hass: HomeAssistant) -> bool:
    """Whether the sun is high enough that the inverter should be running."""
    where = Observer(hass.config.latitude, hass.config.longitude, hass.config.elevation)
    return elevation(where, dt_util.utcnow()) > DAYLIGHT_ELEVATION


def _registered_channels(hass: HomeAssistant, entry: ConfigEntry, serial: str) -> set[int]:
    """Channels this inverter already has entities for."""
    pattern = re.compile(rf"eway_{re.escape(serial)}_ch([0-9]+)_power")
    found = (
        pattern.fullmatch(ent.unique_id)
        for ent in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    )
    return {int(m[1]) for m in found if m and int(m[1]) <= MAX_CHANNELS}


def _sensor(field: str, *args, **kwargs) -> EwaySensor:
    """An EnergySensor for the two energy counters, a plain EwaySensor otherwise."""
    if field in SUMMED_DEVICE_FIELDS:
        return EnergySensor(*args, daily=field == "genPowerToDay", **kwargs)
    sensor = EwaySensor(*args, **kwargs)
    if field in DIAGNOSTIC_FIELDS:
        sensor._attr_entity_category = EntityCategory.DIAGNOSTIC
    return sensor


class EwaySensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, serial, device, key, unit, dcl, scl, icon, panel=None):
        if panel is None:
            self._attr_unique_id = f"eway_{serial}_{key}"
            self._attr_translation_key = key
        else:
            self._attr_unique_id = f"eway_{serial}_ch{panel}_{key}"
            self._attr_translation_key = f"panel_{key}"
            self._attr_translation_placeholders = {"panel": str(panel)}
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = dcl
        self._attr_state_class = scl
        self._attr_icon = icon
        self._attr_device_info = device
        self._attr_native_value = None

    @callback
    def went_quiet(self, daylight: bool) -> None:
        """The inverter has stopped publishing, which at dusk is all it does.

        Power is then really zero rather than its last reading. By day it is
        the connection that is lost: the panels may well be delivering, and a
        zero would look like bad weather. The energy counters and the operating
        time keep their value. Everything else is a live reading that nothing
        measures any more, so it becomes unavailable.
        """
        if self.device_class == "power" and not daylight:
            self.set_value(0)
        elif self.state_class != "total_increasing" and self.device_class != "duration":
            self._attr_available = False
            if self.hass is not None:
                self.async_write_ha_state()

    @callback
    def set_value(self, value) -> None:
        self._attr_native_value = value
        self._attr_available = True
        if self.hass is not None:
            self.async_write_ha_state()


class EnergySensor(EwaySensor, RestoreSensor):
    """An energy counter that does not fall within its period, restarts included.

    The per-channel trackers keep the sum from falling while Home Assistant
    runs, but they live in memory and start empty after a restart. The first
    message after one - a dusk zero, or one missing a channel - would then pull
    the value down, and for "Energy total" (total_increasing) a fall is a meter
    reset whose recovery the Energy dashboard counts a second time.

    So the last value is restored and held as a floor: for the rest of its day
    for "Energy today", for good for "Energy total". Should the device's
    lifetime counter ever really start again from zero, the total holds until
    the new count overtakes it. Restoring also means both show their value
    straight after a restart, rather than "unknown" until sunrise.
    """

    def __init__(self, *args, daily: bool, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._daily = daily
        self._day = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._attr_native_value is not None:
            return  # a message got here before the restore
        state = await self.async_get_last_state()
        data = await self.async_get_last_sensor_data()
        if state is None or data is None or data.native_value is None:
            return
        day = dt_util.as_local(state.last_updated).date()
        if self._daily and day != dt_util.now().date():
            return  # yesterday's yield is not today's
        self._attr_native_value = data.native_value
        self._day = day

    @callback
    def new_day(self) -> None:
        """Midnight: "Energy today" starts again from zero."""
        if self._daily:
            self.set_value(0)

    @callback
    def set_value(self, value) -> None:
        if value is None:
            return
        today = dt_util.now().date()
        held = self._attr_native_value
        if (held is not None and float(value) < float(held)
                and (self._day == today or not self._daily)):
            value = held
        self._day = today
        super().set_value(value)
