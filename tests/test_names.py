"""Names, entity IDs and where the entities are listed."""
import json

import pytest
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er

from .test_sensor import DOMAIN, SERIAL, channel, send, setup
from .test_translations import COMPONENT

NOON = "2026-10-20 12:00:00+02:00"
PREFIX = "eway_vn2t08eu_016212c_"

# Unique ID and object ID as version 0.3.1 created them. Changing one of them
# would cost existing installations their history.
SENSORS = {
    "grid_voltage": "grid_voltage", "grid_frequency": "grid_frequency",
    "energy_today": "energy_today", "energy_total": "energy_total",
    "wifi_signal": "wifi_signal", "uptime": "operating_time",
    "error_code": "error_code", "power_total": "solar_power", "fault": "fault",
} | {
    f"ch{ch}_{key}": f"panel_{ch}_{key}" for ch in (1, 2) for key in (
        "power", "voltage", "current", "temperature", "error_code",
        "energy_today", "energy_total")
}


def registered(hass):
    return {e.unique_id.removeprefix(f"eway_{SERIAL}_"): e
            for e in er.async_get(hass).entities.values() if e.platform == DOMAIN}


async def test_ids_are_those_of_earlier_versions(hass, mqtt_mock, freezer):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    assert {key: e.entity_id for key, e in registered(hass).items()} == {
        "connection": f"binary_sensor.{PREFIX}connection",
        **{key: f"sensor.{PREFIX}{name}" for key, name in SENSORS.items()}}


async def test_diagnostic_entities(hass, mqtt_mock, freezer):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8))
    assert {key for key, e in registered(hass).items()
            if e.entity_category is EntityCategory.DIAGNOSTIC} == {
        "connection", "wifi_signal", "uptime", "error_code", "ch1_error_code"}


@pytest.mark.parametrize(("language", "energy", "panel", "connection"), [
    ("en", "Energy total", "Panel 2 power", "Connection"),
    ("de", "Gesamtertrag", "Panel 2 Leistung", "Verbindung"),
    # Not translated: falls back to English rather than showing nothing.
    ("fr", "Energy total", "Panel 2 power", "Connection"),
])
async def test_names_follow_the_language(
    hass, mqtt_mock, freezer, language, energy, panel, connection
):
    """And entities that exist keep the ID they have, whatever the language."""
    freezer.move_to(NOON)
    hass.config.language = language
    registry = er.async_get(hass)
    for key, name in SENSORS.items():
        registry.async_get_or_create("sensor", DOMAIN, f"eway_{SERIAL}_{key}",
                                     suggested_object_id=PREFIX + name)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))

    entities = registered(hass)
    assert {k: e.entity_id for k, e in entities.items() if k != "connection"} == {
        key: f"sensor.{PREFIX}{name}" for key, name in SENSORS.items()}
    for key, name in (("energy_total", energy), ("ch2_power", panel),
                      ("connection", connection)):
        state = hass.states.get(entities[key].entity_id)
        assert state.name == f"Eway VN2T08EU-016212C {name}"


async def test_every_entity_has_a_name_in_the_translations(hass, mqtt_mock, freezer):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8))
    strings = json.loads((COMPONENT / "strings.json").read_text())["entity"]
    used = {(e.domain, e.translation_key) for e in registered(hass).values()}
    assert used == {(domain, key) for domain, keys in strings.items() for key in keys}
