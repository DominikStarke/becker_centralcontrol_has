"""Local HTTP mock of the CC51 RPC endpoint (``/cgi-bin/cc51rpc.cgi``).

Speaks the same protocol as a real CentralControl device:

* JSON-RPC 2.0 request bodies, NUL-terminated, sent as ``text/plain``.
* A request may be a single object or a batch array; the response mirrors
  the shape (a batch request gets a batch array response).
* Responses are NUL-terminated JSON with ``Content-Type: text/plain``.

Every incoming request is recorded (raw body + parsed JSON) so tests can
assert on the exact commands the integration sent.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# Realistic default item list, mirroring the fields the integration uses
# (id/type/name/device_type/feedback/backend, cf. cover.py and scene.py).
# NOTE: Field names are derived from the integration code, not from public
# vendor documentation. The `backend` values ("btr"/"centronic") are
# simulated — not hardware-verified.
DEFAULT_ITEM_LIST: list[dict] = [
    {
        "id": 1,
        "type": "group",
        "name": "Rollladen Küche",
        "device_type": "shutter",
        "feedback": True,
        "backend": "btr",
    },
    {
        "id": 2,
        "type": "group",
        "name": "Jalousie Schlafzimmer",
        "device_type": "venetian",
        "feedback": True,
        "backend": "btr",
    },
    {
        "id": 3,
        "type": "group",
        "name": "Markise Terrasse",
        "device_type": "awning",
        "feedback": False,
        "backend": "centronic",
    },
    {"id": 109, "type": "scene", "name": "Abend"},
    {
        # Sensor items carry id/name/remote_type (REMOTE_TYPES values, cf.
        # const.py). The `type` value "sensor" is simulated.
        "id": 5,
        "type": "sensor",
        "name": "Windfühler",
        "remote_type": "sensor-wind",
        "backend": "btr",
    },
]


class _CC51RpcHandler(BaseHTTPRequestHandler):
    """Handles POST /cgi-bin/cc51rpc.cgi for a :class:`CC51RpcMock`."""

    def do_POST(self) -> None:  # noqa: N802
        mock: CC51RpcMock = self.server.mock  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        raw_override = mock._raw_response
        if raw_override is not None:
            payload = (raw_override + "\0").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            mock._record(body, {"raw": "invalid-json"})
            return
        try:
            parsed = json.loads(body.replace("\0", ""))
        except json.JSONDecodeError:
            self.send_error(400, "invalid JSON-RPC body")
            return
        mock._record(body, parsed)

        response = mock._dispatch(parsed)
        payload = (json.dumps(response, ensure_ascii=False) + "\0").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:
        """Silence the default request log."""


class CC51RpcMock:
    """Test double of a CentralControl (CC41/CC51) RPC device."""

    def __init__(self) -> None:
        """Create the mock and bind it to an ephemeral local port."""
        self._lock = threading.Lock()
        self._requests: list[dict] = []
        self._item_response: dict | None = None  # override of the whole result
        self._item_list: list[dict] = list(DEFAULT_ITEM_LIST)
        self._group_state: dict = {"value": 40, "error_flags": []}
        self._item_state: dict = {"value": 40}
        self._raw_response: str | None = None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _CC51RpcHandler)
        self._server.mock = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True
        )
        self.address = f"127.0.0.1:{self._server.server_port}"

    def start(self) -> CC51RpcMock:
        """Start serving in a background thread."""
        self._thread.start()
        return self

    def stop(self) -> None:
        """Shut the server down."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    # -- fixture configuration -------------------------------------------------

    def set_item_list(self, items: list[dict]) -> None:
        """Set the item list served for ``deviced_get_item_list``."""
        self._item_response = None
        self._item_list = items

    def set_item_response(self, result: dict | None) -> None:
        """Override the whole ``result`` of ``deviced_get_item_list``."""
        self._item_response = result

    def set_raw_response(self, text: str | None) -> None:
        """Reply with arbitrary (e.g. invalid) text instead of JSON."""
        self._raw_response = text

    def set_state(self, group: dict | None, item: dict | None) -> None:
        """Set the states served by group_get_state / item_get_state."""
        if group is not None:
            self._group_state = group
        if item is not None:
            self._item_state = item

    def reset(self) -> None:
        """Drop all recorded requests."""
        with self._lock:
            self._requests.clear()

    @property
    def requests(self) -> list[dict]:
        """Recorded requests as ``{"raw": str, "parsed": obj}`` dicts."""
        with self._lock:
            return list(self._requests)

    # -- internals ---------------------------------------------------------------

    def _record(self, raw: str, parsed: Any) -> None:
        with self._lock:
            self._requests.append({"raw": raw, "parsed": parsed})

    def _dispatch(self, parsed: Any) -> Any:
        if isinstance(parsed, list):
            return [self._dispatch_one(req) for req in parsed]
        return self._dispatch_one(parsed)

    def _dispatch_one(self, request: dict) -> dict:
        method = request.get("method", "")
        params = request.get("params", {})

        if method == "deviced.deviced_get_item_list":
            if self._item_response is not None:
                result: dict = dict(self._item_response)
            else:
                item_type = params.get("item_type")
                items = [
                    item
                    for item in self._item_list
                    if not item_type or item.get("type") == item_type
                ]
                result = {"item_list": items}
        elif method == "deviced.group_get_state":
            result = {"state": dict(self._group_state)}
        elif method == "deviced.item_get_state":
            result = {"state": dict(self._item_state)}
        elif method == "deviced.group_send_command":
            # NOTE: The empty ack is simulated (result: {}); the real device
            # response shape is not hardware-verified.
            result = {}
        elif method in ("deviced.scene_invoke", "deviced.scene_stop"):
            # NOTE: Empty ack simulated, not hardware-verified.
            result = {}
        else:
            return {
                "jsonrpc": "2.0",
                "id": request.get("id", 0),
                "error": {"message": f"method not found: {method}"},
            }

        return {"jsonrpc": "2.0", "id": request.get("id", 0), "result": result}
