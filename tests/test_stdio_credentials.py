"""Configuration errors must be reported before the bridge processes stdin."""
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest


class StdioCredentialTests(unittest.TestCase):
    def test_invalid_sources_exit_without_protocol_output(self):
        with tempfile.TemporaryDirectory() as directory:
            token = secrets.token_urlsafe(48)
            path = Path(directory) / "agent.token"
            path.touch(mode=0o600)
            path.write_bytes(b"\xff")
            for direct, source, expected in [
                (token, path, "only one agent-token source"),
                ("", path, "cannot read agent token file"),
                ("", path.with_suffix(".missing"), "cannot read agent token file"),
            ]:
                with self.subTest(expected=expected, source=source.name):
                    env = {**os.environ, "SHARDS_AGENT_TOKEN": direct,
                           "SHARDS_AGENT_TOKEN_FILE": str(source)}
                    process = subprocess.run(
                        [sys.executable, "-m", "shards_mcp.stdio"], env=env, input="",
                        capture_output=True, text=True, timeout=5,
                    )
                    self.assertNotEqual(process.returncode, 0)
                    self.assertEqual(process.stdout, "")
                    self.assertIn(expected, process.stderr)
                    self.assertNotIn(token, process.stderr)
                    self.assertNotIn(str(source), process.stderr)


from unittest.mock import patch, MagicMock
from urllib.error import HTTPError, URLError
import json
from shards_mcp.config import AgentTokenError, agent_token_from_environment
from shards_mcp.stdio import request_line
from shards_mcp.worker import AgentClient


def assert_no_credential_leak(test, token, *outputs):
    test.assertTrue(all(token not in str(output) for output in outputs),
                    "credential leak detected")


class CredentialCanaries(unittest.TestCase):
    def setUp(self):
        self.token = "smcp_" + secrets.token_urlsafe(32)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "token"
        self.path.touch(mode=0o600)
        self.path.write_text(self.token)
        self.client = AgentClient("http://127.0.0.1:1", self.token)
        self.line = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

    def load(self, direct="", path=""):
        with patch.dict(os.environ, {"SHARDS_AGENT_TOKEN": direct,
                                    "SHARDS_AGENT_TOKEN_FILE": str(path)}):
            return agent_token_from_environment()

    def reject(self, direct="", path=""):
        with self.assertRaises((ValueError, OSError)) as caught:
            self.load(direct, path)
        assert_no_credential_leak(self, self.token, caught.exception)

    def test_cred_01_env_oversize(self):
        self.reject(self.token * 100)

    def test_cred_02_whitespace(self):
        for char in ("\n", "\t", " ", "\r", "\x7f"):
            self.reject(self.token + char + self.token)
            self.path.write_text(self.token + char + self.token)
            self.reject(path=self.path)

    def test_cred_03_non_ascii(self):
        self.reject(self.token + "é")
        self.path.write_bytes(b"\xff")
        self.reject(path=self.path)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink")
    def test_cred_04_symlink(self):
        link = self.path.with_suffix(".link")
        link.symlink_to(self.path)
        self.reject(path=link)

    @unittest.skipUnless(os.name == "posix", "POSIX modes")
    def test_cred_05_permissions(self):
        for mode in (0o644, 0o660, 0o777):
            self.path.chmod(mode)
            self.reject(path=self.path)

    def test_cred_06_conflict(self):
        self.reject(self.token, self.path)

    def error_echo(self, error, code=None):
        with patch.object(self.client.opener, "open", side_effect=error) as opened:
            output = request_line(self.client, self.line)
        opened.assert_called_once()
        assert_no_credential_leak(self, self.token, output)
        payload = json.loads(output)
        self.assertIn("error", payload)
        self.assertEqual(payload["id"], 1)
        if code is not None:
            self.assertEqual(payload["error"]["code"], code)

    def test_cred_07_http_401(self):
        self.error_echo(HTTPError(self.client.url, 401, self.token, {}, None))

    def test_cred_08_http_403(self):
        self.error_echo(HTTPError(self.client.url, 403, self.token, {}, None))

    def test_cred_09_http_500(self):
        self.error_echo(HTTPError(self.client.url, 500, self.token, {}, None))

    def test_cred_10_exception(self):
        self.error_echo(RuntimeError(self.token))

    def test_cred_11_connection(self):
        self.error_echo(URLError("Authorization: Bearer " + self.token))

    @unittest.skipUnless(os.name == "posix", "POSIX nofollow")
    def test_cred_12_replacement(self):
        original = os.open
        target = self.path.with_suffix(".target")
        target.write_text(self.token)
        def swap(path, flags):
            self.path.unlink()
            self.path.symlink_to(target)
            return original(path, flags)
        with patch("shards_mcp.config.os.open", side_effect=swap):
            self.reject(path=self.path)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unavailable")
    def test_cred_13_fifo(self):
        fifo = self.path.with_suffix(".fifo")
        os.mkfifo(fifo, 0o600)
        self.reject(path=fifo)

    def test_cred_14_success_echo(self):
        for value in ({self.token: "key"}, {"nested": [self.token]}):
            response = MagicMock()
            response.status = 200
            response.read.return_value = json.dumps({"jsonrpc":"2.0","id":1,
                                                     "result":value}).encode()
            with patch.object(self.client.opener, "open") as opened:
                opened.return_value.__enter__.return_value = response
                output = request_line(self.client, self.line)
            opened.assert_called_once()
            assert_no_credential_leak(self, self.token, output)
            self.assertIn("error", json.loads(output))

    def test_positive_private_file_and_python_grammar(self):
        plain = secrets.token_urlsafe(48)
        self.path.write_text(plain + "\n")
        self.assertTrue(self.load(path=self.path) == plain, "private file rejected")
        self.assertTrue(self.load(direct=plain) == plain, "Python token rejected")

    def test_file_accepts_exactly_one_line_terminator(self):
        from shards_mcp.doctor import read_agent_token
        for ending in (b"", b"\n", b"\r\n"):
            with self.subTest(ending=ending):
                self.path.write_bytes(self.token.encode("ascii") + ending)
                self.assertTrue(self.load(path=self.path) == self.token)
                with patch.dict(os.environ, {"SHARDS_AGENT_TOKEN": "",
                                             "SHARDS_AGENT_TOKEN_FILE": ""}):
                    self.assertTrue(read_agent_token(str(self.path)) == self.token)
        for ending in (b"\r", b"\n\n", b"\r\n\r\n", b" \r\n"):
            self.path.write_bytes(self.token.encode("ascii") + ending)
            self.reject(path=self.path)
        for ending in ("\n", "\r\n"):
            self.reject(direct=self.token + ending)

    def test_credential_guard_precedes_early_error_paths(self):
        for params in ({"padding": "x" * 262144}, {"bad": float("nan")}):
            with self.subTest(case="oversize" if "padding" in params else "nonfinite"):
                payload = {"jsonrpc": "2.0", "method": "tools/list",
                           "id": self.token, "params": params}
                with patch.object(self.client.opener, "open") as opened:
                    output = request_line(self.client, json.dumps(payload))
                opened.assert_not_called()
                assert_no_credential_leak(self, self.token, output)
                response = json.loads(output)
                self.assertIsNone(response["id"])
                self.assertEqual(response["error"]["code"], -32600)
                payload["id"] = 7
                with patch.object(self.client.opener, "open") as opened:
                    response = json.loads(request_line(self.client, json.dumps(payload)))
                opened.assert_not_called()
                self.assertEqual(response["id"], 7)
                self.assertEqual(response["error"]["code"], -32600)
                self.assertEqual(response["error"]["message"],
                                 "Request too large" if "padding" in params else "Invalid JSON request")

    def test_credential_guard_preserves_safe_id_and_suppresses_notification(self):
        payload = {"jsonrpc": "2.0", "method": "tools/list",
                   "id": 7, "params": {"value": self.token}}
        with patch.object(self.client.opener, "open") as opened:
            output = request_line(self.client, json.dumps(payload))
            assert_no_credential_leak(self, self.token, output)
            self.assertEqual(json.loads(output)["id"], 7)
            del payload["id"]
            self.assertIsNone(request_line(self.client, json.dumps(payload)))
        opened.assert_not_called()

    def test_stdio_error_export_boundary(self):
        # No PostHog/Sentry exporter is installed in the stdlib bridge.
        # Model a downstream collector of its actual protocol and log outputs.
        import contextlib
        import io
        import logging
        from unittest.mock import Mock
        stdout, stderr = io.StringIO(), io.StringIO()
        records = []
        class Capture(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))
        handler = Capture()
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                with patch.object(self.client.opener, "open",
                                  side_effect=RuntimeError(self.token)):
                    output = request_line(self.client, self.line)
        finally:
            root.removeHandler(handler)
        payload = json.loads(output)
        self.assertEqual(payload["error"]["code"], -32603)
        fields = {"protocol": payload, "stdout": stdout.getvalue(),
                  "stderr": stderr.getvalue(), "logs": records}
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(records, [])
        assert_no_credential_leak(self, self.token, fields)
        # A collector that exports exactly these fields must receive no credential.
        posthog, sentry = Mock(), Mock()
        posthog.capture("stdio_error", properties=fields)
        sentry.capture_event(fields)
        assert_no_credential_leak(self, self.token, posthog.mock_calls, sentry.mock_calls)


class StrictResponseBoundary(unittest.TestCase):
    """AC01: gateway responses are untrusted and are never forwarded raw."""

    def setUp(self):
        self.token = "smcp_" + secrets.token_urlsafe(32)
        self.client = AgentClient("http://127.0.0.1:1", self.token)
        self.line = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

    def respond(self, body, status=200):
        response = MagicMock()
        response.status = status
        response.read.return_value = body.encode() if isinstance(body, str) else body
        with patch.object(self.client.opener, "open") as opened:
            opened.return_value.__enter__.return_value = response
            output = request_line(self.client, self.line)
        opened.assert_called_once()
        assert_no_credential_leak(self, self.token, output)
        return output

    def assert_rejected(self, body, status=200):
        output = self.respond(body, status)
        payload = json.loads(output)
        self.assertIn("error", payload)
        self.assertEqual(payload["id"], 1)
        self.assertEqual(payload["error"]["code"], -32603)

    def test_sec_01_duplicate_property_cannot_hide_credential(self):
        for body in (
            '{"jsonrpc":"2.0","id":1,"result":{"a":"%s","a":"ok"}}',
            '{"jsonrpc":"2.0","id":1,"result":{"a":"ok","a":"%s"}}',
            '{"jsonrpc":"2.0","id":1,"result":{"%s":1,"a":2}}',
        ):
            with self.subTest(body=body):
                self.assert_rejected(body % self.token)

    def test_sec_02_escaped_and_nested_credentials_rejected(self):
        escaped = "\\u0073" + self.token[1:]
        for body in (
            '{"jsonrpc":"2.0","id":1,"result":"%s"}' % escaped,
            '{"jsonrpc":"2.0","id":1,"result":{"deep":[{"key":"%s"}]}}' % self.token,
            '{"jsonrpc":"2.0","id":1,"result":{"%s":"name"}}' % self.token,
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"v": self.token}}),
        ):
            with self.subTest(body=body):
                self.assert_rejected(body)

    def test_sec_03_malformed_and_nonfinite_responses_rejected(self):
        for body in (
            '{"jsonrpc":"2.0","id":1,"result":{"v":NaN}}',
            '{"jsonrpc":"2.0","id":1,"result":{"v":Infinity}}',
            '{"jsonrpc":"2.0","id":1,"result":',
            '[{"jsonrpc":"2.0","id":1,"result":{}}]',
            '"jsonrpc"',
            b'\xff\xfe',
            '{"id":1,"result":{}}',
            # Ambiguity alone is rejected: no credential is involved here.
            '{"jsonrpc":"2.0","id":1,"result":{"a":1,"a":2}}',
            '{"jsonrpc":"2.0","id":1,"jsonrpc":"2.0","result":{}}',
        ):
            with self.subTest(body=body):
                self.assert_rejected(body)

    def test_sec_04_clean_response_is_reserialised_not_forwarded(self):
        body = ('{"id":1,"jsonrpc":"2.0","result":{"b":2,"a":1},"extra":"x"}')
        output = self.respond(body)
        self.assertEqual(json.loads(output), {"id": 1, "jsonrpc": "2.0",
                                              "result": {"a": 1, "b": 2}, "extra": "x"})
        self.assertNotEqual(output, body, "raw gateway bytes must not be forwarded")

    def test_sec_05_notification_and_status_semantics(self):
        self.assertIsNone(self.respond('{"jsonrpc":"2.0","id":1,"result":{}}', 202))
        self.assert_rejected('{"jsonrpc":"2.0","id":1,"result":{}}', 204)
        notification = '{"jsonrpc":"2.0","method":"notifications/initialized"}'
        response = MagicMock()
        response.status = 200
        response.read.return_value = b"not json"
        with patch.object(self.client.opener, "open") as opened:
            opened.return_value.__enter__.return_value = response
            self.assertIsNone(request_line(self.client, notification))


class TransportContainment(unittest.TestCase):
    """AC03: transport faults must not end the bridge or leak credentials."""

    def setUp(self):
        self.token = "smcp_" + secrets.token_urlsafe(32)
        self.client = AgentClient("http://127.0.0.1:1", self.token)
        self.line = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

    def test_sec_06_http_exception_contained(self):
        from http.client import (BadStatusLine, IncompleteRead, LineTooLong,
                                 RemoteDisconnected)
        for error in (BadStatusLine(self.token), RemoteDisconnected(self.token),
                      LineTooLong(self.token), IncompleteRead(b"x"),
                      ValueError(self.token), AttributeError(self.token),
                      TypeError(self.token), KeyError(self.token)):
            with self.subTest(error=type(error).__name__):
                with patch.object(self.client.opener, "open", side_effect=error) as opened:
                    output = request_line(self.client, self.line)
                opened.assert_called_once()
                assert_no_credential_leak(self, self.token, output)
                payload = json.loads(output)
                self.assertEqual(payload["error"]["code"], -32603)
                self.assertEqual(payload["id"], 1)

    def test_sec_07_malformed_response_object_contained(self):
        for response in (MagicMock(spec=["read"]),
                         MagicMock(spec=["status"]),
                         MagicMock(spec=["status", "read"])):
            with self.subTest(attrs=str(sorted(response.__dict__.get("_mock_children", {})))):
                with patch.object(self.client.opener, "open") as opened:
                    opened.return_value.__enter__.return_value = response
                    output = request_line(self.client, self.line)
                assert_no_credential_leak(self, self.token, output)
                self.assertEqual(json.loads(output)["error"]["code"], -32603)

    def test_sec_08_notification_fault_is_silent_and_containment_never_raises(self):
        from shards_mcp.stdio import _containment_response
        notification = '{"jsonrpc":"2.0","method":"notifications/initialized"}'
        with patch.object(self.client.opener, "open",
                          side_effect=RuntimeError(self.token)):
            self.assertIsNone(request_line(self.client, notification))
        self.assertIsNone(_containment_response(notification, self.token))
        self.assertIsNone(_containment_response("not json", self.token))
        self.assertIsNone(_containment_response("[]", self.token))
        contained = _containment_response(
            '{"jsonrpc":"2.0","id":"%s","method":"x"}' % self.token, self.token)
        self.assertIsNone(json.loads(contained)["id"])
        assert_no_credential_leak(self, self.token, contained)

    def test_sec_09_bridge_survives_transport_fault_in_main_loop(self):
        import io
        from shards_mcp import stdio
        requests = "".join(
            '{"jsonrpc":"2.0","id":%d,"method":"tools/list"}\n' % index
            for index in range(1, 4))
        stdout = io.StringIO()
        with patch.object(stdio.sys, "stdin", io.StringIO(requests)), \
                patch.object(stdio.sys, "stdout", stdout), \
                patch.object(stdio, "agent_token_from_environment",
                             return_value=self.token), \
                patch.object(AgentClient, "opener", create=True), \
                patch("urllib.request.OpenerDirector.open",
                      side_effect=__import__("http.client", fromlist=["BadStatusLine"])
                      .BadStatusLine(self.token)):
            stdio.main()
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual([line["id"] for line in lines], [1, 2, 3])
        assert_no_credential_leak(self, self.token, stdout.getvalue())
        for line in lines:
            self.assertEqual(line["error"]["code"], -32603)


class BootstrapSeparation(unittest.TestCase):
    """AC02: a client must never present the gateway bootstrap credential."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.admin = "adm_" + secrets.token_urlsafe(40)
        self.admin_file = self.directory / "admin.token"
        self.admin_file.touch(mode=0o600)
        self.admin_file.write_text(self.admin + "\n")
        self.agent_file = self.directory / "agent.token"
        self.agent_file.touch(mode=0o600)
        self.agent_file.write_text("smcp_" + secrets.token_urlsafe(40) + "\n")

    def env(self, **values):
        base = {"SHARDS_ADMIN_TOKEN": "", "SHARDS_ADMIN_TOKEN_FILE": "",
                "SHARDS_AGENT_TOKEN": "", "SHARDS_AGENT_TOKEN_FILE": ""}
        base.update(values)
        return patch.dict(os.environ, base)

    def test_sec_10_admin_file_cannot_be_the_agent_file(self):
        with self.env(SHARDS_ADMIN_TOKEN_FILE=str(self.admin_file),
                      SHARDS_AGENT_TOKEN_FILE=str(self.admin_file)):
            with self.assertRaises(AgentTokenError) as caught:
                agent_token_from_environment()
        assert_no_credential_leak(self, self.admin, caught.exception)
        # A hard link or relative path resolves to the same credential file.
        link = self.directory / "agent-link"
        link.symlink_to(self.admin_file)
        with self.env(SHARDS_ADMIN_TOKEN_FILE=str(self.admin_file),
                      SHARDS_AGENT_TOKEN_FILE=str(link)):
            with self.assertRaises(AgentTokenError):
                agent_token_from_environment()

    def test_sec_11_agent_token_must_not_equal_a_bootstrap_secret(self):
        self.agent_file.write_text(self.admin + "\n")
        with self.env(SHARDS_ADMIN_TOKEN_FILE=str(self.admin_file),
                      SHARDS_AGENT_TOKEN_FILE=str(self.agent_file)):
            with self.assertRaises(AgentTokenError) as caught:
                agent_token_from_environment()
        assert_no_credential_leak(self, self.admin, caught.exception)
        with self.env(SHARDS_ADMIN_TOKEN=self.admin):
            with self.assertRaises(AgentTokenError):
                agent_token_from_environment()
            with self.assertRaises(ValueError):
                AgentClient("http://127.0.0.1:1", self.admin)
        with self.env(SHARDS_ADMIN_TOKEN_FILE=str(self.admin_file)):
            with self.assertRaises(ValueError):
                AgentClient("http://127.0.0.1:1", self.admin)

    def test_sec_12_scoped_token_still_accepted(self):
        with self.env(SHARDS_ADMIN_TOKEN_FILE=str(self.admin_file),
                      SHARDS_AGENT_TOKEN_FILE=str(self.agent_file)):
            token = agent_token_from_environment()
        self.assertTrue(token.startswith("smcp_"))
        AgentClient("http://127.0.0.1:1", token)


class CredentialFileBoundary(unittest.TestCase):
    """AC04: unsupported credential-file platforms fail closed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "token"
        self.path.touch(mode=0o600)
        self.path.write_text("smcp_" + secrets.token_urlsafe(40) + "\n")

    def env(self):
        return patch.dict(os.environ, {"SHARDS_ADMIN_TOKEN": "",
                                       "SHARDS_ADMIN_TOKEN_FILE": "",
                                       "SHARDS_AGENT_TOKEN": "",
                                       "SHARDS_AGENT_TOKEN_FILE": ""})

    def test_sec_13_platforms_without_atomic_nofollow_fail_closed(self):
        import shards_mcp.config as config
        for attr, value in (("_NO_FOLLOW", 0), ("_CREDENTIAL_FILE_PLATFORMS", frozenset())):
            with self.subTest(attribute=attr):
                with self.env(), patch.object(config, attr, value):
                    with self.assertRaises(AgentTokenError):
                        agent_token_from_environment(str(self.path))
                    with patch.dict(os.environ, {"SHARDS_ADMIN_TOKEN_FILE": str(self.path)}):
                        with self.assertRaises(ValueError):
                            config.admin_token_from_environment()

    def test_sec_14_foreign_owned_credential_file_rejected(self):
        import shards_mcp.config as config
        with self.env(), patch.object(config.os, "geteuid",
                                      return_value=os.geteuid() + 1):
            with self.assertRaises(AgentTokenError) as caught:
                agent_token_from_environment(str(self.path))
        self.assertIn("owned by the current user", str(caught.exception))


class SourceAmbiguity(unittest.TestCase):
    """AC05: explicit and inherited selectors must not be silently merged."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.first = self.directory / "first.token"
        self.first.touch(mode=0o600)
        self.first.write_text("smcp_" + secrets.token_urlsafe(40) + "\n")
        self.second = self.directory / "second.token"
        self.second.touch(mode=0o600)
        self.second.write_text("smcp_" + secrets.token_urlsafe(40) + "\n")

    def test_sec_15_two_file_selectors_rejected(self):
        with patch.dict(os.environ, {"SHARDS_ADMIN_TOKEN": "",
                                     "SHARDS_ADMIN_TOKEN_FILE": "",
                                     "SHARDS_AGENT_TOKEN": "",
                                     "SHARDS_AGENT_TOKEN_FILE": str(self.first)}):
            with self.assertRaises(AgentTokenError) as caught:
                agent_token_from_environment(str(self.second))
        self.assertIn("only one agent-token source", str(caught.exception))
        with patch.dict(os.environ, {"SHARDS_AGENT_TOKEN_FILE": ""}):
            self.assertTrue(agent_token_from_environment(str(self.second)).startswith("smcp_"))

    def test_sec_16_invalid_identifiers_never_echo(self):
        token = "smcp_" + secrets.token_urlsafe(32)
        client = AgentClient("http://127.0.0.1:1", token)
        for request_id, expected in ((True, None), (False, None), (None, None),
                                     ([], None), ({"a": 1}, None), (7, 7), ("r-1", "r-1")):
            with self.subTest(identifier=request_id):
                line = json.dumps({"jsonrpc": "2.0", "id": request_id,
                                   "method": "tools/list",
                                   "params": {"v": token}})
                with patch.object(client.opener, "open") as opened:
                    output = request_line(client, line)
                opened.assert_not_called()
                payload = json.loads(output)
                self.assertEqual(payload["error"]["code"], -32600)
                self.assertEqual(payload["id"], expected)
                assert_no_credential_leak(self, token, output)

    def test_sec_17_oversized_request_with_credential_id_never_echoes(self):
        token = "smcp_" + secrets.token_urlsafe(32)
        client = AgentClient("http://127.0.0.1:1", token)
        for params in ({"padding": "x" * 262144}, {"v": token}):
            with self.subTest(case="oversize" if "padding" in params else "credential"):
                line = json.dumps({"jsonrpc": "2.0", "id": token,
                                   "method": "tools/list", "params": params})
                with patch.object(client.opener, "open") as opened:
                    output = request_line(client, line)
                opened.assert_not_called()
                assert_no_credential_leak(self, token, output)
                self.assertIsNone(json.loads(output)["id"])
