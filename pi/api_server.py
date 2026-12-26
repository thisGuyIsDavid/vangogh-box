import asyncio
from collections import deque
from collections.abc import Callable
from datetime import datetime
import hmac
import json
from pathlib import Path
import re
from typing import Any

from state import BoxState

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnApiLog = Callable[[str], None]
OnLockAction = Callable[[], Any]
GetMode = Callable[[], str]

_SOURCE_CLEAN_RE = re.compile(r"[^A-Za-z0-9._:-]+")
_MAX_BODY_BYTES = 16_384
_RECENT_EVENTS_MAX = 60
_SSE_KEEPALIVE_SEC = 20.0
_WEB_INDEX_PATH = Path(__file__).resolve().parent / "web" / "index.html"

_STATUS_TEXT = {
    200: "OK",
    400: "Bad Request",
    401: "Unauthorized",
    404: "Not Found",
    408: "Request Timeout",
    409: "Conflict",
    413: "Payload Too Large",
    500: "Internal Server Error",
}


def _sanitize_source(raw: str | None, default: str = "shortcut", max_len: int = 16) -> str:
    if not raw:
        return default
    cleaned = _SOURCE_CLEAN_RE.sub("-", raw.strip()).strip("-.")
    return (cleaned or default)[:max_len]


def _snapshot_state(state: BoxState) -> dict[str, Any]:
    if hasattr(state, "to_dict") and callable(state.to_dict):
        return state.to_dict()
    return {
        key: value
        for key, value in vars(state).items()
        if not key.startswith("_") and not callable(value)
    }


def _format_sse(event: str, payload: dict[str, Any]) -> bytes:
    data = json.dumps(payload, separators=(",", ":"))
    return f"event: {event}\ndata: {data}\n\n".encode("utf-8")


class StateApiServer:
    """Lightweight asyncio HTTP + SSE server for reading and updating BoxState."""

    def __init__(
        self,
        state: BoxState,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnApiLog | None = None,
        api_key: str | None = None,
        on_lock_action: OnLockAction | None = None,
        get_mode: GetMode | None = None,
    ) -> None:
        self.state = state
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log
        self.api_key = api_key
        self.on_lock_action = on_lock_action
        self.get_mode = get_mode
        self._server: asyncio.AbstractServer | None = None
        self._sse_clients: set[asyncio.StreamWriter] = set()
        self._recent_events: deque[dict[str, str]] = deque(maxlen=_RECENT_EVENTS_MAX)

    def _current_mode(self) -> str:
        if self.get_mode is not None:
            try:
                return self.get_mode()
            except Exception:
                pass
        flags = getattr(self.state, "flags", {})
        if flags.get("ringing", False):
            return "ALERT:RINGING"
        if flags.get("coffee", False):
            return "ALERT:COFFEE"
        if flags.get("in_meeting", False):
            return "IN:MEETING"
        if flags.get("reminder", False):
            return "REMINDER"
        if flags.get("cochlear", False):
            return "COCHLEAR:ON"
        if flags.get("ble_connected", False) and flags.get("serial_alive", False):
            return "CONNECTED"
        if flags.get("serial_alive", False):
            return "SERIAL:ONLY"
        return "STANDBY"

    def broadcast_state(self) -> None:
        """Push the current mode and BoxState snapshot to all connected SSE clients."""
        if not self._sse_clients:
            return
        frame = _format_sse(
            "state",
            {"mode": self._current_mode(), "state": _snapshot_state(self.state)},
        )
        self._broadcast_raw(frame)

    def broadcast_event(self, source: str, message: str, ts: str = "") -> None:
        """Append a feed event to the ring buffer and push it to all connected SSE clients."""
        entry = {
            "ts": ts or datetime.now().strftime("%H:%M:%S"),
            "source": source,
            "message": message,
        }
        self._recent_events.append(entry)
        if not self._sse_clients:
            return
        self._broadcast_raw(_format_sse("log", entry))

    def _broadcast_raw(self, frame: bytes) -> None:
        dead: list[asyncio.StreamWriter] = []
        for writer in list(self._sse_clients):
            if writer.is_closing():
                dead.append(writer)
                continue
            try:
                writer.write(frame)
            except Exception:
                dead.append(writer)
        for writer in dead:
            self._sse_clients.discard(writer)

    async def start(self, host: str = "0.0.0.0", port: int = 8787) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(
            self._handle_client,
            host=host,
            port=port,
            reuse_address=True,
        )

    async def stop(self) -> None:
        for writer in list(self._sse_clients):
            try:
                writer.close()
            except Exception:
                pass
        self._sse_clients.clear()

        server = self._server
        self._server = None
        if server is None:
            return
        server.close()
        try:
            await server.wait_closed()
        except Exception:
            pass

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass

    async def _send_json(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        payload: dict[str, Any],
    ) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        reason = _STATUS_TEXT.get(status, "OK")
        headers = (
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Cache-Control: no-store\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n"
            "\r\n"
        ).encode("latin-1")
        writer.write(headers + body)
        await writer.drain()

    async def _send_html(self, writer: asyncio.StreamWriter, html_bytes: bytes) -> None:
        headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/html; charset=utf-8\r\n"
            "Cache-Control: no-store\r\n"
            f"Content-Length: {len(html_bytes)}\r\n"
            "Connection: close\r\n"
            "\r\n"
        ).encode("latin-1")
        writer.write(headers + html_bytes)
        await writer.drain()

    async def _handle_sse(self, writer: asyncio.StreamWriter) -> None:
        headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream; charset=utf-8\r\n"
            "Cache-Control: no-cache\r\n"
            "Connection: keep-alive\r\n"
            "X-Accel-Buffering: no\r\n"
            "\r\n"
        ).encode("latin-1")
        writer.write(headers)
        init_frame = _format_sse(
            "init",
            {
                "mode": self._current_mode(),
                "state": _snapshot_state(self.state),
                "logs": list(self._recent_events),
            },
        )
        writer.write(init_frame)
        await writer.drain()

        self._sse_clients.add(writer)
        try:
            while self._server is not None and not writer.is_closing():
                await asyncio.sleep(_SSE_KEEPALIVE_SEC)
                if writer.is_closing():
                    break
                writer.write(b": keepalive\n\n")
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError, OSError):
            pass
        finally:
            self._sse_clients.discard(writer)

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        peer = writer.get_extra_info("peername")
        peer_host = peer[0] if isinstance(peer, tuple) and peer else "unknown"
        method = "?"

        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not request_line:
                return

            parts = request_line.decode("latin-1", errors="replace").strip().split(" ")
            if len(parts) < 2:
                await self._send_json(writer, 400, {"error": "malformed_request_line"})
                return

            method = parts[0].upper()
            path = parts[1].split("?", 1)[0]

            headers: dict[str, str] = {}
            while True:
                raw_header = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if raw_header in (b"\r\n", b"\n", b""):
                    break
                line = raw_header.decode("latin-1", errors="replace").strip()
                if ":" in line:
                    name, value = line.split(":", 1)
                    headers[name.strip().lower()] = value.strip()

            source = _sanitize_source(headers.get("x-vangogh-source"), default="shortcut")

            # Read-only browser display routes stay open behind the tailscale0 ufw rule.
            if method == "GET" and path in ("/", "/index.html"):
                if not _WEB_INDEX_PATH.is_file():
                    await self._send_json(writer, 404, {"error": "web_index_missing"})
                    return
                await self._send_html(writer, _WEB_INDEX_PATH.read_bytes())
                return

            if method == "GET" and path == "/events":
                await self._handle_sse(writer)
                return

            if method == "GET" and path == "/state":
                snapshot = _snapshot_state(self.state)
                await self._send_json(
                    writer,
                    200,
                    {"ok": True, "mode": self._current_mode(), "state": snapshot},
                )
                return

            # All mutating POST routes enforce HMAC X-VanGogh-Key when configured.
            if method == "POST" and self.api_key:
                provided_key = headers.get("x-vangogh-key", "")
                if not hmac.compare_digest(provided_key, self.api_key):
                    self._log(f"[API:{source}] 401 {method} {path} from {peer_host}")
                    await self._send_json(writer, 401, {"error": "unauthorized"})
                    return

            if method == "POST" and path == "/state":
                content_length_raw = headers.get("content-length", "0")
                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    await self._send_json(writer, 400, {"error": "invalid_content_length"})
                    return

                if content_length < 0 or content_length > _MAX_BODY_BYTES:
                    await self._send_json(writer, 413, {"error": "payload_too_large"})
                    return

                body = (
                    await asyncio.wait_for(reader.readexactly(content_length), timeout=5.0)
                    if content_length
                    else b"{}"
                )
                try:
                    payload = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    await self._send_json(writer, 400, {"error": "invalid_json"})
                    return

                if not isinstance(payload, dict):
                    await self._send_json(writer, 400, {"error": "json_object_required"})
                    return

                # Header-only source tracking: drop "source" from JSON if present.
                flag_patch: dict[str, Any] = {k: v for k, v in payload.items() if k != "source"}

                # Central registry in BoxState.apply_flags() handles allowlisting.
                changed = self.state.apply_flags(flag_patch)
                if hasattr(self.state, "last_api_source"):
                    self.state.last_api_source = source

                summary = (
                    ", ".join(f"{k}={'YES' if v else 'NO'}" for k, v in changed.items())
                    or "no-op"
                )
                self._log(f"[API:{source}] POST /state -> {summary}")

                if changed and self.on_flags_changed is not None:
                    self.on_flags_changed(changed)

                snapshot = _snapshot_state(self.state)
                await self._send_json(
                    writer,
                    200,
                    {
                        "ok": True,
                        "source": source,
                        "mode": self._current_mode(),
                        "changed": changed,
                        "state": snapshot,
                    },
                )
                return

            if method == "POST" and path == "/action/lock":
                if self.on_lock_action is None:
                    await self._send_json(writer, 404, {"error": "lock_action_unavailable"})
                    return
                if hasattr(self.state, "last_api_source"):
                    self.state.last_api_source = source
                self._log(f"[API:{source}] POST /action/lock")
                result = self.on_lock_action()
                if asyncio.iscoroutine(result):
                    ok = bool(await result)
                else:
                    ok = bool(result)
                status = 200 if ok else 409
                await self._send_json(
                    writer,
                    status,
                    {"ok": ok, "source": source, "action": "lock"},
                )
                return

            await self._send_json(writer, 404, {"error": "not_found"})

        except asyncio.IncompleteReadError:
            await self._send_json(writer, 400, {"error": "incomplete_body"})
        except asyncio.TimeoutError:
            await self._send_json(writer, 408, {"error": "request_timeout"})
        except Exception as exc:
            self._log(f"[API ERR] {method} {peer_host}: {exc}")
            try:
                await self._send_json(writer, 500, {"error": "internal_error"})
            except Exception:
                pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
