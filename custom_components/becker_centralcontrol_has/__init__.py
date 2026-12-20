"""The CentralControl integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .central_control import CentralControl
from .const import DOMAIN, PLATFORMS, SERVICE_RESTART_CENTRAL_CONTROL

if TYPE_CHECKING:
    from homeassistant.core import ServiceCall

type CentralControlConfigEntry = ConfigEntry[CentralControl]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register services for the integration."""
    import voluptuous as vol

    async def async_restart_central_control(call: ServiceCall) -> None:
        """Restart a configured CentralControl."""
        from homeassistant.config_entries import ConfigEntryState
        from homeassistant.exceptions import HomeAssistantError

        entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        host_address = call.data.get("host_address")
        if host_address is not None:
            entries = [
                entry
                for entry in entries
                if entry.data.get("host_address") == host_address
            ]

        if not entries:
            raise HomeAssistantError(
                "No matching CentralControl config entry is loaded"
            )
        if len(entries) != 1:
            raise HomeAssistantError(
                "Specify host_address when multiple CentralControls are configured"
            )

        try:
            await entries[0].runtime_data.async_restart()
        except (ConnectionError, TimeoutError, RuntimeError) as err:
            raise HomeAssistantError(
                f"Restarting the CentralControl failed: {err}"
            ) from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_RESTART_CENTRAL_CONTROL,
        async_restart_central_control,
        schema=vol.Schema({vol.Optional("host_address"): str}),
    )
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: CentralControlConfigEntry
) -> bool:
    """Set up CentralControl from a config entry."""

    address = entry.data["host_address"]
    cookie = entry.data.get("gw_token", None)
    invert_position = entry.data.get("invert_position", False)
    prefix = entry.data.get("prefix", None)

    central_control = CentralControl(
        address=address,
        cookie=cookie,
        invert_position=invert_position,
        prefix=prefix,
    )
    entry.runtime_data = central_control

    item_list: dict
    try:
        item_list = await central_control.get_item_list(item_type="group")
    except TimeoutError:
        return False

    if item_list.get("result", {}).get("item_list") is None:
        return False

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
