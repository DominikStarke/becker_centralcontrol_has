"""Tests for the `restart_central_control` service (PR #35)."""

from __future__ import annotations

import sys
from enum import IntFlag
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


def _install_homeassistant_stubs() -> None:
    """Install minimal Home Assistant stubs needed by the integration."""

    homeassistant = ModuleType("homeassistant")
    components = ModuleType("homeassistant.components")
    cover = ModuleType("homeassistant.components.cover")
    config_entries = ModuleType("homeassistant.config_entries")
    const = ModuleType("homeassistant.const")
    core = ModuleType("homeassistant.core")
    exceptions = ModuleType("homeassistant.exceptions")
    helpers = ModuleType("homeassistant.helpers")
    device_registry = ModuleType("homeassistant.helpers.device_registry")
    entity_platform = ModuleType("homeassistant.helpers.entity_platform")

    class CoverEntity:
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

    class ConfigEntryState:
        LOADED = "loaded"
        NOT_LOADED = "not_loaded"

    class DeviceInfo(dict):
        pass

    class Platform:
        CLIMATE = "climate"
        COVER = "cover"
        LIGHT = "light"
        NUMBER = "number"
        SCENE = "scene"
        SENSOR = "sensor"

    class HomeAssistantError(Exception):
        pass

    cover.ATTR_POSITION = "position"
    cover.CoverDeviceClass = CoverDeviceClass
    cover.CoverEntity = CoverEntity
    cover.CoverEntityFeature = CoverEntityFeature
    config_entries.ConfigEntry = ConfigEntry
    config_entries.ConfigEntryState = ConfigEntryState
    const.Platform = Platform
    core.HomeAssistant = object
    exceptions.HomeAssistantError = HomeAssistantError
    device_registry.DeviceInfo = DeviceInfo
    entity_platform.AddEntitiesCallback = object

    sys.modules.update(
        {
            "homeassistant": homeassistant,
            "homeassistant.components": components,
            "homeassistant.components.cover": cover,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.core": core,
            "homeassistant.exceptions": exceptions,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.entity_platform": entity_platform,
        }
    )


_install_homeassistant_stubs()

from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.becker_centralcontrol_has import async_setup  # noqa: E402
from custom_components.becker_centralcontrol_has.const import (  # noqa: E402
    DOMAIN,
    SERVICE_RESTART_CENTRAL_CONTROL,
)


async def _register_handler(hass) -> object:
    """Run async_setup and return the registered service handler."""
    assert await async_setup(hass, {}) is True
    hass.services.async_register.assert_called_once()
    args, kwargs = hass.services.async_register.call_args
    assert args[0] == DOMAIN
    assert args[1] == SERVICE_RESTART_CENTRAL_CONTROL
    assert "schema" in kwargs
    return args[2]


def _fake_hass(entries) -> SimpleNamespace:
    return SimpleNamespace(
        services=SimpleNamespace(async_register=Mock()),
        config_entries=SimpleNamespace(async_entries=lambda domain: entries),
    )


@pytest.fixture(autouse=True)
def _ha_stubs_active() -> None:
    """Ensure the call-time stubs are present.

    Other test modules overwrite shared ``sys.modules`` entries during
    collection; the service handler imports ``ConfigEntryState`` and
    ``HomeAssistantError`` at call time, so they must exist on the current
    modules (without replacing classes the test module already imported).
    """
    ce = sys.modules.setdefault(
        "homeassistant.config_entries", ModuleType("homeassistant.config_entries")
    )
    if not hasattr(ce, "ConfigEntryState"):

        class ConfigEntryState:
            LOADED = "loaded"
            NOT_LOADED = "not_loaded"

        ce.ConfigEntryState = ConfigEntryState

    exc = sys.modules.setdefault(
        "homeassistant.exceptions", ModuleType("homeassistant.exceptions")
    )
    if not hasattr(exc, "HomeAssistantError"):

        class HomeAssistantError(Exception):
            pass

        exc.HomeAssistantError = HomeAssistantError


def _entry(address: str, state=ConfigEntryState.LOADED):
    entry = SimpleNamespace(
        state=state,
        data={"host_address": address},
        runtime_data=SimpleNamespace(async_restart=AsyncMock()),
    )
    return entry


async def test_restart_service_is_registered() -> None:
    """async_setup registers the restart service with a schema."""
    hass = _fake_hass([])

    handler = await _register_handler(hass)

    assert callable(handler)


async def test_restart_service_restarts_loaded_entry() -> None:
    """The handler restarts the single loaded entry."""
    entry = _entry("192.168.1.10")
    hass = _fake_hass([entry])
    handler = await _register_handler(hass)

    await handler(SimpleNamespace(data={}))

    entry.runtime_data.async_restart.assert_awaited_once_with()


async def test_restart_service_disambiguates_by_host_address() -> None:
    """With multiple entries, host_address selects exactly one."""
    first = _entry("192.168.1.10")
    second = _entry("192.168.1.11")
    hass = _fake_hass([first, second])
    handler = await _register_handler(hass)

    await handler(SimpleNamespace(data={"host_address": "192.168.1.11"}))

    first.runtime_data.async_restart.assert_not_awaited()
    second.runtime_data.async_restart.assert_awaited_once_with()


async def test_restart_service_requires_address_with_multiple_entries() -> None:
    """Without host_address and with multiple entries the call fails."""
    hass = _fake_hass([_entry("192.168.1.10"), _entry("192.168.1.11")])
    handler = await _register_handler(hass)

    with pytest.raises(HomeAssistantError, match="Specify host_address"):
        await handler(SimpleNamespace(data={}))


async def test_restart_service_unknown_address_fails() -> None:
    """An unknown host_address matches no entry."""
    hass = _fake_hass([_entry("192.168.1.10")])
    handler = await _register_handler(hass)

    with pytest.raises(HomeAssistantError, match="No matching"):
        await handler(SimpleNamespace(data={"host_address": "10.0.0.1"}))


async def test_restart_service_ignores_unloaded_entries() -> None:
    """Only loaded entries are considered."""
    hass = _fake_hass([_entry("192.168.1.10", state=ConfigEntryState.NOT_LOADED)])
    handler = await _register_handler(hass)

    with pytest.raises(HomeAssistantError, match="No matching"):
        await handler(SimpleNamespace(data={}))


async def test_restart_service_wraps_device_failures() -> None:
    """Device restart failures surface as HomeAssistantError."""
    entry = _entry("192.168.1.10")
    entry.runtime_data.async_restart.side_effect = ConnectionError("no ping")
    hass = _fake_hass([entry])
    handler = await _register_handler(hass)

    with pytest.raises(
        HomeAssistantError, match="Restarting the CentralControl failed"
    ):
        await handler(SimpleNamespace(data={}))
