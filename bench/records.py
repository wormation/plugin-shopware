"""Valid sample records for every entity, built from the records of the test shop."""

import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
ENTITIES = json.loads((ROOT / "spec/entities.json").read_text())
ROUNDING = {"decimals": 2, "interval": 0.01, "roundForNet": True}
PRICE = [{"currencyId": "b7d2554b0ce847cd82f3ac9bd1c0dfca", "gross": 10, "net": 8.4, "linked": True}]
AMOUNT = {"unitPrice": 10, "totalPrice": 10, "quantity": 1, "calculatedTaxes": [], "taxRules": []}
CART = {"netPrice": 10, "totalPrice": 10, "positionPrice": 10, "rawTotal": 10, "taxStatus": "gross", "calculatedTaxes": [], "taxRules": []}
WHEN = "2027-01-15T00:00:00.000+00:00"

# Which entity a reference points to, if the name alone does not tell.
TARGETS = {
    "groupId": "property-group", "typeId": "sales-channel-type", "sectionId": "cms-section", "pageId": "cms-page", "blockId": "cms-block",
    "setId": "snippet-set", "captureId": "order-transaction-capture", "refundId": "order-transaction-capture-refund", "aclRoleId": "acl-role",
    "discountId": "promotion-discount", "crossSellingId": "product-cross-selling", "wishlistId": "customer-wishlist", "optionId": "property-group-option",
    "configurationId": "media-folder-configuration", "storefrontSalesChannelId": "sales-channel", "searchConfigId": "product-search-config",
    "fromStateId": "state-machine-state", "toStateId": "state-machine-state", "stateId": "state-machine-state", "navigationCategoryId": "category",
    "billingAddressId": "order-address", "shippingOrderAddressId": "order-address", "referencedId": "order", "documentBaseConfigId": "document-base-config",
    "defaultBillingAddressId": "customer-address", "defaultShippingAddressId": "customer-address",
}
VALUES = {
    "itemRounding": ROUNDING, "totalRounding": ROUNDING, "price": PRICE, "amount": AMOUNT, "position": 90, "priority": 1, "factor": 1.5, "taxRate": 7.5,
    "email": "bench@example.com", "customerNumber": None, "quantity": 1, "quantityStart": 90, "width": 77, "height": 78, "orderDateTime": WHEN,
    "shippingDateEarliest": WHEN, "shippingDateLatest": WHEN, "expireDate": WHEN, "currencyFactor": 1, "active": False, "global": False,
}
# Fields that need a specific value, and optional fields a shop requires in practice.
SPECIAL = {
    "media-folder-configuration": {"createThumbnails": True},
    "sales-channel-analytics": {"trackingId": "G-BENCH"}, "state-machine-history": {"transitionActionName": "bench", "actionName": "bench", "entityName": "order"},
    "app-administration-snippet": {"value": "{}"}, "customer-recovery": {"hash": None}, "document-base-config-sales-channel": {"documentTypeId": "@document-type"},
    "customer-wishlist": {"customerId": "@free:customer"},
    "language": {"translationCodeId": "@!locale", "localeId": "@!locale"}, "log-entry": {"message": "bench", "level": 200, "channel": "bench"},
    "number-range-sales-channel": {"numberRangeId": "@!number-range", "salesChannelId": "@!sales-channel", "numberRangeTypeId": "@number-range-type"}, "order-delivery-position": {"price": AMOUNT},
    "order-transaction-capture-refund-position": {"quantity": 1}, "order": {"price": CART, "shippingCosts": AMOUNT, "orderNumber": None},
    # An app takes over its integration, so it must never be the one of the connection.
    "app": {"integrationId": "@!integration", "active": True, "configurable": False, "path": "custom/apps/bench"},
    "app-payment-method": {"appName": "bench"}, "app-shipping-method": {"appName": "bench"},
    "cms-block": {"type": "text", "position": 9}, "cms-page": {"type": "landingpage", "name": "Bench"}, "cms-section": {"type": "default", "position": 9},
    "cms-slot": {"type": "text", "slot": "content"}, "country": {"addressFormat": [["address/first_name"]]}, "currency": {"isoCode": "XTS", "symbol": "¤", "shortName": "XTS"},
    "country-state": {"shortCode": "XX-X"}, "custom-field": {"type": "text"}, "custom-field-set-relation": {"entityName": "tag"},
    "custom-entity": {"name": "custom_entity_bench", "fields": []}, "delivery-time": {"min": 1, "max": 2, "unit": "day"}, "document": {"config": {"documentNumber": "B-1"}},
    "document-file": {"mediaId": "@free:media", "documentId": "@free:document", "documentFormat": "html"}, "flow": {"eventName": "checkout.order.placed"}, "import-export-log": {"activity": "import", "state": "progress", "records": 0, "config": {}},
    "import-export-profile": {"sourceEntity": "product", "fileType": "text/csv", "delimiter": ";", "enclosure": '"', "mapping": []}, "locale": {"code": "en-NL", "territory": "Bench"},
    "measurement-display-unit": {"default": False, "type": "length", "factor": 2, "precision": 1}, "newsletter-recipient": {"status": "optIn"},
    "number-range": {"typeId": "@number-range-type", "pattern": "B{n}", "start": 1}, "number-range-state": {"lastValue": 1}, "order-line-item": {"price": AMOUNT, "children": [], "states": [], "type": "custom", "quantity": 1},
    "order-delivery": {"shippingCosts": AMOUNT}, "order-line-item-download": {"accessGranted": False}, "plugin": {"baseClass": "Bench\\Bench", "autoload": {"psr-4": {}}, "version": "1.0.0", "composerName": None},
    "product": {"stock": 3}, "product-export": {"encoding": "UTF-8", "fileFormat": "csv", "generateByCronjob": False, "interval": 0, "salesChannelId": "@sales-channel"},
    "product-search-config": {"andLogic": True, "minSearchLength": 2, "languageId": "@free:language"}, "product-search-config-field": {"field": "bench", "tokenize": False, "searchable": False, "ranking": 1},
    "product-sorting": {"key": None, "fields": [{"field": "product.name", "order": "asc", "priority": 1, "naturalSorting": 0}], "priority": 1}, "product-search-keyword": {"productId": "@product", "ranking": 1},
    "product-stream-filter": {"type": "equals", "field": "active", "value": "1"}, "product-visibility": {"productId": "@free:product", "visibility": 30}, "promotion-discount": {"scope": "cart", "type": "percentage", "value": 5, "considerAdvancedRules": False},
    "promotion-discount-prices": {"price": 5}, "promotion-setgroup": {"packagerKey": "COUNT", "sorterKey": "PRICE_ASC", "value": 1}, "rule-condition": {"type": "andContainer"},
    "sales-channel": {"languages": "@[language]", "currencies": "@[currency]", "accessKey": None, "homeEnabled": False, "maintenance": False}, "sales-channel-file": {"fileFamily": "agentic", "fileName": "bench.txt", "enabled": False},
    "scheduled-task": {"scheduledTaskClass": "Bench", "runInterval": 9999, "defaultRunInterval": 9999, "status": "inactive"}, "script": {"script": "{# bench #}", "hook": "bench"},
    "seo-url": {"routeName": "frontend.detail.page", "pathInfo": None, "seoPathInfo": None, "foreignKey": "@product"}, "seo-url-template": {"entityName": "product", "routeName": "frontend.detail.page"},
    "shipping-method-price": {"quantityStart": 1}, "system-config": {"configurationKey": None, "configurationValue": 1}, "tax-provider": {"identifier": "bench", "priority": 1},
    "tax-rule-type": {"position": 1}, "user-config": {"key": None, "value": []}, "webhook": {"eventName": "checkout.order.placed", "url": "https://example.com/hook"},
    "webhook-event-log": {"eventName": "tag.written", "deliveryStatus": "success", "url": "https://example.com/hook", "webhookName": "bench"},
    "product-price": {"ruleId": "@rule", "quantityStart": 90}, "notification": {"status": "info"}, "mail-template-type": {"technicalName": None}, "integration": {"accessKey": None, "secretAccessKey": None},
    "state-machine-transition": {"actionName": None}, "user": {"username": None, "email": None, "password": None}, "customer": {"groupId": "@customer-group", "email": None},
    "product-document": {"mediaId": "@media"}, "landing-page": {"url": None, "salesChannels": "@[sales-channel]"}, "promotion-individual-code": {"code": None}, "media-default-folder": {"entity": "bench"},
    "snippet": {"translationKey": None, "author": "bench"}, "product-keyword-dictionary": {"keyword": None}, "sales-channel-domain": {"url": None}, "payment-method": {"technicalName": None},
    "shipping-method": {"technicalName": None}, "media-thumbnail": {"mediaThumbnailSizeId": "@media-thumbnail-size"},
}


def unique():
    return "bench" + uuid.uuid4().hex[:12]


class Samples:
    def __init__(self, read):
        """`read(entity)` returns the first records of an entity, or none."""
        self.read = read
        self.known = {}

    def first(self, entity):
        if entity not in self.known:
            self.known[entity] = self.read(entity)
        # The oldest one. Others may belong to a check that runs in parallel.
        rows = sorted(self.known[entity], key=lambda row: row.get("createdAt") or "")
        return rows[0]["id"] if rows else None

    def value(self, entity, key, kind):
        special = SPECIAL.get(entity, {})
        if key in special:
            value = special[key]
            if value is None:
                word = unique()
                return {"url": "https://" + word + ".example.com" if entity != "landing-page" else word, "email": word + "@example.com",
                    "accessKey": ("SWUA" if entity == "user-access-key" else "SWIA" if entity == "integration" else "SWSC") + word.upper()[:22].ljust(22, "X"),
                    "password": word + word}.get(key, word)
            if value == "@!integration":
                rows = self.read("integration")
                return next((r["id"] for r in rows if r["label"].startswith("bench-app")), None)
            if isinstance(value, str) and value.startswith("@free:"):
                # A record that this entity does not use yet, because the pair must be unique.
                used = {r[key] for r in self.read(entity)}
                rows = [r for r in self.read(value[6:]) if not str(r.get("firstName") or r.get("productNumber") or r.get("name")).startswith("bench")]
                return next((r["id"] for r in rows if r["id"] not in used), None)
            if isinstance(value, str) and value.startswith("@!"):
                # A record that nothing else in this shop refers to.
                rows = [r for r in self.read(value[2:]) if not any(str(r.get(k)).startswith("bench") for k in ("name", "productNumber"))]
                return rows[-1]["id"] if rows else None
            if isinstance(value, str) and value.startswith("@["):
                return [{"id": self.first(value[2:-1])}]
            if isinstance(value, str) and value.startswith("@"):
                return self.first(value[1:])
            return value
        if key.endswith("Id"):
            target = TARGETS.get(key)
            if target is None:
                target = "".join("-" + c.lower() if c.isupper() else c for c in key[:-2])
            return self.first(target)
        if VALUES.get(key) is not None:
            return VALUES[key]
        return {"integer": 1, "number": 1.5, "boolean": False, "array": [], "object": {}}.get(kind) if kind != "string" else unique()

    def record(self, entity):
        """Returns (payload, names of references the shop has no record for)."""
        spec = dict(ENTITIES[entity]["required"])
        keys = [*spec, *[k for k in SPECIAL.get(entity, {}) if k not in spec]]
        record = {key: self.value(entity, key, spec.get(key, "string")) for key in keys}
        missing = [k for k, v in record.items() if v is None and k.endswith("Id")]
        return {k: v for k, v in record.items() if v is not None}, missing
