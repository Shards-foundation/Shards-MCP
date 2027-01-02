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
from shards_mcp.config import agent_token_from_environment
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

    def error_echo(self, error):
        with patch.object(self.client.opener, "open", side_effect=error):
            output = request_line(self.client, self.line)
        assert_no_credential_leak(self, self.token, output)
        self.assertIn("error", json.loads(output))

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
        posthog, sentry = Mock(), Mock()
        posthog.capture("stdio_error", properties=fields)
        sentry.capture_event(fields)
        self.assertEqual(posthog.capture.call_count, 1)
        self.assertEqual(sentry.capture_event.call_count, 1)
        assert_no_credential_leak(self, self.token, fields,
                                  posthog.mock_calls, sentry.mock_calls)
