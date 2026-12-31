"""Messages that are broken, wrong or not from an inverter at all."""
import json

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from .test_offline import POWER, PREFIX, state, wait
from .test_sensor import DOMAIN, SERIAL, TODAY, TOPIC, TOTAL, channel, send, setup, value

NOON = "2026-10-20 12:00:00+02:00"


async def send_raw(hass, text):
    async_fire_mqtt_message(hass, TOPIC, text)
    await hass.async_block_till_done()


@pytest.mark.parametrize("text", [
    "", "x", "5", '"x"', "null", "[1, 2]", "[null]", "[" * 100_000, "9" * 5000,
    '[{"sort": "abc"}]', '[{"sort": null}]', '[{"sort": -1}]', '[{"sort": 1e400}]',
    json.dumps([{"sort": 1, "genPower": 1, "x": "y" * 20_000}]),
])
async def test_unreadable_message_changes_nothing(hass, mqtt_mock, freezer, caplog, text):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8))
    before = {s.entity_id: s.state for s in hass.states.async_all()}
    await send_raw(hass, text)
    await send_raw(hass, text)
    assert {s.entity_id: s.state for s in hass.states.async_all()} == before
    assert "Traceback" not in caplog.text
    assert caplog.text.count("Ignoring unreadable messages") == 1


@pytest.mark.parametrize("bad", ['"x"', "null", "true", "NaN", "-Infinity", "[]", "1" + "0" * 400])
async def test_unusable_field_leaves_the_others_alone(hass, mqtt_mock, freezer, caplog, bad):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8))
    fields = ", ".join(f'"{f}": {bad}' for f in ("genPower", "genPowerToDay", "genPowerTotal",
                                                 "gridVoltage", "InputCurrent"))
    await send_raw(hass, f'[{{"sort": 1, "inputVoltage": 31.5, {fields}}}]')
    assert float(state(hass, PREFIX + "panel_1_voltage")) == 31.5
    assert float(state(hass, PREFIX + "grid_voltage")) == 239.6
    assert value(hass, TODAY) == 1853
    assert value(hass, TOTAL) == 199.8
    assert "Traceback" not in caplog.text


async def test_channels_are_limited(hass, mqtt_mock, freezer):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, *({"sort": n, "genPower": 1} for n in range(200)))
    panels = {e.unique_id.split("_")[2] for e in er.async_get(hass).entities.values()
              if "_ch" in e.unique_id}
    assert len(panels) == 9


@pytest.mark.parametrize("wrong", [1e9, 5000.0])
async def test_one_wrong_high_reading_does_not_stick(hass, mqtt_mock, freezer, wrong):
    freezer.move_to(NOON)
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    await send(hass, channel(1, wrong, wrong), channel(2, 1432, 164.458))
    assert value(hass, TODAY) == 1853 + 1432
    assert value(hass, PREFIX + "panel_1_energy_total") == 199.8
    await send(hass, channel(1, 1860, 199.807), channel(2, 1435, 164.461))
    assert value(hass, TODAY) == 3295
    assert value(hass, TOTAL) == 364.268


async def test_impossible_reading_is_never_taken(hass, mqtt_mock, freezer):
    freezer.move_to(NOON)
    await setup(hass)
    for _ in range(5):
        await send(hass, channel(1, 1e9, 1e9))
    assert state(hass, TODAY) == state(hass, TOTAL) == "unknown"
    await send(hass, channel(1, 1853, 199.8))
    assert value(hass, TOTAL) == 199.8


async def test_real_jump_after_a_gap_is_caught_up(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 08:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 5, 199.8))
    freezer.move_to("2026-10-20 15:00:00+02:00")
    await send(hass, channel(1, 1800, 201.6))
    await send(hass, channel(1, 1806, 201.606))
    assert value(hass, TODAY) == 5
    await send(hass, channel(1, 1812, 201.612))
    assert value(hass, TODAY) == 1812
    assert value(hass, TOTAL) == 201.612


async def test_lasting_fault_is_logged_once(hass, mqtt_mock, freezer, caplog):
    freezer.move_to(NOON)
    await setup(hass)
    for _ in range(5):
        await send(hass, {**channel(1, 1853, 199.8), "errCode": 7})
    assert caplog.text.count("reported a fault") == 1
    assert state(hass, PREFIX + "fault").startswith("panel 1: Fault code 7")
    await send(hass, channel(1, 1853, 199.8))
    assert state(hass, PREFIX + "fault") == "OK"
    await send(hass, {**channel(1, 1853, 199.8), "errCode": "E5"})
    assert caplog.text.count("reported a fault") == 2


async def test_restart_at_night_reads_zero_power_not_unavailable(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 21:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    # Home Assistant comes back up and no message arrives before sunrise.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await wait(hass, freezer, 11)
    assert state(hass, POWER) == "0"
    assert state(hass, PREFIX + "panel_2_power") == "0"
    assert state(hass, PREFIX + "panel_2_voltage") == "unavailable"
    assert er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"eway_{SERIAL}_ch2_power") == PREFIX + "panel_2_power"
