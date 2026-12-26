use crate::config::Config;
use crate::run::{Client, Run};
use crate::{Shopware, host, registry, reply, select};
use serde_json::{Map, Value, json};
use std::cell::RefCell;
use std::collections::BTreeSet;
use wormation_plugin_sdk::guest_v3::exports::wormation::node::node::Guest;

const BASE: &str = "https://shop.example/sub/api";
const ID: &str = "0189c1f2a3b4c5d6e7f8091a2b3c4d5e";
const NEW: &str = "aaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa";
const SECOND: &str = "bbbbbbbbbbbb4bbb8bbbbbbbbbbbbbbb";

type Answer = Result<(u16, String), String>;

struct Mock {
    answers: RefCell<Vec<Answer>>,
    sent: RefCell<Vec<host::HttpRequest>>,
}

impl Mock {
    fn new(answers: Vec<Answer>) -> Self {
        let mut answers = answers;
        answers.reverse();
        Self {
            answers: RefCell::new(answers),
            sent: RefCell::default(),
        }
    }
    fn next(&self, req: &host::HttpRequest) -> Answer {
        self.sent.borrow_mut().push(req.clone());
        self.answers
            .borrow_mut()
            .pop()
            .unwrap_or(Ok((200, r#"{"data":[]}"#.into())))
    }
}

impl Client for Mock {
    fn fetch(&self, req: &host::HttpRequest) -> Result<host::HttpResponse, String> {
        let (status, body) = self.next(req)?;
        Ok(host::HttpResponse {
            status,
            headers: vec![
                ("Content-Type".into(), "application/json".into()),
                ("Set-Cookie".into(), "private".into()),
            ],
            body: body.into_bytes(),
        })
    }
    fn download(&self, req: &host::HttpRequest) -> Result<String, String> {
        self.next(req).map(|(_, body)| body)
    }
    fn upload(
        &self,
        req: &host::HttpRequest,
        metadata: &str,
    ) -> Result<host::HttpResponse, String> {
        assert_eq!(
            serde_json::from_str::<Value>(metadata).unwrap()["format"],
            "raw"
        );
        assert!(req.body.is_none());
        self.fetch(req)
    }
    fn random(&self) -> Result<String, String> {
        Ok(format!("{NEW}{SECOND}"))
    }
}

fn node(kind: &str) -> &'static registry::Node {
    registry::NODES
        .iter()
        .find(|n| n.kind == format!("shopware.{kind}"))
        .unwrap()
}

/// Mirrors the host: only expression fields render, and JSON templates are parsed.
fn run(kind: &str, mut config: Value, mock: &Mock) -> Result<Vec<Value>, String> {
    let node = node(kind);
    let form: Value = serde_json::from_str(node.form).unwrap();
    let routes: Value = serde_json::from_str(node.routes).unwrap();
    config["credential"] = json!({"type":"connection","url":BASE});
    let render = |name: &str| -> Result<Value, String> {
        let field = form["fields"]
            .as_array()
            .unwrap()
            .iter()
            .find(|f| f["name"] == name && f["expression"] == true)
            .ok_or("not a declared expression field")?;
        let value = config[name].clone();
        if field["jsonTemplate"] == true
            && let Some(text) = value.as_str()
        {
            return serde_json::from_str(text).map_err(|_| "invalid JSON template".into());
        }
        Ok(value)
    };
    let selected = select(&config, &routes)?;
    let settings = Config {
        raw: &config,
        render: &render,
    };
    let run = Run {
        base: &selected.base,
        config: &settings,
        routes: &routes,
        client: mock,
    };
    let items = match selected.action {
        Some(route) => run.action(route, selected.operation),
        None => run.entity(selected.resource, selected.operation),
    }?;
    Ok(items
        .iter()
        .map(|i| serde_json::from_str(i).unwrap())
        .collect())
}

fn query(req: &host::HttpRequest) -> Vec<(String, String)> {
    url::Url::parse(&req.url)
        .unwrap()
        .query_pairs()
        .into_owned()
        .collect()
}

fn has(req: &host::HttpRequest, key: &str, value: &str) -> bool {
    query(req).iter().any(|(k, v)| k == key && v == value)
}

fn body(req: &host::HttpRequest) -> Value {
    serde_json::from_slice(req.body.as_ref().unwrap()).unwrap()
}

fn header<'a>(req: &'a host::HttpRequest, name: &str) -> Option<&'a str> {
    req.headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

/// Fill every visible field of an operation with a valid value.
fn fill(kind: &str, resource: &str, operation: &str) -> Value {
    let form: Value = serde_json::from_str(node(kind).form).unwrap();
    let routes: Value = serde_json::from_str(node(kind).routes).unwrap();
    let mut conversions = Map::new();
    let route = &routes["actions"][operation];
    let entity = &routes["entities"][resource];
    for list in [
        &route["q"],
        &route["b"],
        &entity["g"],
        &entity["address"],
        &json!(
            route["params"]
                .as_object()
                .map(|p| p.values().cloned().collect::<Vec<_>>())
        ),
    ] {
        for field in list.as_array().into_iter().flatten() {
            if let Some(name) = field[1].as_str() {
                conversions.insert(name.into(), field[2].clone());
            }
        }
    }
    let mut config = json!({"resource": resource, "operation": operation});
    if resource.is_empty() {
        config.as_object_mut().unwrap().remove("resource");
    }
    for field in form["fields"].as_array().unwrap() {
        let name = field["name"].as_str().unwrap();
        let visible = field["showIf"].as_object().is_none_or(|conditions| {
            conditions.iter().all(|(key, values)| {
                let actual = match &config[key] {
                    Value::Null => "false".into(),
                    Value::String(s) => s.clone(),
                    v => v.to_string(),
                };
                values.as_array().unwrap().contains(&json!(actual))
            })
        });
        if !visible
            || matches!(
                name,
                "resource" | "operation" | "moreOptions" | "useRawData"
            )
        {
            continue;
        }
        config[name] = match (field["type"].as_str().unwrap(), conversions.get(name)) {
            ("select", _) if name == "contentEncoding" => json!("text"),
            ("select", _) => {
                let options = field["options"].as_array().unwrap();
                options.last().unwrap()["value"].clone()
            }
            ("boolean", _) => false.into(),
            ("keyValue", _) => json!([{"name":"custom","value":"a b"}]),
            ("code", _) if name.starts_with("json_") => json!(r#"{"customFields":{"a":1}}"#),
            ("code", _) => match name {
                "addressMapping" | "thumbnails" | "captions" | "records" | "syncOperations"
                | "aggregationJson" => json!(r#"[{"id":"x"}]"#),
                "mailHtml" => json!("<p>{{ order.orderNumber }}</p>"),
                _ => json!(r#"{"key":"value"}"#),
            },
            (_, Some(c)) => match c.as_str().unwrap() {
                "id" => json!(ID),
                "ids" => json!(format!("{ID}, {ID}")),
                "int" | "num" => json!("7"),
                "list" => json!("one, two"),
                "entity" => json!("product-price"),
                _ => json!("value"),
            },
            _ => match name {
                "recordId" | "newId" | "orderId" | "priceCurrencyId" | "documentId" | "mediaId" => {
                    json!(ID)
                }
                "limit" => json!("20"),
                "grossPrice" => json!("11.9"),
                "netPrice" | "taxPercent" => json!("10"),
                "path" => json!("/_action/custom/run"),
                "extension" => json!("txt"),
                _ => json!("value"),
            },
        };
    }
    config
}

#[test]
fn every_schema_endpoint_is_requested_as_documented() {
    let spec: Value = serde_json::from_str(include_str!("../spec/endpoints.json")).unwrap();
    let mut operations = 0;
    let mut excluded = 0;
    for (line, endpoint) in include_str!("../operations.jsonl")
        .lines()
        .zip(spec["endpoints"].as_array().unwrap())
    {
        let row: Value = serde_json::from_str(line).unwrap();
        assert_eq!(row["path"], endpoint["path"]);
        if row["excluded"].is_string() {
            excluded += 1;
            continue;
        }
        operations += 1;
        for mapping in row["operations"].as_array().unwrap() {
            let kind = mapping[0]
                .as_str()
                .unwrap()
                .strip_prefix("shopware.")
                .unwrap();
            let resource = mapping[1].as_str().unwrap_or_default();
            let operation = mapping[2].as_str().unwrap();
            let name = format!("{kind}.{resource}.{operation}");
            let config = fill(kind, resource, operation);
            let record = format!(
                r#"{{"data":{{"id":"{ID}","deepLinkCode":"link"}},"aggregations":{{"result":{{"count":1}}}},"errors":[]}}"#
            );
            let file = r#"{"status":200,"headers":{},"binary":{"id":"file","size":1}}"#;
            // A download reads the record first, unless the path needs nothing from it.
            let direct = operation == "downloadDocumentV2";
            let answers = match (kind, direct) {
                ("download", true) => vec![Ok((200, file.into()))],
                ("download", false) => vec![Ok((200, record.clone())), Ok((200, file.into()))],
                _ => vec![Ok((200, record.clone())), Ok((200, record))],
            };
            let mock = Mock::new(answers);
            run(kind, config, &mock).unwrap_or_else(|e| panic!("{name}: {e}"));
            let sent = mock.sent.borrow();
            let req = sent.last().unwrap();
            assert_eq!(req.method, row["method"].as_str().unwrap(), "{name}");

            let url = url::Url::parse(&req.url).unwrap();
            let actual: Vec<_> = url
                .path()
                .strip_prefix("/sub/api/")
                .unwrap()
                .split('/')
                .collect();
            let expected: Vec<_> = row["path"].as_str().unwrap()[1..].split('/').collect();
            assert_eq!(actual.len(), expected.len(), "{name}");
            for (a, e) in actual.iter().zip(&expected) {
                assert!(
                    e.starts_with('{') && !a.is_empty() || a == e,
                    "{name}: {a} {e}"
                );
            }

            // Lists use the documented criteria keys, everything else its own parameters.
            let allowed: BTreeSet<_> = endpoint["query"]
                .as_array()
                .unwrap()
                .iter()
                .map(|p| p[0].as_str().unwrap())
                .chain([
                    "limit",
                    "page",
                    "sort",
                    "term",
                    "filter",
                    "associations",
                    "includes",
                    "fields",
                ])
                .chain(["_response"])
                .collect();
            let used: BTreeSet<_> = query(req)
                .iter()
                .map(|(k, _)| k.split('[').next().unwrap().to_owned())
                .collect();
            for key in &used {
                assert!(allowed.contains(key.as_str()), "{name}: query {key}");
            }
            for parameter in endpoint["query"].as_array().unwrap() {
                let key = parameter[0].as_str().unwrap();
                assert!(
                    parameter[1] != true || used.contains(key),
                    "{name}: missing {key}"
                );
            }

            let spec = &endpoint["body"];
            assert!(header(req, "accept").is_some(), "{name}");
            if operation == "indexProducts" {
                assert_eq!(body(req), json!({"ids": ["one", "two"]}));
            }
            if kind == "upload" || spec.is_null() || operation == "mediaFromContent" {
                continue;
            }
            if let Some(bytes) = &req.body {
                let sent: Value = serde_json::from_slice(bytes).unwrap();
                assert_eq!(sent.is_array(), spec["root"] == "array", "{name}");
                let object = if sent.is_array() { &sent[0] } else { &sent };
                if config_has_root(kind, operation) || resource_body(operation) {
                    continue;
                }
                for key in object.as_object().unwrap().keys() {
                    assert!(
                        spec["keys"].as_array().unwrap().contains(&json!(key)),
                        "{name}: body {key}"
                    );
                }
                for key in spec["required"].as_array().unwrap() {
                    assert!(
                        object.get(key.as_str().unwrap()).is_some(),
                        "{name}: missing body {key}"
                    );
                }
            } else {
                assert!(spec["required"].as_array().unwrap().is_empty(), "{name}");
            }
        }
    }
    assert_eq!((operations, excluded), (1104, 11));
}

fn config_has_root(kind: &str, operation: &str) -> bool {
    let routes: Value = serde_json::from_str(node(kind).routes).unwrap();
    routes["actions"][operation]["root"].is_string()
}

fn resource_body(operation: &str) -> bool {
    matches!(operation, "create" | "update" | "search" | "aggregate")
}

#[test]
fn descriptors_match_the_host_limits() {
    let nodes = Shopware::descriptors();
    assert_eq!(nodes.len(), 32);
    for node in nodes {
        let form: Value = serde_json::from_str(&node.config_schema).unwrap();
        assert!(node.config_schema.len() <= 32 * 1024);
        assert!(form["lookups"].as_object().is_none_or(|l| l.len() <= 16));
        assert_eq!(node.category, "Integrations");
        assert!(!node.automatic_retry);
        for field in form["fields"].as_array().unwrap() {
            assert_ne!(field["name"], "credential");
            assert!(field["type"] != "select" || !field["options"].as_array().unwrap().is_empty());
            // Nobody should start a write by accident.
            assert!(field["name"] != "operation" || field.get("default").is_none());
        }
        let mut plain = form.clone();
        if let Some(lookups) = plain.as_object_mut().unwrap().remove("lookups") {
            for (name, lookup) in lookups.as_object().unwrap() {
                plain = wormation_plugin_sdk::forms::with_lookup(plain, name, lookup.clone())
                    .unwrap_or_else(|e| panic!("{}.{name}: {e}", node.kind));
            }
        } else {
            plain = wormation_plugin_sdk::forms::schema(plain).unwrap();
        }
        assert_eq!(plain, form);
    }
}

fn many(count: usize, start: usize) -> Answer {
    let rows: Vec<_> = (start..start + count)
        .map(|n| json!({"id": n, "name": "Ü"}))
        .collect();
    Ok((200, json!({"total": count, "data": rows}).to_string()))
}

#[test]
fn return_all_reads_every_page_in_a_fixed_order() {
    let mock = Mock::new(vec![many(100, 0), many(100, 100), many(3, 200)]);
    let config = json!({"resource":"product","operation":"getMany","returnAll":true,"limit":"5","sort":"-stock"});
    let items = run("product", config, &mock).unwrap();
    let ids: Vec<_> = items.iter().map(|i| i["id"].as_u64().unwrap()).collect();
    assert_eq!(ids, (0..203).collect::<Vec<_>>());
    let sent = mock.sent.borrow();
    assert_eq!(sent.len(), 3);
    for (index, req) in sent.iter().enumerate() {
        assert!(has(req, "page", &(index + 1).to_string()));
        assert!(has(req, "limit", "100") && has(req, "sort", "-stock,id"));
    }
}

#[test]
fn return_all_stops_at_the_documented_limit() {
    let mock = Mock::new((0..101).map(|n| many(1, n)).collect());
    let config = json!({"resource":"tag","operation":"getMany","returnAll":true,"moreOptions":true,"pageSize":"1"});
    let error = run("property", config, &mock).unwrap_err();
    assert!(error.contains("more than 100 records"), "{error}");
    assert_eq!(mock.sent.borrow().len(), 100);
}

#[test]
fn filters_become_php_query_parameters() {
    let mock = Mock::new(vec![]);
    let config = json!({"resource":"product","operation":"getMany","filterActive":"true","stockBelow":"5","term":"linen",
        "filters":[{"name":"price >=","value":"10"},{"name":"ean !=","value":"x"},{"name":"productNumber in","value":"A, B"},{"name":"","value":"x"}],
        "associations":"cover.media, categories","fields":"name"});
    run("product", config, &mock).unwrap();
    let sent = mock.sent.borrow();
    let req = &sent[0];
    for (key, value) in [
        ("filter[0][type]", "equals"),
        ("filter[0][value]", "1"),
        ("filter[1][type]", "range"),
        ("filter[1][parameters][lt]", "5"),
        ("filter[2][parameters][gte]", "10"),
        ("filter[3][type]", "not"),
        ("filter[3][queries][0][field]", "ean"),
        ("filter[4][type]", "equalsAny"),
        ("filter[4][value]", "A|B"),
        ("associations[cover][associations][media][]", ""),
        ("associations[categories][]", ""),
        ("includes[product][0]", "id"),
        ("includes[product][1]", "name"),
        ("includes[product][2]", "cover"),
        ("sort", "-_score,id"),
        ("term", "linen"),
        ("limit", "50"),
    ] {
        assert!(has(req, key, value), "{key}={value} in {:?}", query(req));
    }
    assert!(
        !query(req)
            .iter()
            .any(|(k, _)| k.starts_with("fields") || k == "filter[5][type]")
    );
}

#[test]
fn product_prices_are_calculated_from_the_entered_rate_only() {
    let base = json!({"resource":"product","operation":"create","productNumber":"A","productName":"B","stock":"3","taxId":ID,"grossPrice":"19.99"});
    let error = run("product", base.clone(), &Mock::new(vec![])).unwrap_err();
    assert!(error.contains("Net price or Tax percentage"));
    let mut config = base;
    config["taxPercent"] = json!("19");
    config["categoryIds"] = json!(ID);
    config["json_product"] = json!(r#"{"name":"ignored","weight":2}"#);
    let mock = Mock::new(vec![Ok((200, json!({"data":{"id":NEW}}).to_string()))]);
    assert_eq!(run("product", config, &mock).unwrap(), [json!({"id": NEW})]);
    let sent = mock.sent.borrow();
    let body = body(&sent[0]);
    assert_eq!(
        body,
        json!({"id":NEW,"productNumber":"A","name":"B","stock":3,"taxId":ID,"weight":2,"categories":[{"id":ID}],
            "price":[{"currencyId":"b7d2554b0ce847cd82f3ac9bd1c0dfca","gross":19.99,"net":16.7983193277,"linked":true}]})
    );
    assert!(has(&sent[0], "_response", "detail"));
}

#[test]
fn a_new_customer_gets_one_address() {
    let config = json!({"resource":"customer","operation":"create","customerNumber":"1","firstName":"Ada","lastName":"Byron","email":"a@b.c",
        "groupId":ID,"customerChannelId":ID,"customerLanguageId":ID,"street":"Road 1","city":"Berlin","countryId":ID});
    let mock = Mock::new(vec![]);
    run("customer", config, &mock).unwrap();
    let sent = mock.sent.borrow();
    let body = body(&sent[0]);
    assert_eq!(
        body["defaultBillingAddress"],
        json!({"id":SECOND,"firstName":"Ada","lastName":"Byron","street":"Road 1","city":"Berlin","countryId":ID})
    );
    assert_eq!(body["defaultShippingAddressId"], SECOND);
}

#[test]
fn status_changes_use_the_transition_action() {
    let mock = Mock::new(vec![Ok((200, r#"{"technicalName":"completed"}"#.into()))]);
    let config = json!({"resource":"order","operation":"changeOrderStatus","recordId":ID,"transition":"complete","sendMail":"false"});
    run("order", config, &mock).unwrap();
    let sent = mock.sent.borrow();
    assert_eq!(
        sent[0].url,
        format!("{BASE}/_action/order/{ID}/state/complete")
    );
    assert_eq!(body(&sent[0]), json!({"sendMail": false}));
}

#[test]
fn deletes_need_a_confirmation_and_return_the_id() {
    let mut config = json!({"resource":"tag","operation":"delete","recordId":ID});
    let mock = Mock::new(vec![Ok((204, String::new()))]);
    assert!(
        run("property", config.clone(), &mock)
            .unwrap_err()
            .contains("Confirm")
    );
    assert!(mock.sent.borrow().is_empty());
    config["confirm_delete"] = json!("delete");
    assert_eq!(
        run("property", config, &mock).unwrap(),
        [json!({"id": ID, "deleted": true})]
    );
}

#[test]
fn options_become_headers_only_where_they_apply() {
    let options = json!({"moreOptions":true,"languageId":ID,"versionId":ID,"inheritance":true,"skipFlows":true,"indexing":"use-queue-indexing"});
    let with = |operation: &str| {
        let mut config = options.clone();
        config["resource"] = json!("tag");
        config["operation"] = json!(operation);
        config["recordId"] = json!(ID);
        config["name"] = json!("x");
        let mock = Mock::new(vec![]);
        run("property", config, &mock).unwrap();
        let sent = mock.sent.borrow();
        sent[0].clone()
    };
    let (read, write) = (with("get"), with("update"));
    assert_eq!(header(&read, "sw-language-id"), Some(ID));
    assert_eq!(header(&read, "sw-inheritance"), Some("1"));
    assert_eq!(header(&read, "sw-skip-trigger-flow"), None);
    assert_eq!(header(&write, "sw-inheritance"), None);
    assert_eq!(header(&write, "sw-skip-trigger-flow"), Some("1"));
    assert_eq!(
        header(&write, "indexing-behavior"),
        Some("use-queue-indexing")
    );
}

#[test]
fn errors_name_the_field_and_the_next_step() {
    let get = json!({"resource":"product","operation":"get","recordId":ID});
    for (status, answer, expected) in [
        (
            400,
            json!({"errors":[{"detail":"This value should not be blank.","source":{"pointer":"/0/taxId"}},{"detail":"This value should not be blank.","source":{"pointer":"/0/price"}}]}),
            "Shopware HTTP 400. taxId: This value should not be blank.; price: This value should not be blank. Check the entered values.",
        ),
        (
            401,
            json!({"errors":[{"title":"Denied"}]}),
            "Shopware HTTP 401. Denied. Check the access key and secret in the connection.",
        ),
        (
            403,
            json!({"errors":[{"detail":r#"{"message":"Missing permissions","missingPrivileges":["product:read"]}"#}]}),
            "Shopware HTTP 403. missing permissions product:read. Allow this in the role of the Shopware integration.",
        ),
        (
            404,
            json!({}),
            "Shopware HTTP 404. Check the Shopware version. It may not have this operation.",
        ),
        (
            412,
            json!({}),
            "Shopware HTTP 412. Check the language or version ID.",
        ),
        (
            429,
            json!({}),
            "Shopware HTTP 429. Shopware limits requests. Wait, then run the step again.",
        ),
        (
            500,
            json!("<html>private</html>"),
            "Shopware HTTP 500. Check the Shopware log. Before you repeat a write, check whether it was saved.",
        ),
        (
            302,
            json!({}),
            "Shopware HTTP 302. Shopware redirected the request. Use the final HTTPS address in the connection.",
        ),
    ] {
        let mock = Mock::new(vec![Ok((status, answer.to_string()))]);
        assert_eq!(run("product", get.clone(), &mock).unwrap_err(), expected);
    }
    let mock = Mock::new(vec![Ok((200, "<html>Shop</html>".into()))]);
    assert!(
        run("product", get, &mock)
            .unwrap_err()
            .contains("API base URL")
    );
}

#[test]
fn a_lost_answer_names_the_record_and_is_not_repeated() {
    let mock = Mock::new(vec![Err("timeout".into())]);
    let config = json!({"resource":"tag","operation":"create","name":"New"});
    let error = run("property", config, &mock).unwrap_err();
    assert!(
        error.contains(NEW) && error.contains("may have been saved"),
        "{error}"
    );
    assert_eq!(mock.sent.borrow().len(), 1);
}

#[test]
fn secrets_never_reach_the_output() {
    let record = json!({"data":[{"id":1,"label":"x","secretAccessKey":"hash","user":{"password":"p","name":"n"}}]}).to_string();
    for raw in [false, true] {
        let mock = Mock::new(vec![Ok((200, record.clone()))]);
        let config = json!({"resource":"integration","operation":"getMany","useRawData":raw});
        let text = json!(run("access", config, &mock).unwrap()).to_string();
        assert!(text.contains("\"name\":\"n\""));
        assert!(!text.contains("hash") && !text.contains("password") && !text.contains("private"));
    }
    let mut value = json!({"hash":"reset","id":1});
    reply::strip(&mut value, true);
    assert_eq!(value, json!({"id": 1}));
}

#[test]
fn raw_data_keeps_one_item_per_request() {
    let mock = Mock::new(vec![many(3, 0)]);
    let config = json!({"resource":"tag","operation":"getMany","useRawData":true});
    let items = run("property", config, &mock).unwrap();
    assert_eq!(items.len(), 1);
    assert_eq!(items[0]["status"], 200);
    assert_eq!(items[0]["body"]["total"], 3);
}

#[test]
fn custom_requests_stay_below_the_base_url() {
    for path in [
        "https://evil.example/x",
        "/../x",
        "//evil.example",
        "/a//b",
        "/product?x=1",
        "/%2e%2e/x",
        "/oauth/token",
        "/api/product",
        "",
    ] {
        let mock = Mock::new(vec![]);
        let config = json!({"operation":"get","path":path});
        assert!(run("request", config, &mock).is_err(), "{path}");
        assert!(mock.sent.borrow().is_empty());
    }
    let mock = Mock::new(vec![Ok((200, r#"[1,{"a":2}]"#.into()))]);
    let config = json!({"operation":"get","path":"custom-entity","requestQuery":[{"name":"limit","value":1}]});
    assert_eq!(
        run("request", config, &mock).unwrap(),
        [json!({"value":1}), json!({"a":2})]
    );
    assert_eq!(
        mock.sent.borrow()[0].url,
        format!("{BASE}/custom-entity?limit=1")
    );
}

#[test]
fn sync_sends_one_operation_and_reports_errors() {
    let mock = Mock::new(vec![Ok((
        200,
        r#"{"data":{"product":["1"]},"deleted":[],"notFound":[]}"#.into(),
    ))]);
    let config = json!({"operation":"upsert","syncEntity":"product","records":r#"[{"id":"1","stock":2}]"#,"moreOptions":true,"indexing":"disable-indexing"});
    assert_eq!(
        run("sync", config, &mock).unwrap()[0]["data"]["product"][0],
        "1"
    );
    let sent = mock.sent.borrow();
    assert_eq!(
        body(&sent[0]),
        json!([{"action":"upsert","entity":"product","payload":[{"id":"1","stock":2}]}])
    );
    assert_eq!(
        header(&sent[0], "indexing-behavior"),
        Some("disable-indexing")
    );
    for records in ["[]", "{}"] {
        let config = json!({"operation":"upsert","syncEntity":"product","records":records});
        assert!(run("sync", config, &Mock::new(vec![])).is_err());
    }
}

#[test]
fn documents_report_partial_errors() {
    let answer = json!({"data":[],"errors":{"order":[{"detail":"No number range"}]}}).to_string();
    let mock = Mock::new(vec![Ok((200, answer))]);
    let config = json!({"resource":"document","operation":"createDocument","orderId":ID,"documentTypeName":"invoice","fileType":"pdf"});
    let error = run("document", config, &mock).unwrap_err();
    assert!(error.contains("No number range"), "{error}");
    assert_eq!(
        body(&mock.sent.borrow()[0]),
        json!([{"orderId":ID,"fileType":"pdf","type":"invoice"}])
    );
}

#[test]
fn a_public_media_download_returns_its_address() {
    let record = json!({"data":{"fileName":"a","fileExtension":"txt","url":"https://shop.example/media/a.txt"}}).to_string();
    let config = json!({"resource":"media","operation":"downloadMedia","mediaId":ID});
    let mock = Mock::new(vec![
        Ok((200, record.clone())),
        Err("file download failed with status 302 Found".into()),
    ]);
    assert_eq!(
        run("download", config.clone(), &mock).unwrap(),
        [json!({"mediaId":ID,"fileName":"a.txt","url":"https://shop.example/media/a.txt"})]
    );
    let file =
        r#"{"status":200,"headers":{"content-type":"text/plain"},"binary":{"id":"f","size":3}}"#;
    let mock = Mock::new(vec![Ok((200, record)), Ok((200, file.into()))]);
    assert_eq!(
        run("download", config, &mock).unwrap(),
        [
            json!({"mediaId":ID,"fileName":"a.txt","mimeType":"text/plain","binary":{"id":"f","size":3}})
        ]
    );
}

#[test]
fn a_failed_upload_names_the_empty_record() {
    let created = json!({"data":{"id":ID}}).to_string();
    let mock = Mock::new(vec![
        Ok((200, created)),
        Ok((400, r#"{"errors":[{"detail":"Duplicate name"}]}"#.into())),
    ]);
    let config =
        json!({"resource":"media","operation":"uploadMedia","fileName":"a","extension":"txt"});
    let error = run("upload", config, &mock).unwrap_err();
    assert!(
        error.contains("Duplicate name") && error.contains(ID),
        "{error}"
    );
    let sent = mock.sent.borrow();
    assert_eq!(
        sent[1].url,
        format!("{BASE}/_action/media/{ID}/upload?extension=txt&fileName=a")
    );
}

#[test]
fn text_and_base64_files_are_sent_as_one_form() {
    for (encoding, content, ok) in [
        ("text", "Grüße", true),
        ("base64", "R3LDvMOfZQ==", true),
        ("base64", "*", false),
    ] {
        let mock = Mock::new(vec![Ok((200, format!(r#"{{"id":"{ID}"}}"#)))]);
        let config = json!({"resource":"media","operation":"mediaFromContent","fileContent":content,"contentEncoding":encoding,"fileName":"note","extension":"txt"});
        assert_eq!(run("media", config, &mock).is_ok(), ok);
        if ok {
            let sent = mock.sent.borrow();
            let text = String::from_utf8(sent[0].body.clone().unwrap()).unwrap();
            assert!(
                text.contains("name=\"fileName\"\r\n\r\nnote.txt\r\n")
                    && text.contains("Grüße\r\n--")
            );
        }
    }
}

#[test]
fn twig_placeholders_are_sent_unchanged() {
    let mock = Mock::new(vec![Ok((204, String::new()))]);
    let config = json!({"resource":"mail-template","operation":"validateMail","mailHtml":"<p>{{ order.orderNumber }}</p>","mailPlain":"{{ x }}"});
    assert_eq!(
        run("mail", config, &mock).unwrap(),
        [json!({"success": true})]
    );
    assert_eq!(
        body(&mock.sent.borrow()[0])["contentHtml"],
        "<p>{{ order.orderNumber }}</p>"
    );
}

#[test]
fn only_fixed_https_addresses_are_accepted() {
    let routes: Value = serde_json::from_str(node("info").routes).unwrap();
    for (url, ok) in [
        ("https://shop.example/api", true),
        ("https://shop.example/api/", true),
        ("https://shop.example:8443/en/api", true),
        ("http://shop.example/api", false),
        ("https://user:pw@shop.example/api", false),
        ("https://shop.example/api?x=1", false),
        ("shop.example/api", false),
    ] {
        let config = json!({"resource":"shop","operation":"version","credential":{"url":url}});
        assert_eq!(select(&config, &routes).is_ok(), ok, "{url}");
    }
}

#[test]
fn an_empty_answer_for_one_record_is_looked_up_in_the_list() {
    let config = json!({"resource":"script","operation":"get","recordId":ID});
    let mock = Mock::new(vec![
        Ok((204, String::new())),
        Ok((200, json!({"data":[{"id":ID}]}).to_string())),
    ]);
    assert_eq!(
        run("extension", config.clone(), &mock).unwrap(),
        [json!({"id": ID})]
    );
    assert!(has(&mock.sent.borrow()[1], "filter[0][value]", ID));
    let mock = Mock::new(vec![
        Ok((204, String::new())),
        Ok((200, r#"{"data":[]}"#.into())),
    ]);
    assert!(
        run("extension", config, &mock)
            .unwrap_err()
            .contains("no record")
    );
}

#[test]
fn a_new_id_from_shopware_wins() {
    let mock = Mock::new(vec![Ok((200, json!({"id": SECOND}).to_string()))]);
    let config = json!({"resource":"notification","operation":"create","json_notification":r#"{"status":"info","message":"x"}"#});
    assert_eq!(
        run("system", config, &mock).unwrap(),
        [json!({"id": SECOND})]
    );
}

#[test]
fn a_linked_file_keeps_the_type_of_its_address() {
    for (name, expected) in [("photo", "photo.png"), ("photo.PNG", "photo.PNG")] {
        let mock = Mock::new(vec![Ok((200, format!(r#"{{"id":"{ID}"}}"#)))]);
        let config = json!({"resource":"media","operation":"mediaFromUrl","sourceUrl":"https://cdn.example/a.b/x.png?v=1.2","fileName":name});
        run("media", config, &mock).unwrap();
        assert_eq!(body(&mock.sent.borrow()[0])["fileName"], expected);
    }
}

#[test]
fn a_large_answer_and_a_wrong_address_name_the_setting() {
    let config = json!({"resource":"product","operation":"getMany"});
    let mock = Mock::new(vec![Err(
        "plugin HTTP response exceeds requested limit".into()
    )]);
    assert!(
        run("product", config, &mock)
            .unwrap_err()
            .contains("Records per request")
    );
    let answer = host::HttpResponse {
        status: 400,
        headers: vec![],
        body: b"<html>".to_vec(),
    };
    assert!(reply::http_error(&answer, "https://shop.example").contains("ends in /api"));
}

#[test]
fn empty_values_are_sent_as_compressed_criteria() {
    let mock = Mock::new(vec![
        many(2, 0),
        Ok((
            400,
            json!({"errors":[{"detail":"Unsupported filter type: empty-values"}]}).to_string(),
        )),
    ]);
    let config = json!({"resource":"product","operation":"getMany","filterActive":"true","filters":[{"name":"parentId","value":"null"}]});
    assert_eq!(run("product", config.clone(), &mock).unwrap().len(), 2);
    let sent = mock.sent.borrow().clone();
    // Created with Python's zlib and base64.
    let expected = "H4sIAAAAAAAA_wFuAJH_eyJmaWx0ZXIiOlt7ImZpZWxkIjoiYWN0aXZlIiwidHlwZSI6ImVxdWFscyIsInZhbHVlIjp0cnVlfSx7ImZpZWxkIjoicGFyZW50SWQiLCJ0eXBlIjoiZXF1YWxzIiwidmFsdWUiOm51bGx9XX3675FHbgAAAA";
    let value = query(&sent[0])
        .into_iter()
        .find(|(k, _)| k == "_criteria")
        .unwrap()
        .1;
    assert_eq!(value, expected);
    assert!(has(&sent[0], "filter[0][type]", "empty-values") && has(&sent[0], "page", "1"));
    assert!(
        run("product", config, &mock)
            .unwrap_err()
            .contains("Use Search with JSON")
    );
}
