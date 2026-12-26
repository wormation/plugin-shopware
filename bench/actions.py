"""Checks for all operations beyond plain records. Called by live.py."""

import json
import uuid

import bench

TEXT = "Grüße aus Wormation"


def run(live):
    check, first = live.action, live.samples.first

    def get(path):
        status, answer = bench.shop("GET", path, access=live.access)
        return answer if status == 200 else {}

    def post(path, body):
        return bench.shop("POST", path, body, live.access)

    def one(items):
        return len(items) == 1

    def some(items):
        return len(items) > 0

    live.samples.known.clear()
    channels = get("/sales-channel?limit=50&associations[domains][]=")["data"]
    storefront = next(c for c in channels if c["name"] == "Storefront")["id"]

    # Shop information
    for operation in ("version", "shopConfig", "health", "systemHealth", "isSso", "ssoConfig", "mcpCapabilities", "messageStats"):
        check("info", operation, verify=one)
    for operation in ("routes", "openapi", "mcpTools", "queueSize", "events", "flowActions", "uneceCodes"):
        check("info", operation, verify=some)
    check("info", "checkEmail", {"checkEmail": "ada@example.com"}, verify=one)

    # Orders, payments and deliveries, through the names of the transitions
    orders = [o for o in get("/order?limit=100&sort=orderNumber&filter[0][type]=equals&filter[0][field]=stateMachineState.technicalName&filter[0][value]=open"
        "&associations[transactions][]=&associations[deliveries][]=&associations[addresses][]=&associations[orderCustomer][]=")["data"] if o["transactions"] and o["deliveries"]]
    order = orders[-1]
    check("statemachine", "readTransitions", {"entityName": "order", "entityId": order["id"]}, verify=some)
    check("order", "changeOrderStatus", {"recordId": order["id"], "transition": "process", "sendMail": "false"}, verify=one)
    check("statemachine", "changeState", {"entityName": "order", "entityId": order["id"], "transition": "complete"}, verify=one)
    check("payment", "changePaymentStatus", {"recordId": order["transactions"][0]["id"], "transition": "paid", "sendMail": "false"}, verify=one)
    check("delivery", "changeDeliveryStatus", {"recordId": order["deliveries"][0]["id"], "transition": "ship", "sendMail": "false"}, verify=one)
    customer = order["orderCustomer"]["customerId"]
    address = get(f"/customer-address?limit=1&filter[0][type]=equals&filter[0][field]=customerId&filter[0][value]={customer}")["data"]
    mapping = [{"customerAddressId": address[0]["id"], "type": "billing"}] if address else []
    check("order", "changeOrderAddresses", {"recordId": order["id"], "addressMapping": json.dumps(mapping)})
    check("payment", "refundPayment", {"recordId": first("order-transaction-capture-refund"), "confirm_refundPayment": "refundPayment"})

    # Documents. Documents V2 needs the address of the shop.
    company = {"core.basicInformation.companyName": "Bench", "core.basicInformation.companyStreet": "Road 1", "core.basicInformation.companyZipcode": "10115",
        "core.basicInformation.companyCity": "Berlin", "core.basicInformation.companyCountryId": first("country")}
    post("/_action/system-config", company)
    invoice = {"orderId": order["id"], "documentTypeName": "delivery_note"}
    made = check("document", "createDocument", {**invoice, "fileType": "pdf"}, verify=one)
    check("document", "documentTypesV2", verify=one)
    check("document", "createDocumentV2", {**invoice, "formats": "pdf", "deliveryDate": "2027-01-15"}, verify=some)
    check("document", "previewDocumentV2", {**invoice, "previewFormat": "html", "deliveryDate": "2027-01-15"}, verify=some)
    kind = get("/number-range-type?limit=1&filter[0][type]=equals&filter[0][field]=technicalName&filter[0][value]=document_invoice")["data"][0]["id"]
    check("document", "patternCollisions", {"numberRangeTypeId": kind, "pattern": "{n}"})
    document = made[0].get("documentId") if made else first("document")
    download = {"credential": live.credential, "resource": "document", "operation": "downloadDocument", "documentId": document}
    check("download", "downloadDocument", {"documentId": document}, verify=lambda i: i[0]["binary"]["size"] > 1000)
    check("download", "downloadDocumentV2", {"documentId": document, "format": "pdf"})

    # Media: from content and from a file of an earlier step
    word = uuid.uuid4().hex[:8]
    text = {"fileContent": TEXT, "contentEncoding": "text", "extension": "txt"}
    file = check("media", "mediaFromContent", {**text, "fileName": "text-" + word}, verify=one)
    media = file[0]["id"] if file else first("media")
    check("media", "mediaFromUrl", {"sourceUrl": "https://wormation.com/assets/workflow-editor.webp", "fileName": "url-" + word})
    check("media", "linkMedia", {"sourceUrl": "https://wormation.com/assets/workflow-editor.webp", "fileName": "link-" + word, "mimeType": "image/webp"})
    linked = [m["id"] for m in get("/media?limit=5&sort=-createdAt")["data"] if (m.get("url") or "").startswith("https://wormation.com")]
    external = linked[0] if linked else media
    check("media", "addThumbnails", {"recordId": external, "thumbnails": json.dumps([{"url": "https://wormation.com/assets/workflow-editor.webp", "width": 200, "height": 200}])})
    check("media", "deleteThumbnails", {"recordId": external, "confirm_deleteThumbnails": "deleteThumbnails"})
    check("media", "presignUpload", {"fileName": "sign-" + word, "extension": "txt", "mimeType": "text/plain", "fileSize": "5"})
    check("media", "finalizeUpload", {"recordId": media, "fileName": "sign-" + word, "extension": "txt", "uploadPath": "media/x.txt", "mimeType": "text/plain"})
    check("media", "prepareDownload", {"recordId": media})
    # The first bytes of an MP4 file are enough for Shopware to treat it as a video.
    video = check("media", "mediaFromContent", {"fileContent": "AAAAGGZ0eXBpc29tAAACAGlzb21tcDQyAAAACGZyZWU=", "contentEncoding": "base64", "extension": "mp4", "fileName": "video-" + word})
    cover = next((m["id"] for m in get("/media?limit=300")["data"] if (m.get("mimeType") or "").startswith("image/")), None)
    check("media", "setVideoCover", {"recordId": video[0]["id"] if video else media, "coverMediaId": cover})
    check("media", "setVideoCaptions", {"recordId": media, "captions": "[]"})
    check("media", "readCaptions", {"recordId": media})
    check("media", "convertCaptions", {"recordId": media})
    check("download", "downloadMedia", {"mediaId": media}, verify=one)
    before = [(live.kind("download"), download)]
    pdf = {"extension": "pdf", "mimeType": "application/pdf"}
    check("upload", "uploadMedia", {**pdf, "fileName": "file-" + word}, before)
    check("upload", "replaceMedia", {**pdf, "fileName": "file2-" + word, "mediaId": media}, before)
    record = post("/document?_response=detail", {"id": uuid.uuid4().hex, "documentTypeId": first("document-type"), "orderId": order["id"], "static": True, "fileType": "pdf", "deepLinkCode": word * 4, "config": {"documentNumber": word}})[1]
    static = record["data"]["id"] if isinstance(record, dict) else document
    check("upload", "uploadDocument", {**pdf, "fileName": "doc-" + word, "documentId": static}, before)
    check("upload", "uploadDocumentV2", {**pdf, "fileName": "docv2-" + word, "orderId": order["id"], "documentTypeName": "invoice", "format": "pdf", "documentNumber": word + "-2"}, before)

    # Customers
    check("customer", "companyNameFields")
    check("customer", "convertGuest", {"recordId": guest(live, customer)})
    check("customer", "impersonationToken", {"recordId": customer, "customerChannelId": storefront, "confirm_impersonationToken": "impersonationToken"}, verify=one)

    # Mail. The ddev shop delivers to its local Mailpit only.
    mail = {"recipients": '{"ada@example.com":"Ada"}', "mailChannelId": storefront, "mailHtml": "<p>{{ word }}</p>", "mailPlain": "{{ word }}", "mailSubject": "Bench", "senderName": "Bench", "templateData": json.dumps({"word": word})}
    order_mail = get("/mail-template?limit=1&filter[0][type]=equals&filter[0][field]=mailTemplateType.technicalName&filter[0][value]=order_confirmation_mail")["data"][0]["id"]
    entities = {"mailEntities": json.dumps({"order": order["id"]})}
    check("mail", "sendMail", mail, verify=one)
    check("mail", "sendTemplate", {**mail, **entities, "mailTemplateId": order_mail})
    check("mail", "validateMail", {"mailHtml": "<p>{{ 'a'|upper }}</p>", "mailPlain": "Text"}, verify=one)
    check("mail", "buildMail", {"mailHtml": "<p>{{ word }}</p>", "templateData": json.dumps({"word": word})}, verify=lambda i: word in json.dumps(i))
    check("mail", "simulateMail", {"mailChannelId": storefront, "templateParts": '{"subject":"Order {{ order.orderNumber }}"}', "eventName": "checkout.order.placed"})
    check("mail", "previewMail", {"mailChannelId": storefront, "mailTemplateId": order_mail, **entities})
    check("mail", "mailVariables", {"eventName": "checkout.order.placed"}, verify=some)

    # Number ranges
    check("numberrange", "reserveNumber", {"numberType": "order", "salesChannelId": storefront, "previewOnly": True}, verify=one)
    number = get("/number-range?limit=1")["data"][0]
    check("numberrange", "previewPattern", {"recordId": number["id"], "pattern": "B{n}"}, verify=one)

    # Sales channels and themes
    files = {"recordId": storefront, "fileFamily": "agentic"}
    check("saleschannel", "listFiles", files)
    names = json.dumps(get(f"/_action/sales-channel-file/agentic/{storefront}"))
    name = "llms.txt" if "llms.txt" in names else "agents.md"
    check("saleschannel", "readFile", {**files, "publicFileName": name})
    check("saleschannel", "previewFile", {**files, "publicFileName": name})
    check("saleschannel", "assignProducts", {"recordId": storefront, "productIds": first("product")})
    theme = first("theme")
    for operation, extra in (
        ("readThemeConfig", {}),
        ("readThemeFields", {}),
        ("updateThemeConfig", {"themeConfig": '{"config":{"sw-color-brand-primary":{"value":"#0042a0"}}}'}),
        ("assignTheme", {"salesChannelId": storefront}),
        ("resetTheme", {"confirm_resetTheme": "resetTheme"}),
    ):
        check("theme", operation, {"recordId": theme, **extra})

    # System settings, translations, consents
    page = '{"core.listing.productsPerPage":24}'
    check("system", "saveSettings", {"settings": page}, verify=one)
    check("system", "saveSettingsBatch", {"settingsBatch": '{"null":' + page + "}"}, verify=one)
    check("system", "readSettings", {"domain": "core.listing"}, verify=lambda i: i[0]["core.listing.productsPerPage"] == 24)
    check("system", "checkSettings", {"domain": "core.listing"}, verify=one)
    check("system", "settingsSchema", {"domain": "core.listing"}, verify=some)
    check("system", "settingsSchemaOld", {"domain": "core.listing"}, verify=some)
    check("system", "listConsents")
    for operation in ("acceptConsent", "revokeConsent"):
        check("system", operation, {"consent": "backend_data", "confirm_" + operation: operation})
    check("system", "readNotifications", {"maxEntries": "5"})
    check("localization", "listTranslations", verify=some)
    check("localization", "translationMeta")
    check("localization", "installTranslations", {"locales": "fr-FR"})
    check("localization", "updateTranslations")
    check("localization", "deleteTranslation", {"locale": "fr-FR", "confirm_deleteTranslation": "deleteTranslation"})

    # Apps and access. An integration is neither an app nor a signed-in user.
    integration = next(r["id"] for r in live.read("integration") if r["label"].startswith("bench-app"))
    allow = {"allowlist": '{"tools":[],"resources":null,"prompts":null}'}
    check("access", "integrationMcp", {"recordId": integration, **allow})
    check("access", "userMcp", {"recordId": first("user"), **allow})
    check("access", "logoutUser", {"confirm_logoutUser": "logoutUser"})
    check("access", "inviteUser", {"invitation": json.dumps({"email": word + "@example.com", "localeId": first("locale")})})
    check("app", "requestedPrivileges")
    check("app", "acceptedPrivileges", {"appName": "bench"})
    check("app", "managePrivileges", {"appName": "bench", "accept": "product:read", "confirm_managePrivileges": "managePrivileges"})
    check("app", "rotateSecret", {"confirm_rotateSecret": "rotateSecret"})
    check("app", "verifyShop", {"runId": word, "verifyToken": word})
    domain = next(d for c in channels for d in c["domains"])
    comparison = {"productStreamId": first("product-stream"), "salesChannelId": domain["salesChannelId"], "salesChannelDomainId": domain["id"], "currencyId": domain["currencyId"],
        "includeVariants": False, "encoding": "UTF-8", "fileFormat": "csv", "fileName": "feed.csv", "accessKey": word, "headerTemplate": "id", "bodyTemplate": "id", "footerTemplate": ""}
    check("merchandising", "validateExport", {"comparison": json.dumps(comparison)}, verify=one)

    # Maintenance
    counter = {"pool": "user_activity", "cluster": "bench", "counterKey": "key"}
    check("maintenance", "incrementCounter", counter, verify=one)
    check("maintenance", "readCounters", {"pool": "user_activity", "cluster": "bench"}, verify=some)
    check("maintenance", "decrementCounter", counter, verify=one)
    check("maintenance", "resetCounters", {**counter, "confirm_resetCounters": "resetCounters"}, verify=one)
    check("maintenance", "deleteCounters", {"pool": "user_activity", "cluster": "bench", "counterKeys": "key", "confirm_deleteCounters": "deleteCounters"}, verify=one)
    check("maintenance", "cacheInfo", verify=one)
    check("maintenance", "iterateIndexer", {"indexer": "unit.indexer"})
    for operation in ("indexProducts", "runIndexing", "runIndexers", "clearCacheDelayed", "cleanupCache", "clearContainerCache", "clearCache"):
        extra = {"skipIndexers": "product.indexer"} if operation == "runIndexers" else {}
        extra = {"indexIds": first("product")} if operation == "indexProducts" else extra
        check("maintenance", operation, {"confirm_" + operation: operation, **extra})
    check("maintenance", "taskInterval", verify=one)
    check("maintenance", "runTasks", verify=one)
    check("maintenance", "consumeMessages", {"receiver": "async"}, verify=one)

    # Sync and own requests
    tag = uuid.uuid4().hex
    check("sync", "upsert", {"syncEntity": "tag", "records": json.dumps([{"id": tag, "name": "Bench " + word}])}, verify=one)
    check("request", "get", {"path": "/tag/" + tag}, verify=lambda i: i[0]["data"]["id"] == tag)
    check("request", "patch", {"path": "/tag/" + tag, "requestBody": '{"name":"Changed"}'}, verify=one)
    check("sync", "remove", {"syncEntity": "tag", "records": json.dumps([{"id": tag}]), "confirm_remove": "remove"}, verify=one)
    operations = [{"action": "upsert", "entity": "tag", "payload": [{"id": tag, "name": "Again"}]}]
    check("sync", "syncCustom", {"syncOperations": json.dumps(operations)}, verify=one)
    check("request", "delete", {"path": "/tag/" + tag, "confirm_delete": "delete"}, verify=one)
    check("request", "post", {"path": "/search/product", "requestBody": '{"limit":1}'}, verify=one)
    check("request", "put", {"path": "/tag"})


def guest(live, customer):
    """Turn a copy of a customer into a guest account."""
    record = bench.shop("GET", "/customer/" + customer, access=live.access)[1]["data"]
    payload, _ = live.samples.record("customer")
    address = uuid.uuid4().hex
    payload.update(id=uuid.uuid4().hex, guest=True, groupId=record["groupId"], languageId=record["languageId"], salesChannelId=record["salesChannelId"], defaultShippingAddressId=address,
        defaultBillingAddress={"id": address, "firstName": "A", "lastName": "B", "street": "Road 1", "city": "Berlin", "countryId": live.samples.first("country")})
    payload.pop("defaultBillingAddressId", None)
    status, answer = bench.shop("POST", "/customer", payload, live.access)
    if status != 204:
        raise RuntimeError(f"guest: {status} {answer}")
    return payload["id"]
