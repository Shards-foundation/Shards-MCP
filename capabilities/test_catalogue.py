"""Offline catalogue validation. Run: python3 -m unittest discover -s capabilities -p 'test_*.py'."""
import copy
import json
import unittest
from pathlib import Path
from jsonschema import Draft202012Validator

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
    raw = path.read_bytes()
    if len(raw) > limit:
        raise ValueError("file too large")
    return json.loads(raw, object_pairs_hook=unique)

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
    if seen != set(schema["properties"]["capability_id"]["enum"]):
        raise ValueError("incomplete catalogue")

class CatalogueTest(unittest.TestCase):
    def setUp(self):
        self.schema = load(ROOT / "schema/capability-v1.schema.json", 65536)
        self.items = load(ROOT / "catalogue.json", 65536)
    def test_catalogue(self):
        Draft202012Validator.check_schema(self.schema)
        validate(self.items, self.schema)
    def test_denials(self):
        for key, value in [("required_scopes", ["*"]), ("required_scopes", ["agent:identity"]), ("credential", "synthetic"), ("automatic_execution", True), ("automatic_installation", True), ("qualification", {"state": "ADMITTED"}), ("lane", "C"), ("transport", "rest"), ("kernel_required", True)]:
            with self.subTest(key=key, value=value):
                items = copy.deepcopy(self.items)
                items[0][key] = value
                with self.assertRaises(Exception):
                    validate(items, self.schema)
    def test_duplicate_and_size(self):
        for items in [self.items + [self.items[0]], self.items + [{"x": "x"*4097}], self.items*100]:
            with self.assertRaises(Exception):
                validate(items, self.schema)
    def test_duplicate_json_keys(self):
        with self.assertRaises(ValueError):
            json.loads('{"a":1,"a":2}', object_pairs_hook=unique)
