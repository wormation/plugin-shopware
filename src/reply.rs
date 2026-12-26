//! Shopware answers: errors, secrets and items.
use crate::host;
use serde_json::{Map, Value, json};

/// Never return these, whichever record they are nested in.
const SECRETS: [&str; 6] = [
    "password",
    "legacyPassword",
    "secretAccessKey",
    "appSecret",
    "secret",
    "storeToken",
];

pub fn strip(value: &mut Value, recovery: bool) {
    match value {
        Value::Object(map) => {
            for key in SECRETS {
                map.remove(key);
            }
            if recovery {
                map.remove("hash");
            }
            for value in map.values_mut() {
                strip(value, recovery);
            }
        }
        Value::Array(values) => {
            for value in values {
                strip(value, recovery);
            }
        }
        _ => {}
    }
}

/// Parsing every record would triple the memory of a large page.
pub fn suspicious(text: &str, recovery: bool) -> bool {
    recovery
        || SECRETS
            .iter()
            .any(|key| text.contains(&format!("\"{key}\"")))
}

fn clip(text: &str, max: usize) -> String {
    let clean: String = text.chars().filter(|c| !c.is_control()).collect();
    if clean.chars().count() <= max {
        return clean;
    }
    clean.chars().take(max).collect::<String>() + "…"
}

/// `/0/price/gross` becomes `price.gross`.
fn pointer(value: &str) -> String {
    value
        .split('/')
        .filter(|p| !p.is_empty() && *p != "write_data" && p.parse::<u32>().is_err())
        .collect::<Vec<_>>()
        .join(".")
}

fn detail(error: &Value) -> Option<String> {
    let text = error["detail"]
        .as_str()
        .filter(|s| !s.is_empty())
        .or(error["title"].as_str())?;
    // Missing permissions arrive as JSON inside the text.
    if let Ok(nested) = serde_json::from_str::<Value>(text)
        && let Some(missing) = nested["missingPrivileges"].as_array()
    {
        let names: Vec<_> = missing.iter().filter_map(Value::as_str).collect();
        return Some(format!("missing permissions {}", names.join(", ")));
    }
    let field = error["source"]["pointer"].as_str().map(pointer);
    Some(match field.filter(|f| !f.is_empty()) {
        Some(field) => format!("{}: {}", clip(&field, 80), clip(text, 200)),
        None => clip(text, 240),
    })
}

pub fn problems(body: &[u8]) -> Vec<String> {
    let Ok(body) = serde_json::from_slice::<Value>(body) else {
        return vec![];
    };
    let mut result: Vec<String> = vec![];
    for error in body["errors"].as_array().into_iter().flatten() {
        if let Some(text) = detail(error)
            && !result.contains(&text)
        {
            result.push(text);
        }
    }
    let more = result.len().saturating_sub(5);
    result.truncate(5);
    if more > 0 {
        result.push(format!("{more} more"));
    }
    result
}

pub fn http_error(reply: &host::HttpResponse, base: &str) -> String {
    let status = reply.status;
    let found = problems(&reply.body);
    let mentions = |text: &str| found.iter().any(|f| f.contains(text));
    let remedy = match status {
        300..=399 => {
            "Shopware redirected the request. Use the final HTTPS address in the connection"
        }
        401 => "Check the access key and secret in the connection",
        // Shopware blocks a few entities for every integration.
        403 if mentions("API access for entity") => "Shopware does not offer this through its API",
        403 if mentions("user login is required") || mentions("No user available") => {
            "Integrations cannot do this. It needs a signed-in Shopware user"
        }
        400 if mentions("cannot be resolved with current context") => {
            "Integrations cannot do this. It needs a signed-in Shopware user"
        }
        404 if mentions("No route found") => {
            "Check the Shopware version. It may not have this operation"
        }
        403 => "Allow this in the role of the Shopware integration",
        400 | 404 | 405 if found.is_empty() && !base.ends_with("/api") => {
            "The API base URL usually ends in /api. Check the connection"
        }
        404 if found.is_empty() => "Check the Shopware version. It may not have this operation",
        404 => "Check the ID and that the record still exists",
        400 if mentions(crate::criteria::OLD_VERSION) => {
            "This Shopware version cannot filter for empty values here. Use Search with JSON"
        }
        // A PATCH for an unknown ID is answered as a failed insert.
        400 if mentions("Got: Shopware") && mentions("InsertCommand)") => {
            "Check the ID. Shopware has no record with it"
        }
        409 => "Other records use this one. Change or delete them first",
        405 => "Check the Shopware version. It may not have this operation",
        412 => "Check the language or version ID",
        413 => "Send less data per item",
        429 => "Shopware limits requests. Wait, then run the step again",
        500.. => "Check the Shopware log. Before you repeat a write, check whether it was saved",
        _ => "Check the entered values",
    };
    let found = if found.is_empty() {
        String::new()
    } else {
        format!(" {}.", found.join("; ").trim_end_matches('.'))
    };
    format!("Shopware HTTP {status}.{found} {remedy}.")
}

pub fn envelope(reply: &host::HttpResponse, body: Value) -> Value {
    let mut headers = Map::new();
    for (name, value) in &reply.headers {
        let name = name.to_ascii_lowercase();
        if matches!(
            name.as_str(),
            "set-cookie"
                | "set-cookie2"
                | "authorization"
                | "proxy-authorization"
                | "sw-context-token"
        ) {
            continue;
        }
        let joined = match headers.get(&name).and_then(Value::as_str) {
            Some(previous) => format!("{previous}, {value}"),
            None => value.clone(),
        };
        headers.insert(name, joined.into());
    }
    json!({"status":reply.status,"headers":headers,"body":body})
}

pub fn header<'a>(headers: &'a Value, name: &str) -> Option<&'a str> {
    match headers {
        Value::Object(map) => map
            .iter()
            .find(|(key, _)| key.eq_ignore_ascii_case(name))
            .and_then(|(_, value)| value.as_str().or(value[0].as_str())),
        Value::Array(rows) => rows
            .iter()
            .find(|row| {
                row[0]
                    .as_str()
                    .is_some_and(|key| key.eq_ignore_ascii_case(name))
            })
            .and_then(|row| row[1].as_str()),
        _ => None,
    }
}

/// The name from `inline; filename=invoice_1000.pdf`.
pub fn file_name(disposition: &str) -> Option<String> {
    let name = disposition
        .split(';')
        .find_map(|part| part.trim().strip_prefix("filename="))?
        .trim_matches('"');
    (!name.is_empty() && !name.contains(['/', '\\'])).then(|| clip(name, 255))
}
