"""Regression guards for the removed deprecations (#32 and #36/#37 smoke)."""

from __future__ import annotations

import json
import subprocess
import sys
from enum import IntFlag
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).parents[1]

# Real-Home-Installation smoke test: the integration imports must not emit
# the three deprecations fixed for #32/#36/#37. Stubs are not sufficient
# evidence, so this runs in a subprocess with the real homeassistant.
SMOKE_SCRIPT = """
import logging
import re
import sys
import warnings

repo = sys.argv[1]
patterns = [
    r"\\b_attr_temperature_unit\\b",
    r"\\btarget_temperature\\b",
    r"\\bCONN_CLASS_LOCAL_POLL\\b",
]

messages = []


class _Tee:
    # Collect everything written to stderr as well.

    def __init__(self, stream):
        self._stream = stream

    def write(self, s):
        messages.append(s)
        self._stream.write(s)
        return len(s)

    def flush(self):
        self._stream.flush()


sys.stderr = _Tee(sys.stderr)


class _Capture(logging.Handler):
    def emit(self, record):
        messages.append(record.getMessage())


logging.getLogger().addHandler(_Capture())
logging.getLogger().setLevel(logging.WARNING)

import homeassistant  # noqa: F401  (must be imported before the integration)

sys.path.insert(0, repo)
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    import custom_components.becker_centralcontrol_has.climate as climate
    import custom_components.becker_centralcontrol_has.config_flow  # noqa: F401
    from types import SimpleNamespace

    entity = climate.BeckerClimate(
        central_control=SimpleNamespace(prefix=""), item={"id": 1}
    )
    _ = entity._attr_temperature_unit
    _ = entity.target_temperature
    _ = entity.native_target_temperature
    messages.extend(str(w.message) for w in caught)


def is_bad(message: str) -> bool:
    return any(re.search(p, message) for p in patterns)


bad = [m for m in messages if is_bad(m)]
if bad:
    print("DEPRECATIONS FOUND:", bad[:3], file=sys.stderr)
    sys.exit(1)
print("OK: no affected deprecations")
"""


def _install_homeassistant_stubs() -> None:
    """Install minimal Home Assistant stubs needed for the config flow."""

    homeassistant = ModuleType("homeassistant")
    components = ModuleType("homeassistant.components")
    cover = ModuleType("homeassistant.components.cover")
    config_entries = ModuleType("homeassistant.config_entries")
    const = ModuleType("homeassistant.const")
    core = ModuleType("homeassistant.core")
    exceptions = ModuleType("homeassistant.exceptions")
    helpers = ModuleType("homeassistant.helpers")
    config_validation = ModuleType("homeassistant.helpers.config_validation")
    device_registry = ModuleType("homeassistant.helpers.device_registry")
    entity_platform = ModuleType("homeassistant.helpers.entity_platform")

    class ConfigFlow:
        def __init_subclass__(cls, domain=None, **kwargs):
            super().__init_subclass__(**kwargs)

    class HomeAssistantError(Exception):
        pass

    class CoverDeviceClass:
        AWNING = "awning"
        DOOR = "door"
        WINDOW = "window"
        SHUTTER = "shutter"
        BLIND = "blind"
        SHADE = "shade"

    class CoverEntity:
        pass

    class CoverEntityFeature(IntFlag):
        OPEN = 1
        CLOSE = 2
        STOP = 4
        SET_POSITION = 8

    class Platform:
        CLIMATE = "climate"
        COVER = "cover"
        LIGHT = "light"
        SCENE = "scene"
        SENSOR = "sensor"

    class DeviceInfo(dict):
        pass

    cover.CoverDeviceClass = CoverDeviceClass
    cover.CoverEntity = CoverEntity
    cover.CoverEntityFeature = CoverEntityFeature
    # The constant still exists in Home Assistant; the integration must
    # simply not define its own CONNECTION_CLASS any more.
    config_entries.CONN_CLASS_LOCAL_POLL = "local_poll"
    config_entries.ConfigFlow = ConfigFlow
    config_entries.ConfigEntry = ConfigFlow
    const.Platform = Platform
    core.HomeAssistant = object
    exceptions.HomeAssistantError = HomeAssistantError
    config_validation.string = "string"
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
            "homeassistant.helpers.config_validation": config_validation,
            "homeassistant.helpers.device_registry": device_registry,
            "homeassistant.helpers.entity_platform": entity_platform,
        }
    )


_install_homeassistant_stubs()

# Keep a reference to the stub module: later-collected test modules may
# replace the shared sys.modules entries before the tests run.
_ha_config_entries = sys.modules["homeassistant.config_entries"]

from custom_components.becker_centralcontrol_has import config_flow as flow_module  # noqa: E402


def test_config_flow_defines_no_own_connection_class() -> None:
    """The integration must not define CONNECTION_CLASS (#32)."""
    assert not hasattr(flow_module.ConfigFlow, "CONNECTION_CLASS")
    # Sanity: the upstream constant itself still exists.
    assert _ha_config_entries.CONN_CLASS_LOCAL_POLL == "local_poll"


def test_manifest_iot_class_is_local_polling() -> None:
    """The manifest keeps declaring local_polling (#32)."""
    manifest = json.loads(
        (
            REPO_ROOT
            / "custom_components"
            / "becker_centralcontrol_has"
            / "manifest.json"
        ).read_text()
    )
    assert manifest["iot_class"] == "local_polling"


def test_integration_imports_emit_no_affected_deprecations() -> None:
    """Real-homeassistant smoke: no deprecations for the three fixed names."""
    result = subprocess.run(
        [sys.executable, "-c", SMOKE_SCRIPT, str(REPO_ROOT)],
        capture_output=True,
        text=True,
        timeout=180,
        cwd=str(REPO_ROOT),
    )
    assert result.returncode == 0, result.stderr or result.stdout
