"""Regression tests for the climate native-property deprecations (#36/#37)."""

from __future__ import annotations

import sys
from enum import Enum, IntFlag
from types import ModuleType, SimpleNamespace


def _install_homeassistant_stubs() -> None:
    """Install minimal Home Assistant stubs needed to import the climate."""

    homeassistant = ModuleType("homeassistant")
    components = ModuleType("homeassistant.components")
    climate = ModuleType("homeassistant.components.climate")
    cover = ModuleType("homeassistant.components.cover")
    config_entries = ModuleType("homeassistant.config_entries")
    const = ModuleType("homeassistant.const")
    core = ModuleType("homeassistant.core")
    helpers = ModuleType("homeassistant.helpers")
    device_registry = ModuleType("homeassistant.helpers.device_registry")
    entity_platform = ModuleType("homeassistant.helpers.entity_platform")

    class ClimateEntity:
        pass

    class ClimateEntityFeature(IntFlag):
        TARGET_TEMPERATURE = 1
        PRESET_MODE = 2
        TURN_ON = 4
        TURN_OFF = 8

    class HVACMode(str, Enum):
        HEAT = "heat"
        OFF = "off"

    class UnitOfTemperature(str, Enum):
        CELSIUS = "celsius"

    class ConfigEntry:
        pass

    class DeviceInfo(dict):
        pass

    class CoverDeviceClass:
        AWNING = "awning"
        DOOR = "door"
        WINDOW = "window"
        SHUTTER = "shutter"
        BLIND = "blind"
        SHADE = "shade"

    class Platform:
        CLIMATE = "climate"
        COVER = "cover"
        LIGHT = "light"
        SCENE = "scene"
        SENSOR = "sensor"

    climate.ClimateEntity = ClimateEntity
    climate.ClimateEntityFeature = ClimateEntityFeature
    climate.HVACMode = HVACMode
    cover.CoverDeviceClass = CoverDeviceClass
    config_entries.ConfigEntry = ConfigEntry
    const.ATTR_TEMPERATURE = "temperature"
    const.Platform = Platform
    const.UnitOfTemperature = UnitOfTemperature
    core.HomeAssistant = object
    device_registry.DeviceInfo = DeviceInfo
    entity_platform.AddEntitiesCallback = object

    sys.modules.update(
        {
            "homeassistant": homeassistant,
            "homeassistant.components": components,
            "homeassistant.components.climate": climate,
            "homeassistant.components.cover": cover,
            "homeassistant.config_entries": config_entries,
            "homeassistant.const": const,
            "homeassistant.core": core,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.entity_platform": entity_platform,
        }
    )


_install_homeassistant_stubs()

from custom_components.becker_centralcontrol_has.climate import (  # noqa: E402
    BeckerClimate,
)


def _entity() -> BeckerClimate:
    return BeckerClimate(
        central_control=SimpleNamespace(prefix=""), item={"id": 1, "name": "Zone"}
    )


def test_native_temperature_unit_matches_legacy() -> None:
    """The native unit member exists and carries the same value."""
    assert (
        BeckerClimate._attr_native_temperature_unit
        == BeckerClimate._attr_temperature_unit
        == "celsius"
    )


def test_native_target_temperature_matches_legacy() -> None:
    """Both target-temperature members return the same value."""
    entity = _entity()
    assert entity.target_temperature is None
    assert entity.native_target_temperature is None

    entity._target = 21.5
    assert entity.target_temperature == 21.5
    assert entity.native_target_temperature == 21.5
