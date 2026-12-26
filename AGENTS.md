# Shopware plugin

Rust WebAssembly plugin for the Shopware Admin API. Plan 453 in
[wormation/specs](https://github.com/wormation/specs) owns the scope.

## Layout

| Path | Content |
|---|---|
| `spec/` | Endpoints and required fields, extracted from the public OpenAPI file |
| `tools/extract.py` | Creates `spec/`. `--diff` shows what a new file changes |
| `tools/catalog.py` | **Edit this** for names, help texts, fields, pickers and operations |
| `tools/generate.py` | Creates everything below |
| `src/forms/`, `src/registry.rs`, `manifest.toml`, `fixtures/manifest.toml`, `operations.jsonl`, `OPERATIONS.md` | Generated. Never edit |
| `src/run.rs` | Requests, paging, prices, documents and files |
| `src/criteria.rs` | Filters, sorting and related records |
| `src/reply.rs` | Errors, removal of secrets, raw data |
| `src/tests.rs` | Checks every operation against `spec/` |
| `bench/` | Checks against a real shop |

## Rules

- `generate.py` stops if an endpoint of the schema has no operation and no reason.
- Keep field names and option values stable after the first release.
- Send every write once. After a lost answer, name the record to check.
- Remove secrets in `reply.rs` before anything reaches the output.
- An error names the problem and the next step.
- Never commit `bench/.state` or `bench/shop`.

## Checks

```sh
just check    # generated files, format, lints and tests
just build    # plugin.wasm
just live     # all operations against the test shop
```

To follow a new Shopware version, run `python3 tools/extract.py FILE --diff`,
extend `tools/catalog.py` and run `just generate`.
