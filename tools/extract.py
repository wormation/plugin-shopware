"""Reduce Shopware's Admin API schema to the facts the generator needs.

  python3 tools/extract.py adminapi.json          write spec/endpoints.json and spec/entities.json
  python3 tools/extract.py adminapi.json --diff   list endpoints that differ from the baseline

Download the schema from https://github.com/shopware/admin-api-reference.
The full file is several megabytes, so only the reduced baseline is committed.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

SPEC = Path(__file__).resolve().parents[1] / "spec"
METHODS = ("get", "post", "put", "patch", "delete")


def body(operation, schemas):
    content = operation.get("requestBody", {}).get("content", {})
    if not content:
        return None
    media, value = next(iter(content.items()))
    schema = value.get("schema", {})
    if "$ref" in schema:
        schema = schemas[schema["$ref"].split("/")[-1]]
    root = "object"
    if schema.get("type") == "array":
        root, schema = "array", schema.get("items", {})
    return {
        "media": media,
        "root": root,
        "keys": sorted(schema.get("properties", {})),
        "required": sorted(schema.get("required", [])),
    }


def endpoints(document):
    rows = []
    for path, item in document["paths"].items():
        for method, operation in item.items():
            if method not in METHODS:
                continue
            row = {
                "method": method.upper(),
                "path": path,
                "id": operation.get("operationId"),
                "query": [
                    [p["name"], bool(p.get("required"))]
                    for p in operation.get("parameters", [])
                    if p.get("in") == "query"
                ],
            }
            payload = body(operation, document["components"]["schemas"])
            if payload:
                row["body"] = payload
            if operation.get("deprecated"):
                row["deprecated"] = True
            if "Experimental" in operation.get("tags", []):
                row["experimental"] = True
            rows.append(row)
    return sorted(rows, key=lambda r: (r["path"], METHODS.index(r["method"].lower())))


def entities(document):
    schemas = document["components"]["schemas"]
    paths = document["paths"]
    result = {}
    for path in sorted(paths):
        slug = path[1:]
        if not re.fullmatch(r"[a-z0-9-]+", slug) or f"/search/{slug}" not in paths:
            continue
        name = "".join(part.capitalize() for part in slug.split("-"))
        schema = schemas[name]
        properties = schema.get("properties", {})
        required = []
        for key in schema.get("required", []):
            spec = properties.get(key, {})
            if key == "id" or key.endswith("VersionId") or key == "versionId" or spec.get("readOnly"):
                continue
            kind = spec.get("type")
            kind = next((k for k in kind if k != "null"), "string") if isinstance(kind, list) else kind
            required.append([key, kind or ("object" if "$ref" in spec else "string")])
        result[slug] = {"required": required, "fields": sorted(properties)}
    return result


def main():
    source = Path(sys.argv[1]).read_bytes()
    document = json.loads(source)
    rows = endpoints(document)
    if "--diff" in sys.argv:
        old = {(r["method"], r["path"]): r for r in json.loads((SPEC / "endpoints.json").read_text())["endpoints"]}
        new = {(r["method"], r["path"]): r for r in rows}
        for label, keys in (
            ("added", new.keys() - old.keys()),
            ("removed", old.keys() - new.keys()),
            ("changed", {k for k in new.keys() & old.keys() if new[k] != old[k]}),
        ):
            for method, path in sorted(keys, key=lambda k: (k[1], k[0])):
                print(label, method, path)
        return
    SPEC.mkdir(exist_ok=True)
    meta = {"version": document["info"]["version"], "sha256": hashlib.sha256(source).hexdigest()}
    lines = ",\n".join(json.dumps(r, separators=(",", ":")) for r in rows)
    (SPEC / "endpoints.json").write_text(
        json.dumps(meta)[:-1] + ', "endpoints": [\n' + lines + "\n]}\n"
    )
    lines = ",\n".join(
        json.dumps(k) + ":" + json.dumps(v, separators=(",", ":")) for k, v in entities(document).items()
    )
    (SPEC / "entities.json").write_text("{\n" + lines + "\n}\n")
    print(len(rows), "endpoints")


main()
