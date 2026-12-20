"""Representation of a Cover in the CentralControl."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import requests

from homeassistant.components.cover import (
    ATTR_POSITION,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .central_control import CentralControl
from .const import BECKER_COVER_REVERSE_TYPES, COVER_MAPPING, DOMAIN, MANUFACTURER

_LOGGER = logging.getLogger(__name__)

# Polling after a command, until the cover has stopped moving
MOVE_POLL_INTERVAL = 2  # seconds between requests
# The CentralControl only refreshes the position every few seconds
MOVE_STABLE_TIME = 10  # unchanged for this long: the cover has stopped
MOVE_TIMEOUT = 90  # give up after this


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Glue cover items to HASS entities."""

    central_control: CentralControl = entry.runtime_data
    try:
        item_list = await central_control.get_item_list(item_type="group")
        cover_list = []

        for item in item_list.get("result", {}).get("item_list", []):
            device_class = COVER_MAPPING.get(item.get("device_type"), None)
            if device_class is not None:
                cover_list.append(
                    BeckerCover(
                        central_control=central_control,
                        item=item,
                    )
                )

        async_add_entities(cover_list)
    except TimeoutError:
        _LOGGER.error("Failed to get item list")


class BeckerCover(CoverEntity):
    """Representation of a Becker cover."""

    def __init__(
        self,
        central_control,
        item,
    ) -> None:
        """Initialize the cover."""
        self._central_control: CentralControl = central_control
        self._item = item

        self._attr_name = f"{central_control.prefix}{item.get('name', 'Unknown')}"
        self._attr_unique_id = f"{central_control.prefix}_{item.get('id')}"
        self._moving: str | None = None
        self._move_task: asyncio.Task | None = None

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.unique_id)},
            manufacturer=MANUFACTURER,
            name=self.name,
        )

    @property
    def device_class(self) -> CoverDeviceClass | None:
        """Return the class of this device, from component DEVICE_CLASSES."""
        return COVER_MAPPING.get(self._item.get("device_type"))

    @property
    def is_opening(self) -> bool | None:
        """Return if the cover is opening or not."""
        return self._moving == "opening"

    @property
    def is_closing(self) -> bool | None:
        """Return if the cover is closing or not."""
        return self._moving == "closing"

    @property
    def is_closed(self) -> bool | None:
        """Return if the cover is closed."""
        if self._item.get("backend") == "centronic":
            return None
        if self._attr_current_cover_position == 0:
            if self._central_control.invert_position:
                return False
            return True
        if self._attr_current_cover_position == 100:
            if self._central_control.invert_position:
                return True
            return False
        # Any position between the end stops means that the cover is open.
        return False

    @property
    def unique_id(self) -> str:
        """The items unique id, prefixed so several CentralControls can coexist."""
        return f"{self._central_control.prefix}{self._item.get('id')}"

    @property
    def name(self) -> str:
        """The items name, "Unknown" if None."""
        return f"{self._item.get('name', 'Unknown')}"

    @property
    def should_poll(self) -> bool:
        """True if the item has the feedback flag."""
        if self._item.get("feedback", False) is True:
            return True
        return False

    @property
    def supported_features(self) -> CoverEntityFeature:
        """Flag supported features."""
        _supported_features = (
            CoverEntityFeature.OPEN | CoverEntityFeature.STOP | CoverEntityFeature.CLOSE
        )
        if self._item.get("feedback") is True:
            _supported_features |= CoverEntityFeature.SET_POSITION

        return _supported_features

    @property
    def reversed(self) -> bool:
        """Whether the conver is reversed (only awning)."""

        # exlude awning from invert_position
        if (
            self._central_control.invert_position
            and self._item.get("device_type") not in BECKER_COVER_REVERSE_TYPES
        ):
            return True

        return self._item.get("device_type") in BECKER_COVER_REVERSE_TYPES

    async def _send(
        self, command: str, value: int, moving: str | None, target: int | None = None
    ) -> None:
        """Send a command and follow the movement of covers with feedback."""
        await self._central_control.group_send_command(
            group_id=int(self._item.get("id")), command=command, value=value
        )
        if self._item.get("feedback") is not True:
            return

        self._moving = moving
        self.async_write_ha_state()
        self._cancel_move_task()
        self._move_task = self.hass.async_create_background_task(
            self._follow_movement(target), f"becker follow cover {self.unique_id}"
        )

    def _cancel_move_task(self) -> None:
        if self._move_task is not None and not self._move_task.done():
            self._move_task.cancel()

    async def _follow_movement(self, target: int | None) -> None:
        """Poll until the target is reached or the position stops changing."""
        began = changed = time.monotonic()
        last = self._attr_current_cover_position
        try:
            while time.monotonic() - began < MOVE_TIMEOUT:
                await asyncio.sleep(MOVE_POLL_INTERVAL)
                await self.async_update()
                position = self._attr_current_cover_position
                if position != last:
                    changed = time.monotonic()
                    # After a stop command the cover stays "not moving"
                    if self._moving and last is not None and position is not None:
                        self._moving = "opening" if position > last else "closing"
                    last = position
                if target is not None and position is not None:
                    if abs(position - target) <= 1:
                        break
                if time.monotonic() - changed >= MOVE_STABLE_TIME:
                    break
                self.async_write_ha_state()
        finally:
            # Always clear the movement state, also on unexpected errors or
            # cancellation, so the cover cannot stay "opening"/"closing".
            self._moving = None
            self.async_write_ha_state()

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the cover."""
        await self._send("move", -1 if self.reversed else 1, "closing", 0)

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the cover."""
        await self._send("move", 1 if self.reversed else -1, "opening", 100)

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover."""
        await self._send("move", 0, None)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Set the covers position."""
        target = int(kwargs[ATTR_POSITION])
        value = target if self.reversed else 100 - target
        current = getattr(self, "_attr_current_cover_position", None)
        moving = None
        if current is not None and target != current:
            moving = "opening" if target > current else "closing"
        await self._send("moveto", value, moving, target)

    async def async_added_to_hass(self) -> None:
        """Complete the initialization."""
        await self.async_update()

    async def async_will_remove_from_hass(self) -> None:
        """Stop following the movement."""
        self._cancel_move_task()

    async def async_update(self) -> None:
        """Update the cover position."""
        try:
            state = await self._central_control.get_state(item_id=int(self._item.get("id")))
        except requests.RequestException as err:
            if getattr(self, "_attr_available", True):
                _LOGGER.warning("CentralControl is not reachable: %s", err)
            self._attr_available = False
            return
        self._attr_available = True
        if state is not None and state.get("value", None) is not None:
            if self.reversed:
                self._attr_current_cover_position = int(state.get("value", "0"))
            else:
                self._attr_current_cover_position = 100 - int(state.get("value", "0"))
