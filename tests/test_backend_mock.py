"""Backend-integration tests against a local CC51 RPC mock.

Unlike the unit tests, these tests let the real ``CentralControl`` client
talk over real HTTP to a local mock of ``/cgi-bin/cc51rpc.cgi``
(:mod:`mock_cc51rpc`). The mock speaks the device protocol (NUL-terminated
JSON-RPC, single and batch requests) and records every incoming request, so
the tests assert on the actual wire traffic instead of patching
``requests.post``.
"""

from __future__ import annotations

import asyncio
import sys
from enum import IntFlag
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from mock_cc51rpc import CC51RpcMock  # noqa: E402


def _install_homeassistant_stubs() -> None:
    """Install minimal Home Assistant stubs (union of cover/scene/init)."""

    homeassistant = ModuleType("homeassistant")
    components = ModuleType("homeassistant.components")
    cover = ModuleType("homeassistant.components.cover")
    scene = ModuleType("homeassistant.components.scene")
    config_entries = ModuleType("homeassistant.config_entries")
    const = ModuleType("homeassistant.const")
    core = ModuleType("homeassistant.core")
    helpers = ModuleType("homeassistant.helpers")
    device_registry = ModuleType("homeassistant.helpers.device_registry")
    entity_platform = ModuleType("homeassistant.helpers.entity_platform")

    class CoverEntity:
        pass

    class Scene:
        pass

    class CoverEntityFeature(IntFlag):
        OPEN = 1
        CLOSE = 2
        STOP = 4
        SET_POSITION = 8

    class CoverDeviceClass:
        AWNING = "awning"
        DOOR = "door"
        WINDOW = "window"
        SHUTTER = "shutter"
        BLIND = "blind"
        SHADE = "shade"

    class ConfigEntry:
        def __class_getitem__(cls, item):
            return cls

    class DeviceInfo(dict):
        pass

    class Platform:
        CLIMATE = "climate"
        COVER = "cover"
        LIGHT = "light"
        SCENE = "scene"
        SENSOR = "sensor"

    cover.ATTR_POSITION = "position"
    cover.CoverDeviceClass = CoverDeviceClass
    cover.CoverEntity = CoverEntity
    cover.CoverEntityFeature = CoverEntityFeature
    scene.Scene = Scene
    config_entries.ConfigEntry = ConfigEntry
    const.Platform = Platform
    core.HomeAssistant = object
    device_registry.DeviceInfo = DeviceInfo
    entity_platform.AddEntitiesCallback = object

    sys.modules.update(
        {
            "homeassistant": homeassistant,
            "homeassistant.components": components,
            "homeassistant.components.cover": cover,
            "homeassistant.components.scene": scene,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.entity_platform": entity_platform,
        }
    )


_install_homeassistant_stubs()

from custom_components.becker_centralcontrol_has import (  # noqa: E402
    async_setup_entry,
)
from custom_components.becker_centralcontrol_has.central_control import (  # noqa: E402
    CentralControl,
)
from custom_components.becker_centralcontrol_has.const import PLATFORMS  # noqa: E402
from custom_components.becker_centralcontrol_has.cover import (  # noqa: E402
    BeckerCover,
)
from custom_components.becker_centralcontrol_has.scene import (  # noqa: E402
    BeckerScene,
)


@pytest.fixture()
def mock_cc():
    """Yield a running CC51 RPC mock, stopped after the test."""
    mock = CC51RpcMock().start()
    yield mock
    mock.stop()


def _methods(recorded: dict) -> list[str]:
    """Return method names of every JSON-RPC request in one HTTP request."""
    parsed = recorded["parsed"]
    items = parsed if isinstance(parsed, list) else [parsed]
    return [req["method"] for req in items]


async def test_get_item_list_returns_groups_and_records_request(mock_cc) -> None:
    """get_item_list('group') reaches the mock and is parsed from the wire."""
    cc = CentralControl(mock_cc.address)

    result = await cc.get_item_list(item_type="group")

    items = result["result"]["item_list"]
    assert [item["name"] for item in items] == [
        "Rollladen Küche",
        "Jalousie Schlafzimmer",
        "Markise Terrasse",
    ]
    assert len(mock_cc.requests) == 1
    recorded = mock_cc.requests[0]
    assert recorded["raw"].endswith("\0"), "request must be NUL-terminated"
    assert recorded["parsed"]["method"] == "deviced.deviced_get_item_list"
    assert recorded["parsed"]["params"] == {"item_type": "group"}


async def test_get_state_sends_batch_and_merges_responses(mock_cc) -> None:
    """get_state sends one batch request and merges group + item state."""
    mock_cc.set_state(group={"error_flags": ["wind"]}, item={"value": 40})
    cc = CentralControl(mock_cc.address)

    state = await cc.get_state(item_id=1)

    assert state == {"error_flags": ["wind"], "value": 40}
    assert len(mock_cc.requests) == 1, "must be a single batch HTTP request"
    recorded = mock_cc.requests[0]
    assert isinstance(recorded["parsed"], list), "request must be a JSON-RPC batch"
    assert _methods(recorded) == [
        "deviced.group_get_state",
        "deviced.item_get_state",
    ]
    assert [req["id"] for req in recorded["parsed"]] == [0, 1]


async def test_group_send_command_is_recorded_on_the_wire(mock_cc) -> None:
    """group_send_command sends exactly the expected JSON-RPC params."""
    cc = CentralControl(mock_cc.address)

    result = await cc.group_send_command(group_id=1, command="move", value=1)

    assert result["result"] == {}
    assert len(mock_cc.requests) == 1
    parsed = mock_cc.requests[0]["parsed"]
    assert parsed["method"] == "deviced.group_send_command"
    assert parsed["params"] == {"group_id": 1, "command": "move", "value": 1}


async def test_scene_invoke_and_activate_reach_the_mock(mock_cc) -> None:
    """scene_invoke (directly and via a HA scene entity) hits the mock."""
    cc = CentralControl(mock_cc.address)

    await cc.scene_invoke(scene_id=109)

    scene = BeckerScene(central_control=cc, item={"id": 109, "name": "Abend"})
    await scene.async_activate()

    assert len(mock_cc.requests) == 2
    for recorded in mock_cc.requests:
        assert recorded["parsed"]["method"] == "deviced.scene_invoke"
        assert recorded["parsed"]["params"] == {"scene_id": 109}


def _make_cover_entity(central_control, item):
    """Create a cover entity with a minimal, realistic HA context.

    Returns ``(cover, tasks)``. The fake hass runs background tasks as real
    asyncio tasks; tests collect them via ``_finish_follow_tasks`` so no task
    outlives the test.
    """
    tasks: list[asyncio.Task] = []

    class _FakeHass:
        def async_create_background_task(self, coro, name):
            task = asyncio.ensure_future(coro)
            tasks.append(task)
            return task

    cover = BeckerCover(central_control=central_control, item=item)
    cover.hass = _FakeHass()
    cover.async_write_ha_state = lambda: None
    return cover, tasks


async def _finish_follow_tasks(cover, tasks) -> None:
    """Cancel and collect follow tasks so none lingers after the test."""
    cover._cancel_move_task()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
        tasks.clear()


async def test_cover_commands_reach_the_mock(mock_cc) -> None:
    """Cover entity open/close/stop/set_position send real commands."""
    cover, tasks = _make_cover_entity(
        CentralControl(mock_cc.address),
        {"id": 1, "name": "Test", "device_type": "shutter", "feedback": True},
    )
    await cover.async_update()  # HA adds the entity and reads the position first
    mock_cc.reset()

    await cover.async_open_cover()
    await cover.async_close_cover()
    await cover.async_stop_cover()
    await cover.async_set_cover_position(position=50)
    await _finish_follow_tasks(cover, tasks)

    commands = [recorded["parsed"]["params"] for recorded in mock_cc.requests]
    assert commands == [
        {"group_id": 1, "command": "move", "value": -1},  # open
        {"group_id": 1, "command": "move", "value": 1},  # close
        {"group_id": 1, "command": "move", "value": 0},  # stop
        {"group_id": 1, "command": "moveto", "value": 50},  # 100 - 50
    ]


async def test_reversed_awning_commands_are_flipped(mock_cc) -> None:
    """An awning (reverse type) flips the move direction."""
    cover, tasks = _make_cover_entity(
        CentralControl(mock_cc.address),
        {"id": 1, "name": "Test", "device_type": "awning", "feedback": False},
    )

    await cover.async_close_cover()
    await cover.async_open_cover()
    await _finish_follow_tasks(cover, tasks)

    commands = [recorded["parsed"]["params"] for recorded in mock_cc.requests]
    assert commands == [
        {"group_id": 1, "command": "move", "value": -1},  # close, reversed
        {"group_id": 1, "command": "move", "value": 1},  # open, reversed
    ]


async def test_cover_update_reads_state_from_the_mock(mock_cc) -> None:
    """async_update polls the mock and maps the raw value onto the position."""
    mock_cc.set_state(group={"value": 40, "error_flags": []}, item={"value": 40})
    cover, tasks = _make_cover_entity(
        CentralControl(mock_cc.address),
        {"id": 1, "name": "Test", "device_type": "shutter", "feedback": True},
    )

    await cover.async_update()
    await _finish_follow_tasks(cover, tasks)

    assert cover._attr_current_cover_position == 60  # 100 - 40
    assert _methods(mock_cc.requests[0]) == [
        "deviced.group_get_state",
        "deviced.item_get_state",
    ]


async def test_async_setup_entry_success(mock_cc) -> None:
    """async_setup_entry validates the item list and forwards platforms."""
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_forward_entry_setups=AsyncMock())
    )
    entry = SimpleNamespace(
        data={"host_address": mock_cc.address}, runtime_data=None
    )

    assert await async_setup_entry(hass, entry) is True
    assert isinstance(entry.runtime_data, CentralControl)
    hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
        entry, PLATFORMS
    )
    assert len(mock_cc.requests) == 1
    assert mock_cc.requests[0]["parsed"]["params"] == {"item_type": "group"}


async def test_async_setup_entry_rejects_invalid_item_list(mock_cc) -> None:
    """A device response without item_list fails the setup."""
    mock_cc.set_item_response({})  # result without item_list
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_forward_entry_setups=AsyncMock())
    )
    entry = SimpleNamespace(
        data={"host_address": mock_cc.address}, runtime_data=None
    )

    assert await async_setup_entry(hass, entry) is False
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()


async def test_sensor_style_state_keys_pass_through(mock_cc) -> None:
    """Sensor states use value-<type> keys and survive the merge.

    NOTE: The exact key spelling (value-wind et al.) is derived from the
    research report and is simulated, not hardware-verified.
    """
    mock_cc.set_state(group={"value": 40}, item={"value-wind": 8})
    cc = CentralControl(mock_cc.address)

    state = await cc.get_state(item_id=5)

    assert state == {"value": 40, "value-wind": 8}


class _ImmediateTimeout:
    """Async context manager pretending the deadline has already passed."""

    async def __aenter__(self):
        raise TimeoutError

    async def __aexit__(self, *exc) -> bool:
        return False


async def test_timeout_on_batch_request_returns_dict_not_list(mock_cc) -> None:
    """Document the `data is list` fallback bug for the batch case.

    On timeout, ``_jrpc_request`` intends to return ``[]`` for batch
    requests, but checks ``data is list`` (always False), so ``get_state``
    receives ``{}`` and returns ``{}`` instead of the intended list.
    """
    cc = CentralControl(mock_cc.address)

    with patch("asyncio.timeout", return_value=_ImmediateTimeout()):
        state = await cc.get_state(item_id=1)

    assert state == {}
    assert isinstance(state, dict)
    assert not mock_cc.requests, "timeout must abort before any response"


async def test_invalid_json_on_batch_request_returns_dict_not_list(mock_cc) -> None:
    """Same `data is list` bug via the JSONDecodeError branch."""
    mock_cc.set_raw_response("NOT JSON")
    cc = CentralControl(mock_cc.address)

    state = await cc.get_state(item_id=1)

    assert state == {}
    assert len(mock_cc.requests) == 1
