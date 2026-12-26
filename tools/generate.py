"""Generate node forms, routes, the manifests and the operation list.

  python3 tools/generate.py           write all generated files
  python3 tools/generate.py --check   fail if a generated file is out of date

Inputs: spec/*.json (from extract.py) and catalog.py (hand-written).
"""

import json
import re
import sys
from pathlib import Path

import catalog as c

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "spec/endpoints.json").read_text())
ENTITIES = json.loads((ROOT / "spec/entities.json").read_text())
VERSION = re.search(r'^version = "(.+)"', (ROOT / "Cargo.toml").read_text(), re.M)[1]
READS = ["getMany", "aggregate"]
CRUD = {
    "getMany": ("Get many", ["list", "find", "filter"]),
    "get": ("Get one", ["read"]),
    "search": ("Search with JSON", ["criteria", "query"]),
    "aggregate": ("Calculate", ["aggregate", "count", "sum", "average"]),
    "create": ("Create", ["add", "new"]),
    "update": ("Update", ["change", "edit", "patch"]),
    "delete": ("Delete", ["remove"]),
}
SAMPLES = {"integer": 1, "number": 1.5, "boolean": True, "array": [], "object": {}}
LIMIT = 32 * 1024
files = {}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def title(entity):
    return c.NAMES.get(entity) or entity.replace("-", " ").capitalize()


def plural(name):
    if name.endswith("address"):
        return name + "es"
    if name.endswith(("s", "history", "analytics")):
        return name
    if " by " in name:
        head, tail = name.split(" by ")
        return plural(head) + " by " + tail
    if name == "Email header and footer":
        return "Email headers and footers"
    if name == "State or region":
        return "States and regions"
    if name == "Media":
        return "Media files"
    return name[:-1] + "ies" if name.endswith("y") and name[-2] not in "aeiou" else name + "s"


def conversion(name):
    return c.FIELDS[name][2]


def literal(name):
    _, kind, conv, *_ = c.FIELDS[name]
    return kind == "select" or conv in ("raw", "raw_json")


def triple(key, name):
    if name == "recordId" or name == "newId":
        return [key, name, "id", False]
    return [key, name, conversion(name), literal(name)]


def lookup(entity, target=None, when=None, narrow=False, value="/id"):
    names = c.LOOKUPS[entity].split()
    snake = entity.replace("-", "_")
    query = {f"includes[{snake}][{i}]": {"value": n} for i, n in enumerate(names)}
    if value != "/id" and value.split("/")[-1] not in names:
        query[f"includes[{snake}][{len(names)}]"] = {"value": value.split("/")[-1]}
    # Labels can be missing, for example the name of a product variant.
    query["sort"] = {"value": c.LOOKUP_SORT.get(entity, names[0] if names[0] != "createdAt" else "-createdAt")}
    if narrow:
        query["filter[orderId]"] = {"field": "orderId", "optional": True}
    # 6.7 answers lookups with JSON:API attributes, 6.8 is prepared for plain JSON.
    result = {"path": f"/{entity}", "items": "/data", "label": [f"/attributes/{names[0]}", f"/{names[0]}"], "value": value,
        "page": {"param": "page", "size": "limit"}, "query": query}
    if len(names) > 1:
        result["detail"] = f"/attributes/{names[1]}"
    if entity not in c.NO_TERM:
        result["search"] = "term"
    if target:
        result |= {"target": target, "connection": "connection", "when": when}
    return result


class Form:
    def __init__(self, kind):
        self.kind = kind
        self.fields = []
        self.names = {}
        self.lookups = {}

    def add(self, name, label, kind, when=None, **options):
        if name in self.names:
            # The same input for another operation: show it for both.
            known = self.names[name].get("showIf")
            if known and when:
                # Actions exist on one resource only, so the lists can be joined.
                if known.keys() == when.keys() and "resource" in when and not {*known["operation"], *when["operation"]} & CRUD.keys():
                    known["resource"] += [r for r in when["resource"] if r not in known["resource"]]
                    when = {**when, "resource": known["resource"]}
                if known.keys() != when.keys() or ("resource" in known and known["resource"] != when["resource"]):
                    raise SystemExit(f"{self.kind}.{name}: conflicting conditions {known} {when}")
                known["operation"] += [o for o in when["operation"] if o not in known["operation"]]
            return self.names[name]
        field = {"name": name, "label": label, "type": kind}
        if kind in ("string", "text", "code", "keyValue") and not options.pop("static", False):
            field["expression"] = True
        if kind in ("select", "boolean"):
            field["runtimeExpression"] = False
        if kind == "boolean":
            field["widget"] = "checkbox"
            field["default"] = False
        field |= {k: v for k, v in options.items() if v not in (None, "")}
        if when:
            field["showIf"] = {k: list(v) for k, v in when.items()}
        self.names[name] = field
        self.fields.append(field)
        return field

    def known(self, name, when, required=False):
        """A field from the catalog."""
        if name == "newId":
            return self.add("newId", "New record ID", "string", when, description="Leave empty to generate one." if self.kind != "upload" else "Leave empty to let Shopware choose one.",
                placeholder="32 hexadecimal characters")
        label, kind, conv, help_text, placeholder, source = c.FIELDS[name]
        options = {"description": help_text, "placeholder": placeholder}
        if kind == "select":
            if conv == "bool":
                choices = c.BOOL
                options["default"] = ""
            else:
                choices = c.SELECTS[name]
                options["default"] = c.DEFAULTS[name]
            options["options"] = [{"value": v, "label": text} for v, text in choices]
        if kind == "code" and conv == "json":
            options["jsonTemplate"] = True
        if conv in ("raw", "raw_json"):
            options["static"] = True
        if kind == "keyValue":
            options["templateKeyValues"] = True
        if required:
            options["required"] = True
        field = self.add(name, label, kind, when, **options)
        if source and name not in self.lookups:
            entity, _, attribute = source.partition(":")
            self.lookups[name] = lookup(entity, value=f"/attributes/{attribute}" if attribute else "/id")
        return field


def options(entries):
    return [{k: v for k, v in entry.items() if v} for entry in entries]


def build(kind):
    crud = kind in c.KINDS
    heading, description, *rest = (c.KINDS if crud else c.PLAIN)[kind]
    entities = rest[0].split() if crud else []
    actions = [a for a in c.ACTIONS if a["kind"] == kind]
    form = Form(kind)
    routes = {"labels": {}, "actions": {}, "entities": {}}
    resources = [{"value": e, "label": plural(title(e)), "aliases": c.ALIASES.get(e)} for e in entities]
    for action in actions:
        name = action["resource"]
        if name and name not in [r["value"] for r in resources]:
            resources.append({"value": name, "label": c.RESOURCES[name]})
    if resources:
        form.add("resource", "Resource", "select", required=True, searchable=True, options=options(resources))
    names = [r["value"] for r in resources]
    choices = [{"value": k, "label": v[0], "aliases": v[1], "parents": entities} for k, v in CRUD.items()] if crud else []
    experimental = {(r["method"], r["path"]) for r in SPEC["endpoints"] if r.get("experimental")}
    deprecated = {(r["method"], r["path"]) for r in SPEC["endpoints"] if r.get("deprecated")}
    for action in actions:
        key = (action["method"], action["path"])
        mark = " (deprecated)" if key in deprecated else " (experimental)" if key in experimental else ""
        if action["op"] in c.SESSIONS:
            mark += f" ({c.SESSIONS[action['op']]})"
        choices.append({"value": action["op"], "label": action["label"] + mark, "parents": [action["resource"]] if action["resource"] else None})
    field = form.add("operation", "Operation", "select", required=True, searchable=True, options=options(choices))
    if resources:
        field["dependsOn"] = "resource"
    notes = {a["op"]: a["note"] for a in actions if a["note"]}

    # The record comes first, then everything that is specific to an operation.
    by_record = [a["op"] for a in actions if "recordId" in [*a["params"].values(), *a["body"].values()]]
    if crud:
        narrow = [e for e in entities if e in c.NARROW]
        if narrow:
            form.add("orderId", "Order", "string", {"resource": narrow, "operation": ["get", "update", "delete", *by_record]},
                description="Optional. Shortens the list below to the records of this order.")
            form.lookups["orderId"] = lookup("order")
        form.add("recordId", "Record", "string", {"operation": ["get", "update", "delete", *by_record]}, required=True,
            description="Choose a record or enter its ID.", placeholder="{{ $json.id }}")
        for entity in entities:
            if c.LOOKUPS[entity] != "-":
                form.lookups["record_" + entity.replace("-", "_")] = lookup(entity, "recordId", {"resource": [entity]}, entity in c.NARROW)
    for action in actions:
        when = {"resource": [action["resource"]], "operation": [action["op"]]} if crud else {"operation": [action["op"]]}
        used = [*action["params"].values(), *action["query"].values(), *action["body"].values()]
        if action["codec"] == "download" and "{format}" in action["path"]:
            used = list(dict.fromkeys(used))
        if action["root"]:
            used.append(action["root"])
        if action["op"] == "mediaFromContent":
            used += ["contentEncoding", "extension"]
        if action["codec"] == "upload":
            used.append("mimeType")
        needed = [*action["need"], *[f for f in action["params"].values() if f not in ("recordId", "newId")]]
        action["needed"] = needed
        order = [f for f in used if f in needed] + [f for f in used if f not in needed]
        for name in dict.fromkeys(order):
            if name in ("recordId",):
                continue
            form.known(name, {"operation": [action["op"]]} if name == "newId" else when, name in needed)
    transition = form.names.get("transition")
    if transition and crud and kind != "statemachine":
        machine = {"order": "order", "delivery": "order_delivery", "payment": "order_transaction"}[kind]
        form.lookups["transition"] = {"path": f"/_action/state-machine/{machine}/{{recordId}}/state", "items": "/transitions",
            "label": ["/name"], "value": "/actionName", "detail": "/actionName"}

    if crud:
        crud_fields(form, entities, routes)
    # Required only where every operation needs it. The guest checks the rest.
    for field in form.fields:
        shown = field.get("showIf", {}).get("operation", [])
        users = [a for a in actions if a["op"] in shown]
        if field.get("required") and users and field["name"] != "recordId" and (len(users) < len(shown) or not all(field["name"] in a["needed"] for a in users)):
            del field["required"]
    for op, note in notes.items():
        first = next((f for f in form.fields if op in f.get("showIf", {}).get("operation", []) and f["name"] != "resource"), None)
        solo = first and first["showIf"]["operation"] == [op]
        if solo:
            first["description"] = (first.get("description", "") + " " + note).strip()
        else:
            files.setdefault("notes", {})[f"{kind}.{op}"] = note
    confirms = [(a["op"], a["confirm"]) for a in actions if a["confirm"]]
    if crud:
        confirms.insert(0, ("delete", "Delete this record. Shopware also deletes records that depend on it."))
    for op, text in confirms:
        form.add(f"confirm_{op}", "Confirm", "select", {"operation": [op]}, required=True, confirmationFor="operation", options=[{"value": op, "label": text}])
    if kind == "sync":
        more(form, {"operation": ["upsert", "remove", "syncCustom"]}, write=["upsert", "remove", "syncCustom"])
    if kind not in ("download", "upload"):
        form.add("useRawData", "Raw data (full response)", "boolean", description="Return status, headers and body as one item per request.")

    schema = {"fields": form.fields}
    if form.lookups:
        schema["lookups"] = form.lookups
    requires = ["expressions", "http"]
    if kind == "download":
        schema["downloadEnvelope"] = True
        requires += ["binary-download", "download-envelope"]
    elif kind == "upload":
        schema["uploadFormats"] = ["raw"]
        requires += ["binary-upload", "binary-upload-raw"]
    else:
        schema["httpBodyMiB"] = 10
        requires += ["batch", "http-body-10m"]
        if crud:
            schema |= {"pagedReads": True, "pageLimit": 100, "randomHex": True}
            requires += ["paged-reads", "extended-pages", "random-hex"]
    if resources:
        requires.append("dependent-choices")
    requires += [f"choices:{name}" for name in form.lookups]

    for action in actions:
        routes["actions"][action["op"]] = {
            "l": action["label"], "r": action["resource"] or "", "m": action["method"], "p": action["path"],
            "params": {token: triple(token, name) for token, name in action["params"].items()},
            "q": [["*", "requestQuery"] if key == "*" else triple(key, name) for key, name in action["query"].items()],
            "b": [triple(key, name) for key, name in action["body"].items()],
            "root": action["root"], "need": action["need"], "codec": action["codec"], "confirm": bool(action["confirm"]),
        }
    if crud:
        routes["crud"] = {k: v[0] for k, v in CRUD.items()}
    routes["labels"] = {f["name"]: f["label"] for f in form.fields if f["name"] not in ("resource", "operation")}
    size = len(compact(schema).encode())
    if size > LIMIT or len(form.lookups) > 16:
        raise SystemExit(f"{kind}: form {size} bytes, {len(form.lookups)} lookups")
    files[f"src/forms/{kind}.json"] = compact(schema) + "\n"
    files[f"src/forms/{kind}.routes.json"] = compact(routes) + "\n"
    mode = kind if kind in ("download", "upload") else "batch"
    return {"kind": f"shopware.{kind}", "title": "Shopware · " + heading, "description": description, "mode": mode, "file": kind,
        "requires": requires, "size": size, "lookups": len(form.lookups), "resources": names}


def crud_fields(form, entities, routes):
    save = ["create", "update"]
    for entity in entities:
        guided = c.GUIDED.get(entity)
        route = {"l": title(entity), "u": "updatedAt" in ENTITIES[entity]["fields"], "f": [], "n": []}
        required = [k for k, _ in ENTITIES[entity]["required"]]
        handled = set()
        if guided:
            need, mapping = guided
            route["g"] = []
            route["n"] = (need or "").split()
            for key, name in mapping.items():
                handled.add(key)
                if key == "price":
                    route["special"] = "price"
                elif key == "address":
                    route["special"] = "address"
                    route["address"] = [triple(k, n) for k, n in zip(("street", "zipcode", "city", "countryId"), name)]
                    handled |= {"defaultBillingAddressId", "defaultShippingAddressId"}
                else:
                    route["g"].append(triple(key, name))
                for field in name if isinstance(name, list) else [name]:
                    operations = ["create"] if key == "address" else ["update"] if need is None else save
                    known = form.names.get(field)
                    if known and known["showIf"].get("resource") and entity not in known["showIf"]["resource"]:
                        known["showIf"]["resource"].append(entity)
                    else:
                        form.known(field, {"resource": [entity], "operation": operations})
            missing = [] if need is None else [k for k in required if k not in handled]
            if missing:
                raise SystemExit(f"{entity}: guided form misses {missing}")
        extra = "json_" + entity.replace("-", "_")
        sample = {k: SAMPLES.get(t, "{{ $json.%s }}" % k) for k, t in ENTITIES[entity]["required"]}
        if guided and guided[0] is not None:
            label, help_text, sample = "More fields (JSON)", "Any other Shopware field. The fields above win over the same key here.", {"customFields": {}}
        else:
            label = title(entity) + " fields (JSON)"
            help_text = "Required to create: " + ", ".join(required) + "." if required else "No field is required to create a record."
            if guided:
                help_text += " On update, the fields above win over the same key here."
        if entity in c.TWIG:
            help_text += " Take Twig code from an earlier step, because braces are read as expressions here."
        field = form.add(extra, label, "code", {"resource": [entity], "operation": save}, jsonTemplate=True, description=help_text, placeholder=compact(sample))
        if not guided:
            field["required"] = True
            route["n"] = [extra]
        elif guided[0] is None:
            route["n"] = [extra]
        for name, (label, kind, path, operator, help_text, placeholder, choices) in c.FILTERS.get(entity, {}).items():
            route["f"].append([name, path, operator, kind == "select"])
            known = form.names.get(name)
            if known:
                known["showIf"]["resource"].append(entity)
                continue
            extras = {"options": [{"value": v, "label": t} for v, t in choices], "default": ""} if kind == "select" else {}
            form.add(name, label, kind, {"resource": [entity], "operation": READS}, description=help_text, placeholder=placeholder, **extras)
        routes["entities"][entity] = route
    form.known("newId", {"operation": ["create"]})
    form.add("criteria", "Search criteria (JSON)", "code", {"operation": ["search"]}, jsonTemplate=True, required=True,
        description="Shopware search criteria for one page. Use Get many to read all pages.", placeholder='{"limit":25,"filter":[{"type":"equals","field":"active","value":true}]}')
    form.add("aggregation", "Calculation", "select", {"operation": ["aggregate"]}, default="count", options=[{"value": v, "label": t} for v, t in (
        ("count", "Count"), ("sum", "Sum"), ("avg", "Average"), ("min", "Lowest value"), ("max", "Highest value"), ("stats", "Lowest, highest, average and sum"),
        ("terms", "Records by value"), ("custom", "Custom (JSON)"))])
    form.add("aggregationField", "Field to calculate", "string", {"operation": ["aggregate"], "aggregation": ["count", "sum", "avg", "min", "max", "stats", "terms"]},
        description="Shopware field name. Count uses id if this is empty.", placeholder="stock" if "product" in entities else "createdAt")
    form.add("aggregationJson", "Aggregations (JSON)", "code", {"operation": ["aggregate"], "aggregation": ["custom"]}, jsonTemplate=True,
        description="List of Shopware aggregations.", placeholder='[{"name":"perDay","type":"histogram","field":"createdAt","interval":"day"}]')
    form.add("term", "Search text", "string", {"operation": READS}, description="Searches the fields that Shopware defines for this resource, best matches first.", placeholder="linen")
    form.add("changedAfter", "Changed after", "string", {"operation": READS}, description="New or changed since this date and time, including the time zone.", placeholder=c.WHEN)
    form.add("filters", "More filters", "keyValue", {"operation": READS}, templateKeyValues=True,
        description="Field name and value. Add an operator after the name: stock >=, name ~ (contains), active !=, productNumber in (values separated by commas). Use null for empty fields.")
    form.add("returnAll", "Return all", "boolean", {"operation": ["getMany"]}, description="Reads up to 100 pages per input item.")
    form.add("limit", "Limit", "string", {"operation": ["getMany"], "returnAll": ["false"]}, default="50", description="1 to 500 records.")
    form.add("sort", "Sort by", "string", {"operation": ["getMany"]}, description="Field names separated by commas. A minus sign sorts in descending order.", placeholder="-createdAt")
    form.add("fields", "Only these fields", "string", {"operation": ["getMany", "get"]}, description="Field names separated by commas. Makes large lists faster and smaller.", placeholder="id, name")
    form.add("associations", "Include related records", "string", {"operation": ["getMany", "get"]}, description="Relation names separated by commas. Use a dot for nested relations.",
        placeholder="lineItems, deliveries.shippingMethod" if "order" in entities else "cover.media" if "product" in entities else None)
    more(form, None, write=["create", "update", "delete"], read=["getMany", "aggregate", "get", "search"])


def more(form, when, write, read=()):
    def shown(operations):
        return {"operation": list(operations), "moreOptions": ["true"]}
    form.add("moreOptions", "More options", "boolean", when or {"operation": [*read, *write]}, description="Language, versions and paging." if read else "Flows and indexing.")
    if read:
        form.add("languageId", "Language", "string", shown([*read, *write]), description="Read or write translated fields in this language. Empty means the default language.")
        form.lookups["languageId"] = lookup("language")
        form.add("versionId", "Version ID", "string", shown([*read, *write]), description="Only for draft versions. Empty means the live version.")
        form.add("inheritance", "Inherit values from parent records", "boolean", shown(read), description="Fills empty fields of product variants with the values of the main product.")
        form.add("filterJson", "Shopware filters (JSON)", "code", shown(READS), jsonTemplate=True, description="Added to the filters above.",
            placeholder='[{"type":"prefix","field":"name","value":"A"}]')
        form.add("page", "Page", "string", {**shown(["getMany"]), "returnAll": ["false"]}, description="Starts at 1.", placeholder="1")
        form.add("pageSize", "Records per request", "string", {**shown(["getMany"]), "returnAll": ["true"]}, description="1 to 500. Lower it if a page is larger than 10 MiB. The default is 100.", placeholder="100")
    form.add("skipFlows", "Do not start Shopware flows", "boolean", shown(write), description="For example, to send no emails during an import.")
    form.add("indexing", "Indexing", "select", shown(write), default="", options=[{"value": "", "label": "Immediately"},
        {"value": "use-queue-indexing", "label": "In the background"}, {"value": "disable-indexing", "label": "Skip"}],
        description="Skipped indexes stay outdated until you rebuild them.")


def manifest(nodes, development):
    kinds = [n["kind"] for n in nodes]
    fields = ('fields = [{ name = "client_id", label = "Access key ID", secret = false, description = "Create an integration in Shopware under Settings > System > Integrations." }, '
        '{ name = "client_secret", label = "Secret access key", secret = true, description = "Shopware shows it only once." }]')
    auth = 'auth = { kind = "oauth2_client_credentials", client_id = "client_id", client_secret = "client_secret", token_path = "/oauth/token" }'
    head = "# Generated by tools/generate.py. "
    if development:
        fields = 'fields = [{ name = "token", label = "Access token", secret = true, description = "Short-lived token for tests. See bench/README.md." }]'
        auth = 'auth = { kind = "bearer", token = "token" }'
        head += "For tests only. Never publish this package.\n"
    else:
        head += "Needs a Wormation release that supports token_path.\n"
    icon = "../icons/shopware.svg" if development else "icons/shopware.svg"
    lines = [head, 'id = "shopware"', f'version = "{VERSION}"', f"kinds = {json.dumps(kinds)}", "hosts = []", "hosts_from_credentials = true",
        'icon = "plugin:shopware"', 'protocol = "0.3.0"', ""]
    for node in nodes:
        lines += [f'[execution."{node["kind"]}"]', "automatic_retry = false", f"requires = {json.dumps(node['requires'])}", ""]
    lines += ["[[credential_types]]", 'id = "connection"', 'label = "Shopware connection"', "expose = true",
        'service_url = { label = "API base URL", path = true, placeholder = "https://shop.example.com/api", description = "Address of the shop followed by /api." }',
        fields, auth, 'test_path = "/_info/version"', "", "[[credential_bindings]]", 'type = "connection"', f"kinds = {json.dumps(kinds)}", "required = true", "",
        "[icons]", f'shopware = "{icon}"', ""]
    return "\n".join(lines)


def inventory():
    """One row per schema endpoint, and the readable index."""
    mapped = {}
    for kind, (_, _, names) in c.KINDS.items():
        for e in names.split():
            for op, method, path in (("getMany", "GET", f"/{e}"), ("search", "POST", f"/search/{e}"), ("aggregate", "POST", f"/aggregate/{e}"), ("get", "GET", f"/{e}/{{id}}"),
                    ("create", "POST", f"/{e}"), ("update", "PATCH", f"/{e}/{{id}}"), ("delete", "DELETE", f"/{e}/{{id}}")):
                mapped[method, path] = [(f"shopware.{kind}", e, op)]
    for action in c.ACTIONS:
        if action["kind"] != "request":
            mapped.setdefault((action["method"], action["path"]), []).append(("shopware." + action["kind"], action["resource"], action["op"]))
    rows = []
    for endpoint in SPEC["endpoints"]:
        key = (endpoint["method"], endpoint["path"])
        row = {"method": key[0], "path": key[1], "id": endpoint["id"]}
        reason = c.EXCEPTIONS.get(" ".join(key))
        if (key in mapped) == bool(reason):
            raise SystemExit(f"{key}: needs either an operation or a reason")
        if reason:
            row["excluded"] = reason
        else:
            row["operations"] = mapped.pop(key)
        rows.append(row)
    if mapped:
        raise SystemExit(f"not in the schema: {sorted(mapped)}")
    return rows


def index(rows, nodes):
    done = [r for r in rows if "operations" in r]
    out = ["# Operations", "", "Generated by `tools/generate.py`.", "",
        f"The Admin API schema {SPEC['version']} lists {len(rows):,} endpoints. {len(done):,} have an operation and {len(rows) - len(done)} do not.", "",
        "## Records", "", "Each resource has these operations:", "", "| Operation | Request |", "|---|---|",
        "| Get many | `GET /{resource}` |", "| Get one | `GET /{resource}/{id}` |", "| Search with JSON | `POST /search/{resource}` |", "| Calculate | `POST /aggregate/{resource}` |",
        "| Create | `POST /{resource}` |", "| Update | `PATCH /{resource}/{id}` |", "| Delete | `DELETE /{resource}/{id}` |", "", "| Node | Resources |", "|---|---|"]
    for node in nodes:
        kind = node["file"]
        if kind in c.KINDS:
            out.append(f"| {node['title']} | " + ", ".join(f"{plural(title(e))} (`{e}`)" for e in c.KINDS[kind][2].split()) + " |")
    marks = {(r["method"], r["path"]): "deprecated" if r.get("deprecated") else "experimental" if r.get("experimental") else "" for r in SPEC["endpoints"]}
    out += ["", "## Actions", "", "| Node | Operation | Request | Notes |", "|---|---|---|---|"]
    for a in c.ACTIONS:
        if a["kind"] == "request":
            continue
        heading = (c.KINDS.get(a["kind"]) or c.PLAIN[a["kind"]])[0]
        notes = [marks[a["method"], a["path"]], a["note"], c.SESSIONS.get(a["op"], "").capitalize()]
        out.append(f"| {heading} | {a['label']} | `{a['method']} {a['path']}` | {'. '.join(n for n in notes if n)} |")
    out += ["", "**Custom request** sends GET, POST, PATCH, PUT and DELETE requests to any other path below the API base URL.", "", "## Endpoints without an operation", "", "| Endpoint | Reason |", "|---|---|"]
    out += [f"| `{r['method']} {r['path']}` | {r['excluded']} |" for r in rows if "excluded" in r]
    return "\n".join(out) + "\n"


def main():
    order = ["product", "order", "customer", "category", *[k for k in c.KINDS if k not in ("product", "order", "customer", "category")], *c.PLAIN]
    nodes = [build(kind) for kind in order]
    unused = files.pop("notes", {})
    if unused:
        print("notes shown only in OPERATIONS.md:", ", ".join(unused))
    rows = inventory()
    files["operations.jsonl"] = "".join(compact(r) + "\n" for r in rows)
    files["OPERATIONS.md"] = index(rows, nodes)
    files["manifest.toml"] = manifest(nodes, False)
    files["fixtures/manifest.toml"] = manifest(nodes, True)
    body = "".join(f"""    Node {{
        kind: "{n['kind']}",
        title: "{n['title']}",
        description: "{n['description']}",
        mode: "{n['mode']}",
        form: include_str!("forms/{n['file']}.json"),
        routes: include_str!("forms/{n['file']}.routes.json"),
    }},
""" for n in nodes)
    files["src/registry.rs"] = f"""//! Generated by tools/generate.py.
pub struct Node {{
    pub kind: &'static str,
    pub title: &'static str,
    pub description: &'static str,
    pub mode: &'static str,
    pub form: &'static str,
    pub routes: &'static str,
}}

#[rustfmt::skip]
pub const NODES: &[Node] = &[
{body}];
"""
    icons = (ROOT / "icons/shopware.svg").stat().st_size
    total = len(files["manifest.toml"].encode()) + icons
    if total > 96 * 1024:
        raise SystemExit(f"manifest: {total} bytes")
    check = "--check" in sys.argv
    stale = [name for name, text in files.items() if not (ROOT / name).exists() or (ROOT / name).read_text() != text]
    if check and stale:
        raise SystemExit("run tools/generate.py, out of date: " + ", ".join(stale))
    for name in stale:
        (ROOT / name).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / name).write_text(files[name])
    if "-v" in sys.argv:
        for n in nodes:
            print(f"{n['kind']:26} {n['size']:6} bytes {n['lookups']:3} lookups {len(n['resources'])} resources")
    print(f"{len(nodes)} nodes, {len(rows)} endpoints, manifest {total} bytes, largest form {max(n['size'] for n in nodes)} bytes")


main()
