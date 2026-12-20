"""Tests for the CentralControl API client."""

import asyncio
import contextlib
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
    """Reject another restart while the guard is set."""
    central_control = CentralControl("192.168.1.64")
    central_control._restart_active = True

    try:
        await central_control.async_restart()
    except RuntimeError as err:
        assert "already in progress" in str(err)
    else:
        raise AssertionError("Expected concurrent restart to be rejected")


async def test_concurrent_restarts_run_exactly_one_and_guard_recovers() -> None:
    """Two simultaneous restarts run exactly one; the guard clears after end."""
    central_control = CentralControl("192.168.1.64")
    calls: list[float] = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_restart(recovery_timeout: float) -> None:
        calls.append(recovery_timeout)
        started.set()
        await release.wait()

    with patch.object(central_control, "_async_restart", new=slow_restart):
        first = asyncio.create_task(central_control.async_restart())
        await started.wait()

        # The second call must be rejected immediately while the first runs.
        try:
            await central_control.async_restart()
        except RuntimeError as err:
            assert "already in progress" in str(err)
        else:
            raise AssertionError("Expected concurrent restart to be rejected")

        release.set()
        await first

    assert calls == [300], "exactly one reboot may run"

    # After completion a new restart is possible again.
    with patch.object(central_control, "_async_restart", new=AsyncMock()) as second:
        await central_control.async_restart()
        second.assert_awaited_once_with(300)

    # Cancellation also clears the guard.
    started.clear()
    with patch.object(central_control, "_async_restart", new=slow_restart):
        task = asyncio.create_task(central_control.async_restart())
        await started.wait()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    with patch.object(central_control, "_async_restart", new=AsyncMock()) as third:
        await central_control.async_restart()
        third.assert_awaited_once_with(300)
