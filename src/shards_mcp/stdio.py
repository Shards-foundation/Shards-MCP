"""MCP stdio-to-HTTPS bridge for desktop and CLI agent runtimes.

The local process environment selects the gateway URL and a scoped token
or private token file. JSON-RPC messages cannot configure credentials.
All requests are sent to the existing authenticated gateway, avoiding
a second database writer or policy engine. Stdout is protocol-only.
"""
from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request

from .config import AgentTokenError, agent_token_from_environment
from .core import canonical
from .json_limits import enforce_json_depth
from .worker import AgentClient


def contains_credential(value, token: str) -> bool:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and token in item:
            return True
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def request_line(client: AgentClient, line: str) -> str | None:
    try:
        enforce_json_depth(line)
        payload = json.loads(line)
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            raise ValueError("invalid JSON-RPC request")
        if not isinstance(payload.get("method"), str):
            raise ValueError("missing JSON-RPC method")
    except (ValueError, json.JSONDecodeError, RecursionError):
        return canonical({"jsonrpc": "2.0", "id": None,
                          "error": {"code": -32700, "message": "Parse error"}})
    if contains_credential(payload, client.token):
        if "id" not in payload:
            return None
        request_id = payload["id"]
        if contains_credential(request_id, client.token):
            request_id = None
        # Reflect only a valid, serializable JSON-RPC ID.
        if request_id is not None and not isinstance(request_id, (str, int, float)):
            request_id = None
        try:
            canonical(request_id).encode("utf-8")
        except (ValueError, TypeError):
            request_id = None
        return canonical({"jsonrpc": "2.0", "id": request_id,
                          "error": {"code": -32600, "message": "Invalid JSON request"}})
    try:
        raw = canonical(payload).encode("utf-8")
    except (ValueError, RecursionError, TypeError):
        return canonical({"jsonrpc": "2.0", "id": payload.get("id"),
                          "error": {"code": -32600, "message": "Invalid JSON request"}})
    if len(raw) > 262144:
        return canonical({"jsonrpc": "2.0", "id": payload.get("id"),
                          "error": {"code": -32600, "message": "Request too large"}})
    req = Request(client.url + "/mcp", raw, headers={
        "Authorization": "Bearer " + client.token,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }, method="POST")
    try:
        with client.opener.open(req, timeout=20) as response:
            if response.status == 202:
                return None
            result = response.read(262145)
            if len(result) > 262144:
                raise RuntimeError("gateway response exceeds maximum size")
            decoded = json.loads(result)
            if contains_credential(decoded, client.token):
                raise RuntimeError("gateway response rejected")
            return result.decode("utf-8")
    except (HTTPError, URLError, RuntimeError, ValueError, OSError, RecursionError) as exc:
        # Do not forward gateway response bodies or credentials to stdout.
        if "id" not in payload:
            return None
        code = -32603
        if isinstance(exc, HTTPError) and exc.code in (400, 406):
            code = -32602
        return canonical({"jsonrpc": "2.0", "id": payload.get("id"),
                          "error": {"code": code, "message": "Gateway request failed"}})


def main() -> None:
    try:
        token = agent_token_from_environment()
    except AgentTokenError as exc:
        raise SystemExit(f"shards-mcp-stdio: {exc}") from None
    except (OSError, UnicodeError, RuntimeError):
        raise SystemExit("shards-mcp-stdio: cannot read agent token file") from None
    try:
        client = AgentClient(os.getenv("SHARDS_GATEWAY_URL", "http://127.0.0.1:8787"), token)
    except (ValueError, OSError, RuntimeError):
        raise SystemExit("shards-mcp-stdio: invalid gateway configuration") from None
    for line in sys.stdin:
        if not line.strip():
            continue
        response = request_line(client, line)
        if response is not None:
            sys.stdout.write(response + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
