"""Tests for the CentralControl API client."""

import importlib.util
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

MODULE_PATH = (
    Path(__file__).parents[1]
    / "custom_components"
    / "becker_centralcontrol_has"
    / "central_control.py"
)
spec = importlib.util.spec_from_file_location("central_control", MODULE_PATH)
central_control_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(central_control_module)
CentralControl = central_control_module.CentralControl


async def test_jrpc_request_decodes_utf8_response_content() -> None:
    """Decode CentralControl JSON-RPC responses as UTF-8.

    The CC51 returns text/plain without a charset, so requests may expose
    response.text as ISO-8859-1/latin-1 mojibake (for example ``KÃ¼che``).
    """

    response = Mock()
    response.content = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "result": {
                    "item_list": [
                        {"id": 3, "type": "group", "name": "Küche links"},
                        {"id": 6, "type": "group", "name": "Tür links"},
                    ]
                },
            },
            ensure_ascii=False,
        )
        + "\0"
    ).encode()
    response.text = response.content.decode("latin-1")

    central_control = CentralControl("192.168.1.64")

    with patch.object(central_control_module.requests, "post", return_value=response):
        result = await central_control.get_item_list(item_type="group")

    items = result["result"]["item_list"]
    assert items[0]["name"] == "Küche links"
    assert items[1]["name"] == "Tür links"


async def test_restart_reboots_and_waits_for_ping() -> None:
    """Restart the device and return once it responds again."""
    central_control = CentralControl("192.168.1.64")
    request = AsyncMock(
        side_effect=[
            {"result": True},
            {"result": True},
            {"result": True},
        ]
    )

    with (
        patch.object(central_control, "_jrpc_method_request", new=request),
        patch.object(central_control_module.asyncio, "sleep", new=AsyncMock()),
    ):
        await central_control.async_restart()

    assert [call.args[0] for call in request.await_args_list] == [
        "systemd.info_ping",
        "systemd.os_reboot",
        "systemd.info_ping",
    ]


async def test_restart_retries_when_reboot_closes_connection() -> None:
    """A connection timeout during reboot is expected and should be retried."""
    central_control = CentralControl("192.168.1.64")
    request = AsyncMock(
        side_effect=[
            {"result": True},
            TimeoutError,
            {"error": "temporarily unavailable"},
            {"result": True},
        ]
    )

    with (
        patch.object(central_control, "_jrpc_method_request", new=request),
        patch.object(central_control_module.asyncio, "sleep", new=AsyncMock()),
    ):
        await central_control.async_restart()

    assert request.await_count == 4


async def test_restart_raises_if_device_does_not_recover() -> None:
    """Report a timeout when the device is still unavailable at the deadline."""
    central_control = CentralControl("192.168.1.64")
    request = AsyncMock(
        side_effect=[
            {"result": True},
            {"result": True},
            {"error": "temporarily unavailable"},
        ]
    )

    with (
        patch.object(central_control, "_jrpc_method_request", new=request),
        patch.object(central_control_module.asyncio, "sleep", new=AsyncMock()),
    ):
        try:
            await central_control.async_restart(recovery_timeout=0)
        except TimeoutError as err:
            assert "did not respond" in str(err)
        else:
            raise AssertionError("Expected restart recovery to time out")


async def test_restart_rejects_concurrent_attempt() -> None:
    """Reject another restart while the lock is held."""
    central_control = CentralControl("192.168.1.64")

    async with central_control._restart_lock:
        try:
            await central_control.async_restart()
        except RuntimeError as err:
            assert "already in progress" in str(err)
        else:
            raise AssertionError("Expected concurrent restart to be rejected")
