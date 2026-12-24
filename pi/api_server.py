import asyncio
from collections.abc import Callable
import json
from typing import Any

from state import ALLOWED_FLAGS, BoxState

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnApiLog = Callable[[str], None]


class StateApiServer:
    def __init__(
        self,
        state: BoxState,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnApiLog | None = None,
        api_key: str | None = None,
        max_body_bytes: int = 16_384,
    ) -> None:
        self.state = state
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log
        self.api_key = api_key
        self.max_body_bytes = max_body_bytes
        self._server: asyncio.AbstractServer | None = None

    async def start(self, host: str = "0.0.0.0", port: int = 8787) -> None:
        self._server = await asyncio.start_server(self._handle_client, host=host, port=port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _log(self, message: str) -> None:
        if self.on_log is not None:
            self.on_log(message)

    def _authorized(self, headers: dict[str, str]) -> bool:
        if not self.api_key:
            return True
        return headers.get("x-vangogh-key") == self.api_key

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            request_line = raw_line.decode("utf-8", errors="replace").strip()
            if not request_line:
                return

            parts = request_line.split(" ")
            method = parts[0].upper()
            path = (parts[1] if len(parts) > 1 else "/").split("?", 1)[0]

            headers: dict[str, str] = {}
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                decoded = line.decode("utf-8", errors="replace")
                if decoded in ("\r\n", "\n", ""):
                    break
                if ":" in decoded:
                    key, value = decoded.split(":", 1)
                    headers[key.strip().lower()] = value.strip()

            if not self._authorized(headers):
                self._send_json(writer, 401, {"error": "unauthorized"})
                return

            content_length = int(headers.get("content-length", "0") or "0")
            if content_length < 0 or content_length > self.max_body_bytes:
                self._send_json(writer, 413, {"error": "payload too large"})
                return

            body = (
                await asyncio.wait_for(reader.readexactly(content_length), timeout=5.0)
                if content_length > 0
                else b""
            )

            if method == "GET" and path == "/state":
                self._send_json(writer, 200, {"ok": True, "state": self.state.to_dict()})
                return

            if method == "POST" and path == "/state":
                payload = self._parse_json_object(body)
                if payload is None:
                    self._send_json(writer, 400, {"error": "expected JSON object"})
                    return

                unknown = sorted(k for k in payload if k not in ALLOWED_FLAGS)
                non_bool = sorted(
                    k for k, v in payload.items() if k in ALLOWED_FLAGS and not isinstance(v, bool)
                )
                if unknown or non_bool:
                    self._send_json(
                        writer,
                        400,
                        {
                            "error": "invalid flags",
                            "unknown_flags": unknown,
                            "non_boolean_flags": non_bool,
                        },
                    )
                    return

                changed = self.state.apply_flags(payload)
                if changed:
                    summary = ", ".join(f"{k}={'YES' if v else 'NO'}" for k, v in changed.items())
                    self._log(f"[API] {summary}")
                    if self.on_flags_changed is not None:
                        self.on_flags_changed(changed)

                self._send_json(
                    writer,
                    200,
                    {"ok": True, "changed": changed, "state": self.state.to_dict()},
                )
                return

            self._send_json(writer, 404, {"error": "not found"})
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            self._send_json(writer, 400, {"error": str(exc)})
        except asyncio.TimeoutError:
            self._send_json(writer, 408, {"error": "request timeout"})
        except Exception as exc:
            self._log(f"[API ERR] {exc}")
            self._send_json(writer, 500, {"error": "internal error"})
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    def _parse_json_object(body: bytes) -> dict[str, Any] | None:
        if not body:
            return {}
        parsed = json.loads(body.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None

    @staticmethod
    def _send_json(
        writer: asyncio.StreamWriter, status_code: int, payload: dict[str, Any]
    ) -> None:
        reason = {
            200: "OK",
            400: "Bad Request",
            401: "Unauthorized",
            404: "Not Found",
            408: "Request Timeout",
            413: "Payload Too Large",
            500: "Internal Server Error",
        }.get(status_code, "OK")
        body = json.dumps(payload).encode("utf-8")
        header = (
            f"HTTP/1.1 {status_code} {reason}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("utf-8")
        writer.write(header + body)


async def start_state_server(
    host: str,
    port: int,
    state: BoxState,
    on_flags_changed: OnFlagsChanged | None = None,
    on_log: OnApiLog | None = None,
    api_key: str | None = None,
) -> StateApiServer:
    server = StateApiServer(
        state=state,
        on_flags_changed=on_flags_changed,
        on_log=on_log,
        api_key=api_key,
    )
    await server.start(host=host, port=port)
    return server
