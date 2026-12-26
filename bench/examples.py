#!/usr/bin/env python3
"""Run the example flows against the ddev shop and export them.

Writes examples/flows.json for the version in manifest.toml. Every step runs here,
including the writes. In the exported file the writes are turned off.
"""

import json
import re

import bench
import records

WRITES = ("update", "changeDeliveryStatus")


def flow(plugin, credential, name, steps):
    flow = bench.call("FlowService/CreateFlow", name=name)["flow"]
    nodes = [flow["nodes"][0]]
    for number, (label, kind, config) in enumerate(steps, 1):
        if kind.startswith("shopware."):
            kind, config = bench.node(plugin, kind), {"credential": credential, **config}
        nodes.append({"id": f"step{number}", "name": label, "type": kind, "configJson": json.dumps(config), "x": nodes[0].get("x", 0) + 270 * number, "y": nodes[0].get("y", 0)})
    ids = [n["id"] for n in nodes]
    flow.update(nodes=nodes, edges=[{"from": a, "to": b} for a, b in zip(ids, ids[1:])])
    return flow


def execute(flow, items=None):
    status, rows, error = bench.execute(flow, items, step=flow["nodes"][-1]["id"])
    if status != "succeeded" or not rows:
        raise SystemExit(f"{flow['name']}: {status} {error}, {len(rows)} items")
    print(f"{flow['name']}: {len(rows)} items", flush=True)
    return rows


def main():
    version = re.search(r'^version = "(.*)"', (records.ROOT / "manifest.toml").read_text(), re.M)[1]
    access = bench.shop_token()
    plugin = bench.install(version=version)
    credential = bench.credential(plugin, "Shopware", "Shopware", origin="https://shop.bench.test/api", token=access)
    flows = [
        flow(plugin, credential, "Shopware · New orders", [
            ("List open orders, newest first", "shopware.order", {"resource": "order", "operation": "getMany", "orderStatus": "open", "sort": "-orderDateTime", "associations": "orderCustomer, lineItems", "limit": "25"}),
        ]),
        flow(plugin, credential, "Shopware · Products low on stock", [
            ("List products low on stock", "shopware.product", {"resource": "product", "operation": "getMany", "filterActive": "true", "stockBelow": "10", "returnAll": True, "sort": "stock", "fields": "productNumber,name,stock"}),
        ]),
        flow(plugin, credential, "Shopware · Update stock", [
            ("Write the stock", "shopware.product", {"resource": "product", "operation": "update", "recordId": "{{ $json.id }}", "stock": "{{ $json.stock }}"}),
        ]),
        flow(plugin, credential, "Shopware · Ship paid orders", [
            ("Find paid orders", "shopware.order", {"resource": "order", "operation": "getMany", "paymentStatus": "paid", "deliveryStatus": "open", "associations": "deliveries", "limit": "10"}),
            ("Mark as shipped", "shopware.delivery", {"resource": "order-delivery", "operation": "changeDeliveryStatus", "recordId": "{{ $json.deliveries[0].id }}", "transition": "ship", "sendMail": "false"}),
        ]),
    ]
    products = bench.shop("GET", "/product?limit=2&sort=id", access=access)[1]["data"]
    # One product below the limit, and one paid order that is not shipped yet.
    bench.shop("PATCH", "/product/" + products[1]["id"], {"stock": 4, "active": True}, access)
    path = "/order?limit=1&filter[0][type]=equals&filter[0][field]=deliveries.stateMachineState.technicalName&filter[0][value]=open&associations[transactions][]="
    order = bench.shop("GET", path, access=access)[1]["data"][0]
    bench.shop("POST", f"/_action/order_transaction/{order['transactions'][0]['id']}/state/paid", {}, access)

    execute(flows[0])
    execute(flows[1])
    rows = execute(flows[2], [{"id": products[0]["id"], "stock": 41}, {"id": products[1]["id"], "stock": 42}])
    if [r["stock"] for r in rows] != [41, 42]:
        raise SystemExit("wrong stock")
    execute(flows[3])

    ids = []
    for draft in flows:
        for node in draft["nodes"]:
            node["disabled"] = json.loads(node.get("configJson") or "{}").get("operation") in WRITES
        saved = bench.call("FlowService/SaveFlow", flow=draft, expectedDraftVersion=draft["draftVersion"])["flow"]
        ids.append(saved["id"])
    exported = [json.loads(bench.call("VersionService/ExportAgentDraft", draft=bench.call("FlowService/GetFlow", id=i)["flow"])["bundleJson"]) for i in ids]
    bundle = exported[0]
    for other in exported[1:]:
        bundle["flows"] += other["flows"]
    text = json.dumps(bundle, indent=1, ensure_ascii=False) + "\n"
    if access in text:
        raise SystemExit("the export contains a token")
    (records.ROOT / "examples/flows.json").write_text(text)


if __name__ == "__main__":
    main()
