"""MCP stdio-to-HTTPS bridge for desktop and CLI agent runtimes.

The local process environment selects the gateway URL and a scoped token
or private token file. JSON-RPC messages cannot configure credentials.
All requests are sent to the existing authenticated gateway, avoiding
a second database writer or policy engine. Stdout is protocol-only.

Gateway responses are untrusted input: they are parsed strictly, screened
for the configured credential and re-serialised. Raw response bytes are
never forwarded, because a decoder can drop duplicate members and
non-finite constants that the byte stream still contains.
"""
from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request

from .config import AgentTokenError, agent_token_from_environment
from .core import canonical
from .json_limits import enforce_json_depth, strict_json_loads
from .worker import AgentClient

MAX_MESSAGE = 262144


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


def _safe_id(payload: dict, token: str):
    """Return a JSON-RPC id that is serialisable and never echoes a credential."""
    if "id" not in payload:
        return None
    request_id = payload["id"]
    if contains_credential(request_id, token):
        return None
    # bool subclasses int but is not a valid JSON-RPC identifier.
    if type(request_id) not in (str, int, float):
        return None
    try:
        canonical(request_id).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        return None
    return request_id


def _error(request_id, code: int, message: str) -> str:
    return canonical({"jsonrpc": "2.0", "id": request_id,
                      "error": {"code": code, "message": message}})


def _reject(payload: dict, token: str, code: int, message: str) -> str | None:
    if "id" not in payload:
        # JSON-RPC notifications never receive a response.
        return None
    return _error(_safe_id(payload, token), code, message)


def _validated_response(result: bytes, token: str) -> str:
    """Parse, screen and re-serialise a gateway body; never echo raw bytes."""
    if len(result) > MAX_MESSAGE:
        raise RuntimeError("gateway response exceeds maximum size")
    text = result.decode("utf-8")
    decoded = strict_json_loads(text)
    if not isinstance(decoded, dict) or decoded.get("jsonrpc") != "2.0":
        raise RuntimeError("gateway returned an invalid JSON-RPC response")
    if contains_credential(decoded, token) or token in text:
        raise RuntimeError("gateway response rejected")
    return canonical(decoded)


def request_line(client: AgentClient, line: str) -> str | None:
    try:
        enforce_json_depth(line)
        payload = json.loads(line)
    except (ValueError, RecursionError):
        return _error(None, -32700, "Parse error")
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _error(None, -32700, "Parse error")
    if not isinstance(payload.get("method"), str):
        return _reject(payload, client.token, -32600, "Invalid JSON request")
    # Screen the credential before any path that could echo the payload.
    if contains_credential(payload, client.token):
        return _reject(payload, client.token, -32600, "Invalid JSON request")
    try:
        raw = canonical(payload).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        return _reject(payload, client.token, -32600, "Invalid JSON request")
    try:
        # Duplicate properties are lost by the decoder above; the gateway
        # rejects them too, so the bridge must not forward an ambiguous body.
        strict_json_loads(line)
    except (ValueError, RecursionError):
        return _reject(payload, client.token, -32600, "Invalid JSON request")
    if len(raw) > MAX_MESSAGE:
        return _reject(payload, client.token, -32600, "Request too large")
    req = Request(client.url + "/mcp", raw, headers={
        "Authorization": "Bearer " + client.token,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }, method="POST")
    try:
        with client.opener.open(req, timeout=20) as response:
            status = getattr(response, "status", None)
            if status == 202:
                return None
            if status != 200:
                raise RuntimeError("gateway returned an unexpected status")
            result = response.read(MAX_MESSAGE + 1)
        if not isinstance(result, (bytes, bytearray)):
            raise RuntimeError("gateway returned a non-bytes body")
        return _validated_response(bytes(result), client.token)
    except Exception as exc:  # noqa: BLE001 - containment, never reported verbatim
        # Never forward gateway bodies, exception text or credentials. This
        # includes http.client.HTTPException (for example a malformed status
        # line from a proxy) and malformed response objects.
        if "id" not in payload:
            return None
        code = -32603
        if isinstance(exc, HTTPError) and exc.code in (400, 406):
            code = -32602
        return _error(_safe_id(payload, client.token), code, "Gateway request failed")


def _containment_response(line: str, token: str) -> str | None:
    """Last-resort reply for an unexpected internal failure; never raises."""
    try:
        payload = strict_json_loads(line)
        if not isinstance(payload, dict) or "id" not in payload:
            return None
        return _error(_safe_id(payload, token), -32603, "Gateway request failed")
    except BaseException:  # noqa: BLE001 - containment must never propagate
        return None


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
        try:
            response = request_line(client, line)
        except Exception:  # noqa: BLE001 - a transport fault must not end the bridge
            response = _containment_response(line, client.token)
        if response is not None:
            sys.stdout.write(response + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
