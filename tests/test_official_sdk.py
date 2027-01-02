import secrets
"""Official MCP Python SDK v2 interoperability smoke test.

Runtime intentionally stays stdlib-only; CI installs the official SDK to prove
an independent MCP client can negotiate, discover and invoke tools over HTTP.
"""
import asyncio
import json
from http.server import ThreadingHTTPServer
import os
import shutil
import subprocess
import sysconfig
import tempfile
import threading
import unittest

try:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False

from shards_mcp.core import Gateway
from shards_mcp.server import make_handler


@unittest.skipUnless(SDK_AVAILABLE, "official MCP SDK integration extra not installed")
class OfficialSdkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.token = secrets.token_urlsafe(48)
        self.gateway = Gateway(os.path.join(self.tmp.name, "db.sqlite"), self.token)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.gateway, set()))
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        self.tmp.cleanup()

    def test_stdio_with_registered_token_file(self):
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        # Resolve installed entry points even when the venv is not activated.
        scripts = sysconfig.get_path("scripts")
        admin = shutil.which("shards-mcp-admin", path=scripts)
        bridge = shutil.which("shards-mcp-stdio", path=scripts)
        self.assertIsNotNone(admin)
        self.assertIsNotNone(bridge)
        token_file = os.path.join(self.tmp.name, "ide.token")
        env = {**os.environ, "SHARDS_ADMIN_TOKEN": self.token,
               "SHARDS_DB": os.path.join(self.tmp.name, "db.sqlite")}
        env.pop("SHARDS_ADMIN_TOKEN_FILE", None)
        enrolled = subprocess.run(
            [admin, "register", "--name", "ide", "--provider", "sdk",
             "--scope", "agent:read", "--token-file", token_file],
            env=env, cwd=self.tmp.name, capture_output=True, text=True, check=True, timeout=10,
        )
        agent_id = json.loads(enrolled.stdout)["agent_id"]
        server = StdioServerParameters(
            command=bridge, cwd=self.tmp.name,
            env={"SHARDS_GATEWAY_URL": f"http://127.0.0.1:{self.server.server_port}",
                 "SHARDS_AGENT_TOKEN_FILE": token_file},
        )

        async def run():
            async with stdio_client(server) as streams, ClientSession(*streams) as client:
                handshake = await client.initialize()
                self.assertEqual(handshake.protocol_version, "2025-11-25")
                names = {tool.name for tool in (await client.list_tools()).tools}
                self.assertIn("agent_identity", names)
                self.assertNotIn("system_status", names)
                result = await client.call_tool("agent_identity", {})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content["agent_id"], agent_id)
                self.assertEqual(result.structured_content["scopes"], ["agent:read"])

        asyncio.run(asyncio.wait_for(run(), timeout=20))

    def test_stdio_sdk_error_canary(self):
        from shards_mcp.stdio import request_line
        from shards_mcp.worker import AgentClient
        from unittest.mock import patch
        token = "smcp_" + secrets.token_urlsafe(32)
        client = AgentClient("http://127.0.0.1:1", token)
        with patch.object(client.opener, "open", side_effect=RuntimeError(token)):
            result = request_line(client, '{"jsonrpc":"2.0","id":1,"method":"tools/list"}')
        self.assertTrue(token not in result, "credential leak detected")
        self.assertIn("error", json.loads(result))


    def test_stdio_official_sdk_exception_boundary(self):
        """Real SDK session and subprocess; only the upstream opener is mocked."""
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from pathlib import Path
        import sys
        from unittest.mock import Mock
        from test_stdio_credentials import assert_no_credential_leak

        token = "smcp_" + secrets.token_urlsafe(32)
        script = (
            "import os\n"
            "from unittest.mock import patch\n"
            "from shards_mcp.worker import AgentClient\n"
            "from shards_mcp.stdio import main\n"
            "original = AgentClient.__init__\n"
            "def init(self, *args, **kwargs):\n"
            "    original(self, *args, **kwargs)\n"
            "    self.opener.open = lambda *a, **k: fail()\n"
            "def fail():\n"
            "    raise RuntimeError(os.environ['SHARDS_AGENT_TOKEN'])\n"
            "with patch.object(AgentClient, '__init__', init):\n"
            "    main()\n"
        )
        server = StdioServerParameters(
            command=sys.executable, args=["-c", script], cwd=self.tmp.name,
            env={"SHARDS_GATEWAY_URL": "http://127.0.0.1:1",
                 "SHARDS_AGENT_TOKEN": token, "SHARDS_AGENT_TOKEN_FILE": ""},
        )
        stderr_path = Path(self.tmp.name) / "sdk-stderr"
        observed = []
        async def run(errlog):
            async with stdio_client(server, errlog=errlog) as streams:
                async with ClientSession(*streams) as client:
                    try:
                        await client.initialize()
                    except Exception as exc:
                        observed.append(str(exc))
                        self.assertIn("Gateway request failed", str(exc))
                    else:
                        self.fail("mock upstream failure did not reach SDK")
        with stderr_path.open("w+") as errlog:
            asyncio.run(asyncio.wait_for(run(errlog), timeout=20))
            errlog.seek(0)
            observed.append(errlog.read())
        assert_no_credential_leak(self, token, *observed)

    def test_official_client_handshake_tools_and_call(self):
        async def run():
            url = "http://127.0.0.1:%s/mcp" % self.server.server_port
            async with httpx2.AsyncClient(headers={
                "Authorization": "Bearer " + self.token
            }, timeout=httpx2.Timeout(10, read=20)) as http_client:
                transport = streamable_http_client(url, http_client=http_client)
                async with Client(transport) as client:
                    names = {tool.name for tool in (await client.list_tools()).tools}
                    self.assertIn("system_status", names)
                    result = await client.call_tool("system_status", {})
                    self.assertFalse(result.is_error)
                    self.assertEqual(result.structured_content["agents"], 0)
        asyncio.run(run())

    def test_official_modern_client_discovers_and_invokes_tools(self):
        """2026-07-28 SDK protocol auto-selection, no legacy initialize."""
        async def run():
            url = "http://127.0.0.1:%s/mcp" % self.server.server_port
            async with httpx2.AsyncClient(headers={
                "Authorization": "Bearer " + self.token,
            }, timeout=httpx2.Timeout(10, read=20)) as http_client:
                transport = streamable_http_client(url, http_client=http_client)
                async with Client(transport, mode="auto") as client:
                    self.assertEqual(client.protocol_version, "2026-07-28")
                    self.assertEqual(client.server_info.name, "shards-mcp")
                    names = {tool.name for tool in (await client.list_tools()).tools}
                    self.assertIn("system_status", names)
                    response = await client.call_tool("system_status", {})
                    self.assertFalse(response.is_error)
                    self.assertEqual(response.structured_content["agents"], 0)
        asyncio.run(run())

    def test_official_modern_client_enforces_scoped_agent_visibility(self):
        """SDK-negotiated modern tool calls enforce registered scope boundaries."""
        root = self.gateway.authenticate(self.token)
        enrolled = self.gateway.register(
            root, "modern-scoped", "sdk-test", [], ["agent:read"],
        )

        async def run():
            url = "http://127.0.0.1:%s/mcp" % self.server.server_port
            async with httpx2.AsyncClient(headers={
                "Authorization": "Bearer " + enrolled["token"],
            }, timeout=httpx2.Timeout(10, read=20)) as http_client:
                transport = streamable_http_client(url, http_client=http_client)
                async with Client(transport, mode="auto") as client:
                    self.assertEqual(client.protocol_version, "2026-07-28")
                    tools = {tool.name for tool in (await client.list_tools()).tools}
                    self.assertIn("agent_identity", tools)
                    self.assertIn("agent_list", tools)
                    self.assertNotIn("system_status", tools)
                    self.assertNotIn("task_create", tools)
                    identity = await client.call_tool("agent_identity", {})
                    self.assertFalse(identity.is_error)
                    self.assertEqual(identity.structured_content["agent_id"],
                                     enrolled["agent_id"])
                    self.assertEqual(identity.structured_content["scopes"], ["agent:read"])
                    self.assertNotIn(enrolled["token"],
                                     str(identity.structured_content))
                    blocked = await client.call_tool("system_status", {})
                    self.assertTrue(blocked.is_error)
        asyncio.run(run())

    def test_official_client_with_signed_oauth_jwt_least_privilege(self):
        """Real SDK over HTTP + RSA JWT resource-server authentication together.

        This uses a locally generated key and an injected test key resolver;
        it does not pretend to test an external provider's login/PKCE flow.
        """
        from datetime import datetime, timedelta, timezone
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        from shards_mcp.oauth import OAuthResourceServer

        issuer = "https://issuer.example.test"
        resource = "https://shards.example.test/mcp"
        subject = "official-sdk-oauth-subject"
        admin = self.gateway.authenticate(self.token)
        enrolled = self.gateway.register(
            admin, "sdk-oauth-agent", "tests", ["read-only"],
            ["agent:read"], oauth_subject=subject,
        )
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = private.public_key()
        oauth = OAuthResourceServer(
            self.gateway, issuer, resource, issuer + "/jwks.json",
            key_resolver=lambda kid: public if kid == "sdk-interop-key" else None,
        )
        now = datetime.now(timezone.utc)
        token = jwt.encode({
            "iss": issuer,
            "sub": subject,
            "aud": resource,
            "iat": now,
            "exp": now + timedelta(minutes=10),
            # Attempted excessive JWT scope is deliberately intersected with
            # the agent's actual enrolment, never granting task creation or *.
            "scope": "agent:read task:create *",
        }, private, algorithm="RS256", headers={"kid": "sdk-interop-key"})
        protected = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(self.gateway, set(), oauth=oauth),
        )
        protected_thread = threading.Thread(
            target=protected.serve_forever, daemon=True
        )
        protected_thread.start()
        try:
            async def run():
                url = "http://127.0.0.1:%s/mcp" % protected.server_port
                async with httpx2.AsyncClient(
                    headers={"Authorization": "Bearer " + token},
                    timeout=httpx2.Timeout(10, read=20),
                ) as http_client:
                    transport = streamable_http_client(url, http_client=http_client)
                    async with Client(transport) as client:
                        names = {tool.name for tool in (await client.list_tools()).tools}
                        self.assertIn("agent_identity", names)
                        self.assertIn("agent_list", names)
                        self.assertNotIn("system_status", names)
                        self.assertNotIn("task_create", names)
                        report = await client.call_tool("agent_identity", {})
                        self.assertFalse(report.is_error)
                        identity = report.structured_content
                        self.assertEqual(identity["agent_id"], enrolled["agent_id"])
                        self.assertEqual(identity["role"], "agent")
                        self.assertEqual(identity["scopes"], ["agent:read"])
                        self.assertNotIn(token, str(identity))
                        denied = await client.call_tool("system_status", {})
                        self.assertTrue(denied.is_error)
            asyncio.run(run())
        finally:
            protected.shutdown()
            protected.server_close()
            protected_thread.join(timeout=5)
            self.assertFalse(protected_thread.is_alive())


if __name__ == "__main__":
    unittest.main()
