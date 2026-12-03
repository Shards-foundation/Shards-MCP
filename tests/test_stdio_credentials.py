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
