//! Shopware search criteria, as JSON or as query parameters.
use crate::config::{Config, list};
use serde_json::{Map, Value, json};

/// Longest operators first, so `>=` is not read as `>`.
const OPERATORS: [&str; 7] = [">=", "<=", "!=", ">", "<", "~", "="];

fn scalar(value: &str) -> Value {
    match value {
        "true" => true.into(),
        "false" => false.into(),
        "null" => Value::Null,
        v => v.into(),
    }
}

pub fn condition(field: &str, operator: &str, value: &str) -> Value {
    let range = |key: &str| json!({"type":"range","field":field,"parameters":{key:value}});
    let equals = json!({"type":"equals","field":field,"value":scalar(value)});
    match operator {
        ">=" => range("gte"),
        "<=" => range("lte"),
        ">" => range("gt"),
        "<" => range("lt"),
        "~" => json!({"type":"contains","field":field,"value":value}),
        "in" => {
            let values: Vec<_> = value.split(',').map(str::trim).collect();
            json!({"type":"equalsAny","field":field,"value":values.join("|")})
        }
        "!=" => json!({"type":"not","operator":"and","queries":[equals]}),
        _ => equals,
    }
}

/// Split `stock >=` into the field and its operator.
fn rule(name: &str) -> Result<(&str, &str), String> {
    let name = name.trim();
    let (field, operator) = if let Some(field) = name.strip_suffix(" in") {
        (field, "in")
    } else {
        OPERATORS
            .iter()
            .find_map(|op| name.strip_suffix(op).map(|field| (field, *op)))
            .unwrap_or((name, "="))
    };
    let field = field.trim();
    if field.is_empty()
        || !field
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    {
        return Err(format!(
            "Check the filter {name:?}. Use a field name and an optional operator such as stock >="
        ));
    }
    Ok((field, operator))
}

pub fn filters(config: &Config, entity: &Value, more: bool) -> Result<Vec<Value>, String> {
    let mut result = vec![];
    for named in entity["f"].as_array().into_iter().flatten() {
        let name = named[0].as_str().unwrap_or_default();
        let value = if named[3] == true {
            config.literal(name).map(String::from)
        } else {
            config.text(name)?
        };
        if let (Some(value), Some(field), Some(operator)) =
            (value, named[1].as_str(), named[2].as_str())
        {
            result.push(condition(field, operator, value.trim()));
        }
    }
    if let Some(since) = config.text("changedAfter")? {
        let since = since.trim();
        let created = condition("createdAt", ">=", since);
        result.push(if entity["u"] == true {
            json!({"type":"multi","operator":"or","queries":[condition("updatedAt", ">=", since), created]})
        } else {
            created
        });
    }
    if let Some(rows) = config.value("filters")? {
        for row in rows.as_array().ok_or("Enter filters as rows")? {
            let name = row["name"].as_str().unwrap_or_default();
            if name.trim().is_empty() {
                continue;
            }
            let (field, operator) = rule(name)?;
            let value = match &row["value"] {
                Value::String(s) => s.clone(),
                Value::Array(_) => list(row["value"].clone(), field)?.join(","),
                v => v.to_string(),
            };
            result.push(condition(field, operator, &value));
        }
    }
    if more && let Some(extra) = config.json("filterJson")? {
        match extra {
            Value::Array(values) => result.extend(values),
            value @ Value::Object(_) => result.push(value),
            _ => return Err("Enter a list of Shopware filters".into()),
        }
    }
    Ok(result)
}

fn names(config: &Config, field: &str) -> Result<Vec<String>, String> {
    let names = config
        .value(field)?
        .map(|v| list(v, field))
        .transpose()?
        .unwrap_or_default();
    if names.iter().any(|n| {
        n.split('.').any(str::is_empty)
            || !n
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    }) {
        return Err(format!("Check the names in {field}"));
    }
    Ok(names)
}

pub fn associate(target: &mut Map<String, Value>, path: &str) {
    let (name, rest) = path
        .split_once('.')
        .map_or((path, None), |(a, b)| (a, Some(b)));
    let associations = target.entry("associations").or_insert_with(|| json!({}));
    let entry = associations
        .as_object_mut()
        .expect("associations are an object")
        .entry(name)
        .or_insert_with(|| json!({}));
    if let (Some(rest), Some(entry)) = (rest, entry.as_object_mut()) {
        associate(entry, rest);
    }
}

/// Related records and selected fields, shared by all reads.
pub fn selection(config: &Config, resource: &str) -> Result<Map<String, Value>, String> {
    let mut criteria = Map::new();
    let related = names(config, "associations")?;
    for path in &related {
        associate(&mut criteria, path);
    }
    let mut fields = names(config, "fields")?;
    if !fields.is_empty() {
        if !fields.iter().any(|f| f == "id") {
            fields.insert(0, "id".into());
        }
        // `fields` limits what Shopware loads and `includes` what it returns.
        let mut includes: Vec<&str> = vec![];
        for name in fields.iter().chain(&related) {
            let first = name.split('.').next().unwrap_or(name);
            if !includes.contains(&first) {
                includes.push(first);
            }
        }
        criteria.insert(
            "includes".into(),
            json!({resource.replace('-', "_"): includes}),
        );
        // A related record without its own field list must stay complete.
        if related
            .iter()
            .all(|r| fields.iter().any(|f| f.starts_with(&format!("{r}."))))
        {
            criteria.insert("fields".into(), json!(fields));
        }
    }
    Ok(criteria)
}

pub fn sort(config: &Config, searching: bool) -> Result<String, String> {
    let mut keys = vec![];
    if let Some(value) = config.value("sort")? {
        for key in list(value, "sort")? {
            let name = key.strip_prefix('-').unwrap_or(&key);
            if name.is_empty()
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._".contains(&b))
            {
                return Err("Check the names in Sort by".into());
            }
            keys.push(key);
        }
    }
    if keys.is_empty() && searching {
        keys.push("-_score".into());
    }
    // Records with equal values need a fixed order, or pages could repeat them.
    if !keys.iter().any(|k| k.trim_start_matches('-') == "id") {
        keys.push("id".into());
    }
    Ok(keys.join(","))
}

/// Encode JSON as PHP-style query parameters. PHP reads `true` as text, so
/// booleans become 1 and 0. Filters with null need [`compressed`] instead.
pub fn flatten(key: &str, value: &Value, out: &mut Vec<(String, String)>) {
    let nested = |part: &str| {
        if key.is_empty() {
            part.to_owned()
        } else {
            format!("{key}[{part}]")
        }
    };
    match value {
        Value::Object(map) if map.is_empty() => out.push((format!("{key}[]"), String::new())),
        Value::Object(map) => {
            for (part, value) in map {
                flatten(&nested(part), value, out);
            }
        }
        Value::Array(values) => {
            for (index, value) in values.iter().enumerate() {
                flatten(&nested(&index.to_string()), value, out);
            }
        }
        Value::Bool(value) => out.push((key.into(), u8::from(*value).to_string())),
        Value::Null => out.push((key.into(), String::new())),
        Value::String(value) => out.push((key.into(), value.clone())),
        Value::Number(value) => out.push((key.into(), value.to_string())),
    }
}

pub fn has_null(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Array(values) => values.iter().any(has_null),
        Value::Object(map) => map.values().any(has_null),
        _ => false,
    }
}

/// Query parameters cannot carry null: Shopware compares with an empty text and
/// finds nothing. Newer versions read `_criteria`, gzipped JSON in Base64, and
/// replace `filter` with it. Older versions would ignore it and return wrong
/// records, so `filter` holds a type that they reject.
pub fn compressed(filters: &Value) -> [(String, String); 2] {
    let json = json!({"filter": filters}).to_string();
    // Uncompressed gzip blocks. Filters are short, so a compressor is not worth its size.
    let mut out = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    let mut blocks = json.as_bytes().chunks(0xffff).peekable();
    while let Some(block) = blocks.next() {
        let length = block.len() as u16;
        out.push(u8::from(blocks.peek().is_none()));
        out.extend(length.to_le_bytes());
        out.extend((!length).to_le_bytes());
        out.extend(block);
    }
    out.extend(crc32(json.as_bytes()).to_le_bytes());
    out.extend((json.len() as u32).to_le_bytes());
    [
        ("_criteria".into(), base64url(&out)),
        ("filter[0][type]".into(), OLD_VERSION.into()),
    ]
}

/// Shopware repeats this name in its error.
pub const OLD_VERSION: &str = "empty-values";

fn crc32(data: &[u8]) -> u32 {
    !data.iter().fold(!0, |mut crc: u32, byte| {
        crc ^= u32::from(*byte);
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & (crc & 1).wrapping_neg());
        }
        crc
    })
}

fn base64url(data: &[u8]) -> String {
    const ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let bits = chunk.iter().fold(0, |a, b| (a << 8) | u32::from(*b)) << (8 * (3 - chunk.len()));
        for index in 0..=chunk.len() {
            out.push(ALPHABET[(bits >> (18 - 6 * index)) as usize & 63] as char);
        }
    }
    out
}
