# Static capability catalogue (CAP-001A)

All 24 entries are descriptive metadata and remain on HOLD. They grant no installation, execution, enrollment, provider credentials, endpoints or authority. Transport labels are proposals. Unresolved providers require identity reconciliation. Python scopes describe internal coordination only. This catalogue has no Edge integration.

## Offline qualification

Run from the repository root with Python 3.11+ and jsonschema 4.x already installed.

```sh
git rev-parse HEAD
python3 -I -m unittest discover -s capabilities -p 'test_*.py' -v
```

The validator enforces UTF-8 byte limits of 4 KiB per serialized descriptor and 64 KiB per raw catalogue. JSON Schema alone cannot enforce these limits. Do not publish unvalidated files.

The [qualification workflow](../.github/workflows/cap-001a-qualification.yml) checks out the PR head and records the base and candidate SHAs and file hashes. It requires the base to be a distinct ancestor and rejects changes outside the four catalogue files and the workflow itself. Manual runs compare the selected candidate against `origin/main`. The runner must provide jsonschema 4.x to the isolated Python interpreter. A missing dependency stops qualification.

Historical evidence remains specific to its original checkout. [Run 52884040581](https://github.com/Shards-foundation/Shards-MCP/actions/runs/52884040581) ran four tests against `6946a2f11c2279a67a650af6ed365999ddccf44a` using the workflow at `3e33bf920b5ab0d695518efb97f655a29885148d`.
