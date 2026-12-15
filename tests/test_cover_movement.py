"""Tests for following a cover after a command."""

from __future__ import annotations

import asyncio

import requests

from tests import test_cover  # noqa: F401  (installs the Home Assistant stubs)
from custom_components.becker_centralcontrol_has import cover as cover_module


class FakeCentralControl:
    prefix = ""
    invert_position = False

    def __init__(self, values=(), error=None):
        self.values = list(values)
        self.error = error
        self.commands = []

    async def group_send_command(self, group_id, command, value):
        self.commands.append((command, value))

    async def get_state(self, item_id):
        if self.error:
            raise self.error
        value = self.values.pop(0) if len(self.values) > 1 else self.values[0]
        return {"value": value}


def make_cover(central, feedback=True):
    entity = cover_module.BeckerCover(
        central, {"id": 1, "device_type": "shutter", "feedback": feedback}
    )
    entity.states = []
    entity.async_write_ha_state = lambda: entity.states.append(
        (entity._moving, entity._attr_current_cover_position)
    )
    entity._attr_current_cover_position = 100
    return entity


def test_follows_movement_until_target_is_reached(monkeypatch):
    monkeypatch.setattr(cover_module, "MOVE_POLL_INTERVAL", 0)
    entity = make_cover(FakeCentralControl(values=[50, 50, 50, 100]))

    entity._moving = "closing"
    asyncio.run(entity._follow_movement(0))

    # unchanged requests in between don't end the movement
    assert entity.states[:3] == [("closing", 50)] * 3
    assert entity.states[-1] == (None, 0)


def test_position_changes_after_stop_are_not_reported_as_moving(monkeypatch):
    monkeypatch.setattr(cover_module, "MOVE_POLL_INTERVAL", 0)
    monkeypatch.setattr(cover_module, "MOVE_STABLE_TIME", 0.05)
    entity = make_cover(FakeCentralControl(values=[60, 70]))

    asyncio.run(entity._follow_movement(None))

    assert {moving for moving, _ in entity.states} == {None}
    assert entity.states[-1] == (None, 30)


def test_unreachable_central_control_marks_entity_unavailable():
    central = FakeCentralControl(error=requests.ConnectionError("unreachable"))
    entity = make_cover(central)

    asyncio.run(entity.async_update())

    assert entity._attr_available is False


def test_cover_without_feedback_is_not_followed():
    central = FakeCentralControl()
    entity = make_cover(central, feedback=False)

    asyncio.run(entity.async_close_cover())

    assert central.commands == [("move", 1)]
    assert entity.states == []
    assert entity._move_task is None
