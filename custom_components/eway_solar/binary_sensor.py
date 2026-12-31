"""Whether the inverter is on the air.

At night it is off, so "disconnected" is normal then. By day it means that the
inverter lost its WiFi, the broker or its power.
"""
from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_MODEL, CONF_SERIAL, DOMAIN, SIGNAL_CONNECTION
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([ConnectionSensor(hass, entry)])


class ConnectionSensor(BinarySensorEntity):
    """On while messages arrive, off once there was none for ten minutes.

    sensor.py listens to the inverter and keeps the time; this only shows it.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        serial = entry.data[CONF_SERIAL]
        self._attr_unique_id = f"eway_{serial}_connection"
        self._attr_device_info = device_info(entry.data[CONF_MODEL], serial)
        self._runtime = hass.data[DOMAIN][entry.entry_id]
        self._signal = SIGNAL_CONNECTION.format(entry.entry_id)

    @property
    def is_on(self) -> bool | None:
        # Unknown after a start, until a message or ten minutes without one.
        return self._runtime.get("connected")

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._signal, self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()
