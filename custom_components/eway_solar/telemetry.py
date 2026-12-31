"""Reading the inverter's messages without trusting them.

Whoever can publish to the broker can publish on the inverter's topic, and
other devices may use topics of the same shape. So everything that arrives is
checked here first; the sensors only ever see known fields with sane values.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any

# A message with two channels is about 500 bytes. Anything far beyond that did
# not come from an inverter.
MAX_MESSAGE_SIZE = 16 * 1024

# The family has 1-, 2- and 4-panel models. Each channel becomes a set of
# entities, so a bogus message must not be able to create them without end.
MAX_CHANNELS = 8

NUMERIC_FIELDS = (
    "rssi", "inputVoltage", "InputCurrent", "gridVoltage", "gridFreq",
    "genPower", "genPowerToDay", "genPowerTotal", "temperature", "duration",
)

# Ceilings per channel: 1 kW around the clock, for a day and for 22 years.
MAX_TODAY_WH = 24_000
MAX_TOTAL_KWH = 200_000

# A minute at 1 kW adds 17 Wh. A counter that rises by more than this at once
# is either back after a longer gap or wrong, and only repeating it tells.
JUMP_WH = 500
JUMP_KWH = 0.5
CONFIRM_AFTER = 3

_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def valid_name(text: str) -> bool:
    """Whether this can be a model or serial, i.e. one plain topic level."""
    return _NAME.fullmatch(text) is not None


def parse_topic(topic: str) -> tuple[str, str] | None:
    """Model and serial from /<model>/<serial>/data/post, or None."""
    parts = topic.split("/")
    if len(parts) != 5 or parts[0] or parts[3:] != ["data", "post"]:
        return None
    model, serial = parts[1:3]
    return (model, serial) if valid_name(model) and valid_name(serial) else None


def parse_message(raw: str | bytes) -> list[dict[str, Any]]:
    """The channels in a message, reduced to known fields with usable values.

    Raises ValueError if the message is not a list of channels at all. A single
    unusable field or channel is left out and the rest still counts.
    """
    if len(raw) > MAX_MESSAGE_SIZE:
        raise ValueError("message too large")
    try:
        data = json.loads(raw)
    except RecursionError as err:
        raise ValueError("nested too deeply") from err
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError("not a list of channels")
    channels = [ch for obj in data if (ch := _channel(obj)) is not None]
    if data and not channels:
        raise ValueError("no usable channel")
    return channels


def is_telemetry(raw: str | bytes) -> bool:
    """Whether a message looks like it came from one of these inverters."""
    try:
        return any("genPower" in channel for channel in parse_message(raw))
    except ValueError:
        return False


def _channel(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    sort = _number(obj.get("sort", 1))
    if sort is None or sort != int(sort) or not 0 <= sort <= MAX_CHANNELS:
        return None
    channel: dict[str, Any] = {"sort": int(sort)}
    for field in NUMERIC_FIELDS:
        if (value := _number(obj.get(field))) is not None:
            channel[field] = value
    # Nobody has seen what a fault code looks like, so text is let through too.
    code = obj.get("errCode")
    if isinstance(code, (int, str)) and len(str(code)[:33]) <= 32:
        channel["errCode"] = code
    return channel


def _number(value: Any) -> float | int | None:
    """A finite number, or None. JSON as Python reads it allows NaN and Infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value) if isinstance(value, str) else value
        return number if math.isfinite(number) else None
    except (ValueError, OverflowError):
        return None


class Counter:
    """One channel's energy counter: never falls, and does not jump unasked.

    Falling: a zeroed message at dusk must not pull the value down.

    Jumping: because the value never falls, a single wrong high reading would
    stay for good. So a jump only counts once the inverter has repeated it in
    CONFIRM_AFTER messages, which after a real gap takes about two minutes.
    """

    def __init__(self, jump: float, ceiling: float) -> None:
        self.value: float | None = None
        self._jump = jump
        self._ceiling = ceiling
        self._pending = 0.0
        self._repeats = 0

    def update(self, raw: float) -> None:
        if not 0 <= raw <= self._ceiling:
            return
        if self.value is not None and raw - self.value > self._jump:
            repeated = self._repeats and 0 <= raw - self._pending <= self._jump
            self._repeats = self._repeats + 1 if repeated else 1
            self._pending = raw
            if self._repeats < CONFIRM_AFTER:
                return
        self._repeats = 0
        self.value = raw if self.value is None else max(self.value, raw)


class LifetimeYield(Counter):
    """One channel's genPowerTotal."""

    def __init__(self) -> None:
        super().__init__(JUMP_KWH, MAX_TOTAL_KWH)


class DailyYield(Counter):
    """One channel's genPowerToDay, which starts afresh every local day.

    The inverter starts this counter from zero when it powers up at sunrise.
    Some units also send a last message or two with the counter at zero as
    the panel voltage fades at dusk, so "Energy today" read 0 all evening, on
    some inverters of an installation and not on others.

    So within one local calendar day the value only ever rises. A real mid-day
    reset of the device counter cannot be told apart from such a glitch (the
    payload carries no boot counter: "duration" is lifetime operating time, not
    uptime), so the value then holds until the new count overtakes it. That
    under-reports, but never shows a value the day did not reach.
    """

    def __init__(self) -> None:
        super().__init__(JUMP_WH, MAX_TODAY_WH)
        self.day: date | None = None

    def update_on(self, today: date, raw: float) -> None:
        if today != self.day:
            # The very first reading is taken as it is; after that a new day
            # is known to start from zero.
            self.value = None if self.day is None else 0.0
            self.day = today
            self._repeats = 0
        self.update(raw)
