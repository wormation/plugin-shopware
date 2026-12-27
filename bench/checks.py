#!/usr/bin/env python3
"""Check pickers, paging, connections and errors through the installed plugin.

  python3 bench/checks.py          all checks
  python3 bench/checks.py NAME ... only these checks
"""

import concurrent.futures
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
import uuid

import bench
import records

ROOT = records.ROOT
FORMS = {p.stem: json.loads(p.read_text()) for p in sorted((ROOT / "src/forms").glob("*.json")) if not p.name.endswith(".routes.json")}


def require(condition, text):
    if not condition:
        raise AssertionError(text)


def look(**request):
    """Ask for picker entries. Wormation allows a limited number per minute."""
    while True:
        try:
            return bench.call("PluginService/LookupPluginChoices", **request)
        except RuntimeError as error:
            if "rate limit" not in str(error):
                raise
            time.sleep(10)


class Checks:
    def __init__(self):
        self.plugin = bench.install()
        self.credential = self.connect("https://shop.bench.test/api")

    def connect(self, url, pair=None, plugin=None):
        return bench.credential(plugin or self.plugin, "Shopware", url[8:40], origin=url, **bench.sign_in(pair))

    def kind(self, name):
        return bench.node(self.plugin, "shopware." + name)

    def run(self, kind, credential=None, items=None, limit=500, **config):
        return bench.run(self.kind(kind), {"credential": credential or self.credential, **config}, items, limit)

    def shop(self, method, path, body=None):
        return bench.shop(method, path, body)

    # Pickers

    def pickers(self):
        """Every picker lists what the shop has, with a name for each entry."""
        flow = bench.call("FlowService/CreateFlow", name="Lookup check")["flow"]["id"]
        seen = {}
        problems = []
        total = 0
        only = os.environ.get("PICKERS", "")
        for kind, form in FORMS.items():
            for name, lookup in form.get("lookups", {}).items():
                if only not in f"{kind}.{name}":
                    continue
                field = lookup.get("target", name)
                parents = {k: v[0] for k, v in lookup.get("when", {}).items()}
                if name == "transition":
                    entity = {"order": "order", "payment": "order-transaction", "delivery": "order-delivery"}[kind]
                    rows = self.shop("GET", f"/{entity}?limit=1")[1]["data"]
                    parents = {"recordId": rows[0]["id"]}
                total += 1
                try:
                    answer = look(flowId=flow, kind=self.kind(kind), field=field, credentialId=self.credential, parents=parents)
                except RuntimeError as error:
                    problems.append(f"{kind}.{name}: {str(error)[-200:]}")
                    continue
                choices = answer.get("choices", [])
                path = lookup["path"].split("?")[0]
                if path not in seen and "{" not in path:
                    status, rows = self.shop("GET", path + "?limit=1")
                    seen[path] = len(rows["data"]) if status == 200 else f"HTTP {status}"
                if not choices and seen.get(path) != 0:
                    problems.append(f"{kind}.{name}: empty, but the shop has {seen.get(path)}, skipped {answer.get('skipped')}")
                if answer.get("skipped"):
                    problems.append(f"{kind}.{name}: {answer['skipped']} entries without a name")
        for problem in problems:
            print("  ", problem)
        require(not problems, f"{len(problems)} of {total} pickers")
        empty = sorted(p for p, n in seen.items() if n == 0)
        return f"{total} pickers, no records for {', '.join(empty) or 'none'}"

    def picker_search(self):
        """Search asks the shop, and more pages can be loaded."""
        kind = self.kind("product")
        flow = bench.call("FlowService/CreateFlow", name="Lookup check")["flow"]["id"]
        ask = lambda **more: look(flowId=flow, kind=kind, field="recordId", credentialId=self.credential, parents={"resource": "product"}, **more)
        first = ask()
        require(first.get("continuation"), "no second page")
        second = ask(continuation=first["continuation"])
        ids = [c["value"] for c in first["choices"] + second["choices"]]
        require(second["choices"] and len(set(ids)) == len(ids), "pages overlap")
        # A product from the last page must be found by its name.
        product = next(p for p in self.shop("GET", "/product?limit=300&sort=-productNumber")[1]["data"] if p["name"] and p["id"] not in {c["value"] for c in first["choices"]})
        found = ask(search=product["name"])["choices"]
        require(product["id"] in [c["value"] for c in found], "search misses " + product["name"])
        return f"{len(ids)} entries on two pages"

    def picker_narrow(self):
        """Payments can be narrowed to one order."""
        payment = self.shop("GET", "/order-transaction?limit=1")[1]["data"][0]
        found = bench.choices(self.kind("payment"), "recordId", self.credential, {"resource": "order-transaction", "orderId": payment["orderId"]})["choices"]
        rows = self.shop("GET", f"/order-transaction?limit=300&filter[orderId]={payment['orderId']}")[1]["data"]
        require({c["value"] for c in found} == {r["id"] for r in rows}, "wrong payments")
        return f"{len(found)} payment"

    def picker_denied(self):
        """Without the picker permission, typed IDs still work."""
        plugin = bench.install(lookups=False)
        credential = self.connect("https://shop.bench.test/api", plugin=plugin)
        kind = bench.node(plugin, "shopware.product")
        record = self.shop("GET", "/product?limit=1")[1]["data"][0]["id"]
        try:
            status, items, error = bench.run(kind, {"credential": credential, "resource": "product", "operation": "get", "recordId": record})
            bench.choices(kind, "recordId", credential, {"resource": "product"})
            raise AssertionError("the picker answered")
        except RuntimeError as refusal:
            denied = str(refusal)[-160:]
        finally:
            # The next checks use the same version.
            bench.install()
        require(status == "succeeded" and items[0]["id"] == record, error)
        return denied.strip().replace("\n", " ")

    # Paging and large inputs

    def paging(self):
        """Return all reads every record once, and stops with a clear error at 100 pages."""
        prefix = "paging-" + uuid.uuid4().hex[:6]
        rows = [{"id": uuid.uuid4().hex, "name": f"{prefix} {n}"} for n in range(1250)]
        for start in range(0, len(rows), 500):
            self.shop("POST", "/_action/sync", [{"action": "upsert", "entity": "tag", "payload": rows[start : start + 500]}])
        try:
            config = {"resource": "tag", "operation": "getMany", "returnAll": True, "filters": [{"name": "name ~", "value": prefix}]}
            status, items, error = self.run("property", limit=5000, **config)
            ids = [i["id"] for i in items]
            require(status == "succeeded", error)
            require(len(ids) == 1250 and set(ids) == {r["id"] for r in rows}, f"{len(ids)} items, {len(set(ids))} different")
            status, _, error = self.run("property", **config, moreOptions=True, pageSize="10")
            require("more than 1000 records" in error.replace(",", ""), status + error)
        finally:
            for start in range(0, len(rows), 500):
                self.shop("POST", "/_action/sync", [{"action": "delete", "entity": "tag", "payload": [{"id": r["id"]} for r in rows[start : start + 500]]}])
        return "1250 records on 13 pages"

    def batch(self):
        """One request per item, answers in the order of the items."""
        ids = [p["id"] for p in self.shop("GET", "/product?limit=70")[1]["data"]]
        status, items, error = self.run("product", items=[{"id": i} for i in ids], resource="product", operation="get", recordId="{{ $json.id }}", fields="name")
        require(status == "succeeded" and [i["id"] for i in items] == ids, error or "wrong order")
        return f"{len(ids)} items"

    def memory(self):
        """The largest page of large records stays within the memory limit."""
        config = {"resource": "product", "operation": "getMany", "returnAll": True, "moreOptions": True, "pageSize": "500", "associations": "media, categories, prices, properties, visibilities, manufacturer, tax"}
        status, items, error = self.run("product", **config)
        require(status == "succeeded" and len(items) >= 60, error)
        size = len(json.dumps(items))
        filler = "x" * 60_000
        rows = [{"id": uuid.uuid4().hex, "name": f"memory {n}", "customFields": {"bench": filler}} for n in range(200)]
        self.shop("POST", "/_action/sync", [{"action": "upsert", "entity": "property-group".replace("-", "_"), "payload": rows}])
        try:
            config = {"resource": "property-group", "operation": "getMany", "returnAll": True, "filters": [{"name": "name ~", "value": "memory "}]}
            status, items, error = self.run("property", **config, moreOptions=True, pageSize="100")
            require("Records per request" in error, f"no help for a large page: {status} {error}")
            status, items, error = self.run("property", **config, moreOptions=True, pageSize="25")
            require("larger than 16 MiB" in error, f"no help for a large result: {status} {error}")
            config["filters"][0]["value"] = "memory 1"
            # The API client reads up to 4 MB at once, so fetch the first records only.
            status, items, error = self.run("property", limit=10, **config, moreOptions=True, pageSize="25")
            large = f"{status} 111 records of 60 KB {error[-160:]}"
        finally:
            self.shop("POST", "/_action/sync", [{"action": "delete", "entity": "property_group", "payload": [{"id": r["id"]} for r in rows]}])
        require(status == "succeeded" and len(items) == 10, large)
        return f"{size // 1000} KB of products, {large}"

    def filters(self):
        """Filters find the same records as the search endpoint of Shopware."""
        cases = [
            ("parentId", "null", {"type": "equals", "field": "parentId", "value": None}),
            ("parentId !=", "null", {"type": "not", "operator": "and", "queries": [{"type": "equals", "field": "parentId", "value": None}]}),
            ("ean", "null", {"type": "equals", "field": "ean", "value": None}),
            ("active", "true", {"type": "equals", "field": "active", "value": True}),
            ("stock >=", "30", {"type": "range", "field": "stock", "parameters": {"gte": 30}}),
            ("manufacturer.name ~", "a", {"type": "contains", "field": "manufacturer.name", "value": "a"}),
        ]
        counts = []
        for name, value, expected in cases:
            truth = self.shop("POST", "/search/product", {"limit": 500, "filter": [expected]})[1]["data"]
            status, items, error = self.run("product", resource="product", operation="getMany", returnAll=True, filters=[{"name": name, "value": value}])
            require(status == "succeeded" and {i["id"] for i in items} == {t["id"] for t in truth}, f"{name} {value}: {len(items)} instead of {len(truth)} {error}")
            counts.append(f"{name} {value} {len(items)}")
        return ", ".join(counts)

    # Connections and errors

    def subdirectory(self):
        """The base URL may contain a path."""
        credential = self.connect("https://sub.bench.test/shop/api")
        job = bench.test_credential(credential)["job"]["status"]
        status, items, error = self.run("info", credential, operation="version", resource="shop")
        require(job == "succeeded" and status == "succeeded" and items[0]["version"], error or job)
        flow = bench.call("FlowService/CreateFlow", name="Lookup check")["flow"]["id"]
        found = look(flowId=flow, kind=self.kind("product"), field="recordId", credentialId=credential, parents={"resource": "product"})["choices"]
        require(found, "the picker is empty")
        return items[0]["version"]

    def limited(self, privileges):
        """Create an integration with these permissions only. Returns its ID, its role and its keys."""
        role, integration = uuid.uuid4().hex, uuid.uuid4().hex
        key, secret = "SWIA" + secrets.token_hex(11).upper(), secrets.token_hex(24)
        body = {"id": integration, "label": "bench-limited", "accessKey": key, "secretAccessKey": secret, "admin": False,
            "aclRoles": [{"id": role, "name": "bench limited", "privileges": privileges}]}
        status, answer = self.shop("POST", "/integration", body)
        require(status == 204, answer)
        return integration, role, (key, secret)

    def permissions(self):
        """The permissions in the README are enough for their tasks."""
        table = (ROOT / "README.md").read_text().split("### Permissions")[1].split("\n## ")[0]
        rows = [line.split("|")[1:3] for line in table.splitlines() if line.startswith("| ") and "`" in line]
        product = self.shop("GET", "/product?limit=1&sort=id")[1]["data"][0]
        path = "/order?limit=1&filter[0][type]=equals&filter[0][field]=stateMachineState.technicalName&filter[0][value]=open"
        order = self.shop("GET", path)[1]["data"][0]["id"]
        tasks = {
            "Read products": {"resource": "product", "operation": "getMany"},
            "Update stock and prices": {"resource": "product", "operation": "update", "recordId": product["id"], "stock": str(product["stock"]), "grossPrice": "11.9", "netPrice": "10"},
            "Read orders with customer and items": {"resource": "order", "operation": "getMany", "associations": "orderCustomer, lineItems"},
            "Change an order status": {"resource": "order", "operation": "changeOrderStatus", "recordId": order, "transition": "process", "sendMail": "false"},
            "Use the language picker": None,
        }
        problems = []
        for task, names in rows:
            config = tasks[task.strip()]
            integration, role, pair = self.limited([n.strip(" `") for n in names.split(",")])
            try:
                if config:
                    status, _, error = self.run(config["resource"], self.connect("https://shop.bench.test/api", pair), **config)
                else:
                    status, answer = bench.shop("GET", "/language?limit=1", access=bench.shop_token(pair))
                    status, error = ("succeeded", "") if status == 200 else ("failed", answer)
                if status != "succeeded":
                    problems.append(f"{task.strip()}: {error[-200:]}")
            finally:
                self.shop("DELETE", "/integration/" + integration)
                self.shop("DELETE", "/acl-role/" + role)
        self.shop("POST", f"/_action/order/{order}/state/reopen", {})
        require(not problems, "\n".join(problems))
        return f"{len(rows)} tasks"

    def wrong(self):
        fields = {"client_id": bench.keys()[0], "client_secret": "wrong"} if bench.RELEASE else {"token": "wrong"}
        return bench.credential(self.plugin, "Shopware", "Wrong secret", origin="https://shop.bench.test/api", **fields)

    # Sign-in with the release manifest

    def tests(self):
        """Test connection signs in before and after saving, and names a wrong secret."""
        kind = self.plugin["credentialRequests"][0]["id"]
        key, secret = bench.keys()

        def draft(value):
            fields = {"origin": "https://sub.bench.test/shop/api", "client_id": key, "client_secret": value}
            job = bench.call("CredentialService/TestDraftCredential", type=kind, fields=fields)["jobId"]
            return bench.call("CredentialService/WatchCredentialJob", jobId=job)

        good, bad, saved = draft(secret), draft("wrong"), bench.test_credential(self.connect("https://shop.bench.test/api"))
        require("SUCCEEDED" in str(good).upper() and "SUCCEEDED" in str(saved).upper(), f"{good} {saved}")
        require("rejected the sign-in (401)" in str(bad) and "wrong" not in str(bad), str(bad))
        return "unsaved and saved"

    def renewal(self):
        """Tokens of 40 seconds: a run longer than that keeps working, and parallel steps too."""
        credential = self.connect("https://shop.bench.test/api")
        read = (self.kind("info"), {"credential": credential, "resource": "shop", "operation": "version"})
        wait = ("core.wait", {"amount": 45, "unit": "seconds"})
        before = bench.token_requests()
        status, _, error = bench.chain([read, wait, read], "Token renewal")
        require(status == "succeeded", error)
        used = bench.token_requests() - before
        require(used == 2, f"{used} token requests, expected 2")
        fresh = self.connect("https://shop.bench.test/api")
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            runs = [pool.submit(self.run, "info", fresh, resource="shop", operation="version") for _ in range(6)]
            for run in runs:
                status, _, error = run.result()
                require(status == "succeeded", error)
        return "run of 45 s with two sign-ins, 6 parallel runs"

    def changed(self):
        """A changed address or key needs the secret again. Afterwards the new sign-in is used."""
        key, secret = bench.keys()
        credential = self.connect("https://shop.bench.test/api")
        read = dict(resource="shop", operation="version")
        require(self.run("info", credential, **read)[0] == "succeeded", "the connection does not work")

        def update(**fields):
            saved = next(c for c in bench.call("CredentialService/ListCredentials")["credentials"] if c["id"] == credential)
            return bench.call("CredentialService/UpdateCredential", id=credential, expectedUpdatedAt=saved["updatedAt"], fields=fields)

        for fields in ({"origin": "https://sub.bench.test/shop/api"}, {"origin": "https://shop.bench.test/other/api"}, {"client_id": "SWIAOTHER"}):
            try:
                update(**fields)
            except RuntimeError as error:
                require("re-enter" in str(error), str(error)[-300:])
            else:
                raise AssertionError(f"accepted without the secret: {list(fields)}")
        before = bench.token_requests()
        update(origin="https://sub.bench.test/shop/api", client_secret=secret)
        status, _, error = self.run("info", credential, **read)
        require(status == "succeeded", error)
        require(bench.token_requests() == before + 1, "the old token was kept")
        update(client_secret="wrong")
        status, _, error = self.run("info", credential, **read)
        require(status == "failed" and "check the client ID" in error, "the old token was kept: " + error)
        require(secret not in error and key not in error, "the error contains a key")
        return "3 refused, 2 accepted with a new sign-in"

    def network(self):
        """The secret goes only to allowed addresses and never follows a redirect."""
        redirect = self.connect("https://moved.bench.test/api")
        status, _, error = self.run("info", redirect, resource="shop", operation="version")
        require(status == "failed" and "Service URL (307)" in error, error)
        require(not bench.requests("caught.bench.test"), "the redirect target received a request")
        before = bench.token_requests()
        with bench.no_network():
            status, _, error = self.run("info", self.connect("https://shop.bench.test/api"), resource="shop", operation="version")
        require(status == "failed" and "Network access blocked" in error, error)
        require(bench.token_requests() == before, "a blocked address received a request")
        return "redirect and blocked address"

    def errors(self):
        """Every connection problem names its solution."""
        integration, role, limited = self.limited(["tag:read", "language:read"])
        cases = [
            ("wrong secret", self.wrong(), "check the client ID" if bench.RELEASE else "access key"),
            ("missing permission", self.connect("https://shop.bench.test/api", limited), "missing permissions product:read"),
            ("base URL without /api", self.connect("https://shop.bench.test"), "/api"),
            ("web page", self.connect("https://page.bench.test/api"), "API base URL"),
            ("too many requests", self.connect("https://limit.bench.test/api"), "Shopware limits requests"),
            ("maintenance", self.connect("https://down.bench.test/api"), "HTTP 503"),
        ]
        if bench.RELEASE:
            # The sign-in comes first and already fails for these.
            signed = {"base URL without /api": "Service URL", "web page": "invalid token response",
                "too many requests": "token request (429)", "maintenance": "token request (503)"}
            cases = [(name, credential, signed.get(name, expected)) for name, credential, expected in cases]
        try:
            for name, credential, expected in cases:
                status, _, error = self.run("product", credential, resource="product", operation="getMany")
                print(f"   {name}: {error.split('item 0: ')[-1][:230]}")
                require(status == "failed" and expected in error, f"{name}: {error}")
            status, _, error = self.run("property", cases[1][1], resource="tag", operation="getMany")
            require(status == "succeeded", "the limited role cannot read tags: " + error)
        finally:
            self.shop("DELETE", "/integration/" + integration)
            self.shop("DELETE", "/acl-role/" + role)
        return f"{len(cases)} cases"


def main():
    checks = Checks()
    names = sys.argv[1:] or ["pickers", "picker_search", "picker_narrow", "picker_denied", "filters", "paging", "batch", "memory", "subdirectory", "permissions", "errors"]
    if bench.RELEASE and not sys.argv[1:]:
        names += ["tests", "renewal", "changed", "network"]
    failed = 0
    for name in names:
        check = getattr(checks, name)
        try:
            print(f"ok   {name}: {check()}", flush=True)
        except (AssertionError, RuntimeError, KeyError) as error:
            failed += 1
            print(f"FAIL {name}: {str(error)[-700:]}", flush=True)
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
