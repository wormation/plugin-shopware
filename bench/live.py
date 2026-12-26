#!/usr/bin/env python3
"""Run every operation through the installed plugin against the ddev shop.

  python3 bench/live.py            all operations, writes live-checks.json
  python3 bench/live.py NAME ...   only operations whose name contains NAME

A check passes if the step succeeds. `REFUSED` lists the operations Shopware
itself rejects here: these pass if the step shows exactly that answer.
"""

import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import bench
import records

ROOT = records.ROOT
FORMS = {p.name[:-12]: json.loads(p.read_text()) for p in (ROOT / "src/forms").glob("*.routes.json")}
CUSTOMER_ADDRESS = {"street": "Road 1", "city": "Berlin", "zipcode": "10115"}

REFUSED = json.loads((ROOT / "bench/refused.json").read_text())


class Live:
    def __init__(self):
        self.access = bench.shop_token()
        self.plugin = bench.install()
        self.credential = bench.credential(self.plugin, "Shopware", "Bench shop", origin="https://shop.bench.test/api", token=self.access)
        # A language without search settings, for the search setting check.
        bench.shop("POST", "/_action/translation/install", {"locales": ["fr-FR"]}, self.access)
        self.samples = records.Samples(self.read)
        self.results = {}
        self.only = sys.argv[1:]

    def read(self, entity, limit=300):
        status, answer = bench.shop("GET", f"/{entity}?limit={limit}&sort=id", access=self.access)
        return answer["data"] if status == 200 else []

    def kind(self, name):
        return bench.node(self.plugin, "shopware." + name)

    def check(self, kind, resource, operation, config=None, before=None, verify=None):
        """Returns the output items, or None if the step failed."""
        name = f"{kind}.{resource}.{operation}" if resource else f"{kind}.{operation}"
        if self.only and not any(o in name for o in self.only):
            return None
        config = {"credential": self.credential, "operation": operation, **(config or {})}
        if resource:
            config["resource"] = resource
        try:
            step = (self.kind(kind), config)
            status, items, error = bench.chain([*before, step]) if before else bench.run(*step)
            if status == "succeeded" and verify and not verify(items):
                status, error = "wrong output", json.dumps(items)[:300]
        except (RuntimeError, KeyError, TimeoutError) as e:
            status, items, error = "error", [], str(e)[-400:]
        expected = REFUSED.get(name)
        if status == "succeeded":
            result = {"result": "passed"}
        elif expected and expected in error:
            result = {"result": "refused by Shopware", "answer": expected}
        else:
            result = {"result": "FAILED", "answer": f"{status}: {error}"}
            print(name, result["answer"][:600], flush=True)
        self.results[name] = result
        return items if status == "succeeded" else None

    def action(self, kind, operation, config=None, before=None, verify=None):
        form = json.loads((ROOT / f"src/forms/{kind}.json").read_text())
        options = next(f for f in form["fields"] if f["name"] == "operation")["options"]
        option = next(o for o in options if o["value"] == operation)
        return self.check(kind, (option.get("parents") or [None])[0], operation, config, before, verify)

    def entity(self, kind, resource, spec):
        """Create, read, change, find and delete one record."""
        payload, missing = self.samples.record(resource)
        if missing:
            print(resource, "has no sample for", missing)
        record = uuid.uuid4().hex
        guided = {"newId": record}
        for key, field, conversion, _ in spec.get("g", []):
            if key in payload and not isinstance(payload[key], (list, dict)):
                value = payload.pop(key)
                guided[field] = str(value).lower() if isinstance(value, bool) else str(value)
        if spec.get("special") == "price":
            payload.pop("price", None)
            guided.update(grossPrice="11.9", netPrice="10")
        if spec.get("special") == "address":
            for key in ("defaultBillingAddressId", "defaultShippingAddressId"):
                payload.pop(key, None)
            guided.update(CUSTOMER_ADDRESS, countryId=self.samples.first("country"))
        extra = "json_" + resource.replace("-", "_")
        create = {**guided, **({extra: json.dumps(payload)} if payload else {})}
        # Shopware gives notifications its own ID.
        same = lambda items: len(items) == 1 and (items[0]["id"] == record or resource == "notification")
        target = record
        created = self.check(kind, resource, "create", create, verify=same)
        if created is None:
            rows = self.read(resource, 1)
            target = rows[0]["id"] if rows else record
        self.check(kind, resource, "get", {"recordId": target}, verify=lambda items: items[0]["id"] == target)
        # Write a value the record already has, so nothing in the shop changes.
        status, answer = bench.shop("GET", f"/{resource}/{target}", access=self.access)
        now = answer["data"] if status == 200 else {}
        key = next((k for k in [*payload, *[g[0] for g in spec.get("g", [])]] if isinstance(now.get(k), (str, int, float)) and not k.endswith("Id")), None)
        self.check(kind, resource, "update", {"recordId": target, extra: json.dumps({key: now[key]} if key else {"id": target})})
        self.check(kind, resource, "getMany", {"limit": "2"}, verify=lambda items: len(items) <= 2)
        self.check(kind, resource, "search", {"criteria": '{"limit":1}'}, verify=lambda items: len(items) <= 1)
        self.check(kind, resource, "aggregate", {"aggregation": "count", "aggregationField": "id"}, verify=lambda items: len(items) == 1)
        self.check(kind, resource, "delete", {"recordId": record, "confirm_delete": "delete"})
        # Never leave a record behind that a refused delete kept.
        if created is not None:
            bench.shop("DELETE", f"/{resource}/{record}", access=self.access)


def main():
    live = Live()
    import actions

    started = time.monotonic()
    with ThreadPoolExecutor(6) as pool:
        jobs = [
            pool.submit(live.entity, kind, resource, spec)
            for kind, routes in sorted(FORMS.items())
            for resource, spec in routes.get("entities", {}).items()
            if resource != "plugin"
        ]
        for job in jobs:
            job.result()
    if not live.only or "actions" in live.only:
        live.only = [o for o in live.only if o != "actions"]
        actions.run(live)
    counts = {}
    for result in live.results.values():
        counts[result["result"]] = counts.get(result["result"], 0) + 1
    print(counts, f"{time.monotonic() - started:.0f} s")
    if not sys.argv[1:]:
        shop = bench.shop("GET", "/_info/version")[1]["version"]
        report = {"shopware": shop, "wormation": bench.VERSION, "counts": counts, "checks": dict(sorted(live.results.items()))}
        (ROOT / "live-checks.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    sys.exit(bool(counts.get("FAILED")))


if __name__ == "__main__":
    main()
