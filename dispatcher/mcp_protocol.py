"""Zero-dependency MCP (Model Context Protocol) JSON-RPC 2.0 stdio server with MCP Apps (SEP-1865) support."""

from __future__ import annotations

import concurrent.futures
import json
import sys
import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable


SUPPORTED_PROTOCOL_VERSION = "2024-11-05"
_SUPPORTED_PROTOCOL_VERSIONS = (SUPPORTED_PROTOCOL_VERSION,)
_STDERR_LOCK = threading.Lock()


def _read_frame(stream: Any, length: int, *, text_stream: bool) -> bytes:
    """Read exactly length UTF-8 bytes, including across short pipe reads."""
    data = bytearray()
    while len(data) < length:
        # A text-only host has no buffer. Count one code point at a time there.
        chunk = stream.read(1 if text_stream else min(length - len(data), 65536))
        if not chunk:
            raise EOFError("Incomplete Content-Length payload")
        data.extend(chunk.encode("utf-8") if text_stream else chunk)
    if len(data) != length:
        raise ValueError("Content-Length splits a UTF-8 character")
    return bytes(data)


@dataclass
class ToolResult:
    """Explicit tool response carrying both model-readable text and structuredContent for MCP Apps."""

    text: str
    structured_content: dict[str, Any] | None = None
    is_error: bool = False


@dataclass
class ToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]
    title: str | None = None
    meta: dict[str, Any] | None = None


@dataclass
class ResourceDef:
    uri: str
    name: str
    mime_type: str
    handler: Callable[[], str]
    description: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class StdioMCPServer:
    """Minimal, spec-compliant MCP server over stdin/stdout (newline-delimited JSON)."""

    def __init__(self, name: str, version: str = "1.0.0", max_workers: int = 32) -> None:
        self.name = name
        self.version = version
        self.max_workers = max(2, int(max_workers))
        self._tools: dict[str, ToolDef] = {}
        self._resources: dict[str, ResourceDef] = {}
        self._write_lock = threading.Lock()

    def register_tool(
        self,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        handler: Callable[[dict[str, Any]], Any],
        title: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self._tools[name] = ToolDef(
            name=name,
            description=description,
            input_schema=input_schema,
            handler=handler,
            title=title,
            meta=meta,
        )

    def register_resource(
        self,
        uri: str,
        name: str,
        mime_type: str,
        handler: Callable[[], str],
        description: str = "",
        meta: dict[str, Any] | None = None,
    ) -> None:
        self._resources[uri] = ResourceDef(
            uri=uri,
            name=name,
            mime_type=mime_type,
            handler=handler,
            description=description,
            meta=dict(meta or {}),
        )

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC message and return a response dict (or None for notifications)."""
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # Notifications have no id and expect no response.
        if req_id is None:
            return None

        try:
            if method == "initialize":
                client_version = params.get("protocolVersion")
                # Fall back to our latest supported version, as recommended by MCP.
                protocol_version = SUPPORTED_PROTOCOL_VERSION
                if client_version in _SUPPORTED_PROTOCOL_VERSIONS:
                    protocol_version = client_version
                capabilities: dict[str, Any] = {
                    "tools": {"listChanged": False},
                }
                if self._resources:
                    capabilities["resources"] = {"listChanged": False}
                return self._ok(
                    req_id,
                    {
                        "protocolVersion": protocol_version,
                        "capabilities": capabilities,
                        "serverInfo": {
                            "name": self.name,
                            "version": self.version,
                        },
                    },
                )

            if method == "ping":
                return self._ok(req_id, {})

            if method == "tools/list":
                tools_payload = []
                for t in self._tools.values():
                    entry: dict[str, Any] = {
                        "name": t.name,
                        "description": t.description,
                        "inputSchema": t.input_schema,
                    }
                    if t.title:
                        entry["title"] = t.title
                    if t.meta:
                        entry["_meta"] = t.meta
                    tools_payload.append(entry)
                return self._ok(req_id, {"tools": tools_payload})

            if method == "tools/call":
                tool_name = params.get("name")
                arguments = params.get("arguments") or {}
                if tool_name not in self._tools:
                    return self._error(req_id, -32602, f"Unknown tool: {tool_name}")
                tool = self._tools[tool_name]
                try:
                    result = tool.handler(arguments)
                    if isinstance(result, ToolResult):
                        payload: dict[str, Any] = {
                            "content": [{"type": "text", "text": result.text}],
                            "isError": result.is_error,
                        }
                        if result.structured_content is not None:
                            payload["structuredContent"] = result.structured_content
                        return self._ok(req_id, payload)

                    text = (
                        result
                        if isinstance(result, str)
                        else json.dumps(result, ensure_ascii=False, indent=2)
                    )
                    payload = {
                        "content": [{"type": "text", "text": text}],
                        "isError": False,
                    }
                    if isinstance(result, dict):
                        payload["structuredContent"] = result
                    return self._ok(req_id, payload)
                except Exception as exc:  # noqa: BLE001
                    err_payload = {
                        "error": str(exc),
                        "type": type(exc).__name__,
                    }
                    return self._ok(
                        req_id,
                        {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(err_payload, ensure_ascii=False, indent=2),
                                }
                            ],
                            "isError": True,
                        },
                    )

            if method == "resources/list":
                resources_payload = []
                for r in self._resources.values():
                    entry = {
                        "uri": r.uri,
                        "name": r.name,
                        "mimeType": r.mime_type,
                    }
                    if r.description:
                        entry["description"] = r.description
                    if r.meta:
                        entry["_meta"] = r.meta
                    resources_payload.append(entry)
                return self._ok(req_id, {"resources": resources_payload})

            if method == "resources/read":
                uri = params.get("uri")
                if uri not in self._resources:
                    return self._error(req_id, -32602, f"Unknown resource: {uri}")
                res = self._resources[uri]
                text = res.handler()
                item: dict[str, Any] = {
                    "uri": res.uri,
                    "mimeType": res.mime_type,
                    "text": text,
                }
                if res.meta:
                    item["_meta"] = res.meta
                return self._ok(req_id, {"contents": [item]})

            if method == "prompts/list":
                return self._ok(req_id, {"prompts": []})

            return self._error(req_id, -32601, f"Method not found: {method}")

        except Exception as exc:  # noqa: BLE001
            self._log(f"Unhandled error in {method}: {exc}\n{traceback.format_exc()}")
            return self._error(req_id, -32603, f"Internal error: {exc}")

    def _write_response(self, resp: dict[str, Any], use_content_length: bool) -> None:
        encoded = json.dumps(resp, ensure_ascii=False)
        with self._write_lock:
            if use_content_length:
                byte_len = len(encoded.encode("utf-8"))
                sys.stdout.write(f"Content-Length: {byte_len}\r\n\r\n{encoded}")
            else:
                sys.stdout.write(encoded + "\n")
            sys.stdout.flush()

    def _dispatch_and_write(self, msg: dict[str, Any], use_content_length: bool) -> None:
        resp = self.handle_message(msg)
        if resp is not None:
            self._write_response(resp, use_content_length)

    def run_stdio(self) -> None:
        """Main loop reading JSON-RPC messages from stdin and dispatching requests concurrently."""
        if sys.stdin is not None and hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")

        self._log(f"[{self.name} v{self.version}] MCP stdio server started.")

        # Use one buffer for headers, framed bodies and newline-delimited messages.
        # Mixing TextIOWrapper.readline with buffer.read loses prefetched bytes.
        stream = getattr(sys.stdin, "buffer", sys.stdin)
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="mcp-rpc",
        ) as pool:
            while True:
                raw_line = stream.readline()
                if not raw_line:
                    break
                text_stream = isinstance(raw_line, str)
                line = (raw_line.encode("utf-8") if text_stream else raw_line).strip()
                if not line:
                    continue

                if line.lower().startswith(b"content-length:"):
                    try:
                        length = int(line.split(b":", 1)[1].strip())
                    except ValueError:
                        continue
                    if length < 0:
                        continue
                    while True:
                        hdr = stream.readline()
                        if not hdr or not hdr.strip():
                            break
                    try:
                        payload = _read_frame(stream, length, text_stream=text_stream)
                    except (EOFError, ValueError) as exc:
                        self._log(str(exc))
                        continue
                    use_content_length = True
                else:
                    payload = line
                    use_content_length = False

                try:
                    msg = json.loads(payload.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    self._log(f"Invalid JSON received: {exc}")
                    continue

                if not isinstance(msg, dict):
                    continue

                # Notifications expect no response.
                if msg.get("id") is None:
                    continue

                # Keep initialize synchronous so handshake completes before subsequent RPCs.
                if msg.get("method") == "initialize":
                    self._dispatch_and_write(msg, use_content_length)
                else:
                    pool.submit(self._dispatch_and_write, msg, use_content_length)

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }

    @staticmethod
    def _log(message: str) -> None:
        with _STDERR_LOCK:
            if sys.stderr is not None:
                sys.stderr.write(message + "\n")
                sys.stderr.flush()
