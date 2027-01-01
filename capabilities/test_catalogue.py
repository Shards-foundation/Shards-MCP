"""Offline catalogue validation. Run: python3 -m unittest discover -s capabilities -p 'test_*.py'."""
import json
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError

ROOT = Path(__file__).resolve().parent
SCOPES = frozenset(["agent:read","agent:heartbeat","message:send","message:read","task:create","task:read","task:claim","task:update","task:cancel","task:verify","checkpoint:write","audit:read","event:read","event:write"])


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def load(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("file too large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def validate(items, schema):
    if not isinstance(items, list) or not items:
        raise ValueError("expected nonempty catalogue")
    if len(json.dumps(items, ensure_ascii=False).encode()) > 65536:
        raise ValueError("catalogue too large")
    validator = Draft202012Validator(schema)
    seen = set()
    for item in items:
        if len(json.dumps(item, ensure_ascii=False).encode()) > 4096:
            raise ValueError("descriptor too large")
        validator.validate(item)
        if item["capability_id"] in seen:
            raise ValueError("duplicate capability")
        seen.add(item["capability_id"])
        if not set(item["required_scopes"]) <= SCOPES:
            raise ValueError("invalid scope")
    if len(seen) != 24 or seen != set(schema["properties"]["capability_id"]["enum"]):
        raise ValueError("incomplete catalogue")


class CatalogueTest(unittest.TestCase):
    def setUp(self):
        self.schema = load(ROOT / "schema/capability-v1.schema.json", 65536)
        self.items = load(ROOT / "catalogue.json", 65536)

    def test_catalogue(self):
        Draft202012Validator.check_schema(self.schema)
        validate(self.items, self.schema)
        ids = [item["capability_id"] for item in self.items]
        self.assertCountEqual(ids, self.schema["properties"]["capability_id"]["enum"])
        self.assertCountEqual(ids, [
            rule["if"]["properties"]["capability_id"]["const"] for rule in self.schema["allOf"]
        ])
        self.assertCountEqual(SCOPES, self.schema["properties"]["required_scopes"]["items"]["enum"])
        for item in self.items:
            self.assertEqual(item["qualification"], {"state": "HOLD"})
            self.assertIs(item["automatic_execution"], False)
            self.assertIs(item["automatic_installation"], False)

    def test_denials(self):
        graphify = next(item for item in self.items if item["capability_id"] == "graphify")
        validator = Draft202012Validator(self.schema)
        for key, value in [
            ("required_scopes", ["*"]), ("required_scopes", ["agent:identity"]),
            ("required_scopes", ["task:read", "task:read"]), ("credential", "synthetic"),
            ("automatic_execution", True), ("automatic_installation", True),
            ("qualification", {"state": "ADMITTED"}), ("lane", "C"),
            ("transport", "rest"), ("kernel_required", True),
        ]:
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValidationError):
                    validator.validate({**graphify, key: value})

    def test_duplicate_and_missing_capabilities(self):
        with self.assertRaisesRegex(ValueError, "duplicate capability"):
            validate(self.items + [self.items[0]], self.schema)
        missing = self.items[-1]["capability_id"]
        self.schema["properties"]["capability_id"]["enum"].remove(missing)
        with self.assertRaisesRegex(ValueError, "incomplete catalogue"):
            validate(self.items[:-1], self.schema)

    def test_serialized_byte_limits(self):
        with self.assertRaisesRegex(ValueError, "descriptor too large"):
            validate([{"x": "é" * 2048}], self.schema)
        with self.assertRaisesRegex(ValueError, "catalogue too large"):
            validate(self.items * 100, self.schema)

    def test_raw_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_bytes(b"[]" + b" " * 65534)
            self.assertEqual(load(path, 65536), [])
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "file too large"):
                load(path, 65536)
            path.write_bytes("[]".encode("utf-16"))
            with self.assertRaises(UnicodeDecodeError):
                load(path, 65536)
            path.write_bytes(b'{"qualification":{"state":"ADMITTED","state":"HOLD"}}')
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                load(path, 65536)
