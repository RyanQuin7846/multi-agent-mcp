"""Zero-dependency MCP (Model Context Protocol) JSON-RPC 2.0 stdio server with MCP Apps (SEP-1865) support."""

from __future__ import annotations

import json
import sys
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable


SUPPORTED_PROTOCOL_VERSION = "2024-11-05"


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

    def __init__(self, name: str, version: str = "1.0.0") -> None:
        self.name = name
        self.version = version
        self._tools: dict[str, ToolDef] = {}
        self._resources: dict[str, ResourceDef] = {}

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
                client_version = params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSION
                capabilities: dict[str, Any] = {
                    "tools": {"listChanged": False},
                }
                if self._resources:
                    capabilities["resources"] = {"listChanged": False}
                return self._ok(
                    req_id,
                    {
                        "protocolVersion": client_version,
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

    def run_stdio(self) -> None:
        """Main loop reading JSON-RPC messages from stdin and writing responses to stdout."""
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")

        self._log(f"[{self.name} v{self.version}] MCP stdio server started.")

        while True:
            raw_line = sys.stdin.readline()
            if not raw_line:
                break
            line = raw_line.strip()
            if not line:
                continue

            if line.lower().startswith("content-length:"):
                try:
                    length = int(line.split(":", 1)[1].strip())
                except ValueError:
                    continue
                while True:
                    hdr = sys.stdin.readline()
                    if not hdr or hdr.strip() == "":
                        break
                payload_text = sys.stdin.read(length)
                use_content_length = True
            else:
                payload_text = line
                use_content_length = False

            try:
                msg = json.loads(payload_text)
            except json.JSONDecodeError as exc:
                self._log(f"Invalid JSON received: {exc}")
                continue

            if not isinstance(msg, dict):
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                encoded = json.dumps(resp, ensure_ascii=False)
                if use_content_length:
                    byte_len = len(encoded.encode("utf-8"))
                    sys.stdout.write(f"Content-Length: {byte_len}\r\n\r\n{encoded}")
                else:
                    sys.stdout.write(encoded + "\n")
                sys.stdout.flush()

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
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
