# Static capability catalogue (CAP-001A)

Descriptive metadata only. No installation, execution, enrollment, provider credentials, endpoints or authority. All entries HOLD. Transport labels are proposed, not qualified; unresolved providers require identity reconciliation. Python scopes are coordination scopes, not provider permissions. No Edge integration in this candidate.

Validate offline with Python and jsonschema 4.x: `python3 -m unittest discover -s capabilities -p 'test_*.py'`. The validator enforces UTF-8 byte limits (4 KiB per canonical descriptor, 64 KiB raw catalogue); JSON Schema alone cannot enforce serialized byte limits. Do not publish unvalidated files.
