"""What the sensors show once the inverter stops publishing."""
from datetime import timedelta

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .test_sensor import TODAY, TOTAL, channel, send, setup

PREFIX = "sensor.eway_vn2t08eu_016212c_"
POWER, PANEL_POWER = PREFIX + "solar_power", PREFIX + "panel_1_power"
LIVE = [PREFIX + "grid_voltage", PREFIX + "panel_1_voltage",
        PREFIX + "panel_1_temperature", PREFIX + "wifi_signal", PREFIX + "fault"]
OPERATING_TIME = PREFIX + "operating_time"
CONNECTION = "binary_sensor.eway_vn2t08eu_016212c_connection"


async def wait(hass, freezer, minutes):
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def state(hass, entity_id):
    return hass.states.get(entity_id).state


async def test_quiet_inverter_reads_zero_power(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 18:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    await wait(hass, freezer, 11)

    assert state(hass, POWER) == "0"
    assert state(hass, PANEL_POWER) == "0"
    assert all(state(hass, e) == STATE_UNAVAILABLE for e in LIVE)
    # Counters keep their value through the night.
    assert float(state(hass, TODAY)) == 3284
    assert float(state(hass, TOTAL)) == 364.257
    assert float(state(hass, OPERATING_TIME)) == 10369356


async def test_each_message_puts_it_off(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 12:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    await wait(hass, freezer, 8)
    await send(hass, channel(1, 1860, 199.807), channel(2, 1435, 164.461))
    await wait(hass, freezer, 4)

    assert float(state(hass, POWER)) == 200
    assert all(state(hass, e) != STATE_UNAVAILABLE for e in LIVE)

    await wait(hass, freezer, 7)
    assert state(hass, POWER) == STATE_UNAVAILABLE


async def test_readings_return_with_the_next_message(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 18:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    await wait(hass, freezer, 11)
    freezer.move_to("2026-10-21 08:00:00+02:00")
    await send(hass, channel(1, 5, 199.805), channel(2, 3, 164.46))

    assert float(state(hass, POWER)) == 200
    assert float(state(hass, PREFIX + "grid_voltage")) == 239.6
    assert all(state(hass, e) != STATE_UNAVAILABLE for e in LIVE)


async def test_silence_by_day_is_not_zero_power(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 12:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    await wait(hass, freezer, 11)

    assert state(hass, POWER) == state(hass, PANEL_POWER) == STATE_UNAVAILABLE
    assert all(state(hass, e) == STATE_UNAVAILABLE for e in LIVE)
    assert float(state(hass, TODAY)) == 3284
    assert float(state(hass, TOTAL)) == 364.257

    await send(hass, channel(1, 1900, 199.85), channel(2, 1470, 164.5))
    assert float(state(hass, POWER)) == 200


async def move(hass, freezer, when):
    """Through time in steps of five minutes, like the clock would."""
    end = dt_util.parse_datetime(when)
    while dt_util.utcnow() < end:
        await wait(hass, freezer, 5)


async def test_night_falls_and_day_breaks_during_an_outage(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 15:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8), channel(2, 1431, 164.457))
    await move(hass, freezer, "2026-10-20 15:15:00+02:00")
    assert state(hass, POWER) == STATE_UNAVAILABLE
    # Sunset in Berlin is at 17:59 on that day, sunrise at 07:40 on the next.
    await move(hass, freezer, "2026-10-20 18:00:00+02:00")
    assert state(hass, POWER) == state(hass, PANEL_POWER) == "0"
    assert state(hass, PREFIX + "grid_voltage") == STATE_UNAVAILABLE
    await move(hass, freezer, "2026-10-21 07:45:00+02:00")
    assert state(hass, POWER) == "0"
    await move(hass, freezer, "2026-10-21 09:00:00+02:00")
    assert state(hass, POWER) == state(hass, PANEL_POWER) == STATE_UNAVAILABLE
    assert state(hass, CONNECTION) == STATE_OFF
    # Midnight has passed without a message, the counters followed all the same.
    assert float(state(hass, TODAY)) == 0
    assert float(state(hass, TOTAL)) == 364.257


async def test_start_without_an_inverter_by_day(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 12:00:00+02:00")
    await setup(hass)
    assert state(hass, POWER) == state(hass, CONNECTION) == STATE_UNKNOWN
    await wait(hass, freezer, 11)
    assert state(hass, POWER) == STATE_UNAVAILABLE
    assert state(hass, CONNECTION) == STATE_OFF


async def test_connection_follows_the_messages(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 12:00:00+02:00")
    await setup(hass)
    assert state(hass, CONNECTION) == STATE_UNKNOWN
    await send(hass, channel(1, 1853, 199.8))
    assert state(hass, CONNECTION) == STATE_ON
    await wait(hass, freezer, 9)
    assert state(hass, CONNECTION) == STATE_ON
    await wait(hass, freezer, 2)
    assert state(hass, CONNECTION) == STATE_OFF
    await send(hass, channel(1, 1860, 199.81))
    assert state(hass, CONNECTION) == STATE_ON


async def test_connection_starts_over_with_a_reload(hass, mqtt_mock, freezer):
    freezer.move_to("2026-10-20 12:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8))
    entry = hass.config_entries.async_entries("eway_solar")[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, CONNECTION) == STATE_UNAVAILABLE
    # Nothing left running that would touch the removed entities.
    await wait(hass, freezer, 11)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, CONNECTION) == STATE_UNKNOWN
    await send(hass, channel(1, 1860, 199.81))
    assert state(hass, CONNECTION) == STATE_ON


async def test_nothing_runs_on_after_unloading(hass, mqtt_mock, freezer, caplog):
    freezer.move_to("2026-10-20 15:00:00+02:00")
    await setup(hass)
    await send(hass, channel(1, 1853, 199.8))
    await move(hass, freezer, "2026-10-20 15:15:00+02:00")
    entry = hass.config_entries.async_entries("eway_solar")[0]
    entities = hass.data["eway_solar"][entry.entry_id]["entities"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    # Nightfall sets the power to zero, but not that of an unloaded inverter.
    await move(hass, freezer, "2026-10-20 18:00:00+02:00")
    assert entities["power_total"].native_value == 100
    assert "Traceback" not in caplog.text
