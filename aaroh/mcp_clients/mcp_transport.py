"""MCP SDK client wrappers with tool allowlists, timeouts, and redacted telemetry."""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from aaroh.safety import redact_secrets


def _extract_result_payload(result: Any) -> dict[str, Any]:
    if getattr(result, "is_error", False):
        texts = [getattr(c, "text", "") for c in (getattr(result, "content", None) or [])]
        raise RuntimeError(redact_secrets(" ".join(t for t in texts if t) or "MCP tool returned error"))
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
                return {"result": parsed}
            except ValueError:
                return {"text": text}
    return {}


async def call_stdio_mcp_tool(
    *,
    command: str,
    args: list[str],
    env: dict[str, str] | None = None,
    tool_name: str,
    arguments: dict[str, Any],
    allowed_tools: set[str],
    timeout_seconds: float = 20.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Invoke a single tool on a stdio MCP server with allowlist validation & trace metadata."""
    if tool_name not in allowed_tools:
        raise PermissionError(f"Tool '{tool_name}' is outside the approved allowlist: {sorted(allowed_tools)}")
    merged_env = {**os.environ, **(env or {})}
    params = StdioServerParameters(command=command, args=args, env=merged_env)
    t0 = time.monotonic()
    trace_id = f"mcp-{uuid.uuid4().hex[:12]}"
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            listed = await session.list_tools()
            available = {t.name for t in listed.tools}
            if tool_name not in available:
                raise RuntimeError(f"MCP server did not advertise allowed tool '{tool_name}'. Available: {sorted(available)}")
            res = await session.call_tool(tool_name, arguments, read_timeout_seconds=timeout_seconds)
            payload = _extract_result_payload(res)
            duration_ms = int((time.monotonic() - t0) * 1000)
            server_info = getattr(init, "server_info", None)
            trace = {
                "transport": "stdio",
                "server_name": getattr(server_info, "name", "unknown"),
                "server_version": getattr(server_info, "version", "unknown"),
                "protocol_version": getattr(init, "protocol_version", "unknown"),
                "tools_discovered": sorted(available),
                "tool_name": tool_name,
                "duration_ms": duration_ms,
                "trace_id": trace_id,
            }
            return payload, trace


async def call_stdio_mcp_batch(
    *,
    command: str,
    args: list[str],
    env: dict[str, str] | None = None,
    calls: list[tuple[str, dict[str, Any]]],
    allowed_tools: set[str],
    timeout_seconds: float = 20.0,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Open one stdio MCP session and execute multiple allowlisted tool calls sequentially."""
    for tool_name, _ in calls:
        if tool_name not in allowed_tools:
            raise PermissionError(f"Tool '{tool_name}' is outside the approved allowlist.")
    merged_env = {**os.environ, **(env or {})}
    params = StdioServerParameters(command=command, args=args, env=merged_env)
    outputs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            listed = await session.list_tools()
            available = {t.name for t in listed.tools}
            server_info = getattr(init, "server_info", None)
            for tool_name, arguments in calls:
                if tool_name not in available:
                    raise RuntimeError(f"Tool '{tool_name}' not offered by {getattr(server_info, 'name', 'server')}.")
                t0 = time.monotonic()
                trace_id = f"mcp-{uuid.uuid4().hex[:12]}"
                res = await session.call_tool(tool_name, arguments, read_timeout_seconds=timeout_seconds)
                payload = _extract_result_payload(res)
                outputs.append(
                    (
                        payload,
                        {
                            "transport": "stdio",
                            "server_name": getattr(server_info, "name", "unknown"),
                            "server_version": getattr(server_info, "version", "unknown"),
                            "protocol_version": getattr(init, "protocol_version", "unknown"),
                            "tools_discovered": sorted(available),
                            "tool_name": tool_name,
                            "duration_ms": int((time.monotonic() - t0) * 1000),
                            "trace_id": trace_id,
                        },
                    )
                )
    return outputs


async def call_http_mcp_tool(
    *,
    url: str,
    headers: dict[str, str] | None = None,
    tool_name: str,
    arguments: dict[str, Any],
    allowed_tools: set[str],
    timeout_seconds: float = 20.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Invoke a single tool on a Streamable HTTP MCP server with capability check."""
    if tool_name not in allowed_tools:
        raise PermissionError(f"Tool '{tool_name}' is outside the approved allowlist: {sorted(allowed_tools)}")
    t0 = time.monotonic()
    trace_id = f"mcp-{uuid.uuid4().hex[:12]}"
    http_client = create_mcp_http_client(headers=headers)
    async with http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                init = await session.initialize()
                listed = await session.list_tools()
                available = {t.name for t in listed.tools}
                if tool_name not in available:
                    raise RuntimeError(f"Remote MCP server did not expose '{tool_name}'. Available: {sorted(available)}")
                res = await session.call_tool(tool_name, arguments, read_timeout_seconds=timeout_seconds)
                payload = _extract_result_payload(res)
                server_info = getattr(init, "server_info", None)
                trace = {
                    "transport": "streamable_http",
                    "server_name": getattr(server_info, "name", "unknown"),
                    "server_version": getattr(server_info, "version", "unknown"),
                    "protocol_version": getattr(init, "protocol_version", "unknown"),
                    "tools_discovered": sorted(available),
                    "tool_name": tool_name,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                    "trace_id": trace_id,
                }
                return payload, trace
