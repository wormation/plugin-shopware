//! Reads node settings. Expression fields are rendered per input item by the host.
use serde_json::{Map, Value, json};

pub type Render<'a> = &'a dyn Fn(&str) -> Result<Value, String>;

pub struct Config<'a> {
    pub raw: &'a Value,
    pub render: Render<'a>,
}

/// `[key, field, conversion, literal]` from the generated routes.
pub struct Field<'a> {
    pub key: &'a str,
    pub name: &'a str,
    conversion: &'a str,
    literal: bool,
}

impl<'a> Field<'a> {
    pub fn parse(value: &'a Value) -> Self {
        Self {
            key: value[0].as_str().unwrap_or_default(),
            name: value[1].as_str().unwrap_or_default(),
            conversion: value[2].as_str().unwrap_or_default(),
            literal: value[3] == true,
        }
    }
}

fn blank(value: &Value) -> bool {
    value.is_null() || value.as_str().is_some_and(|s| s.trim().is_empty())
}

impl Config<'_> {
    pub fn literal(&self, name: &str) -> Option<&str> {
        self.raw[name].as_str().filter(|s| !s.trim().is_empty())
    }

    pub fn flag(&self, name: &str) -> Result<bool, String> {
        match &self.raw[name] {
            Value::Null => Ok(false),
            Value::Bool(value) => Ok(*value),
            _ => Err(format!("{name} must be a boolean")),
        }
    }

    /// The rendered value, or `None` if the field is empty for this item.
    pub fn value(&self, name: &str) -> Result<Option<Value>, String> {
        if blank(&self.raw[name]) {
            return Ok(None);
        }
        let value = (self.render)(name)?;
        Ok((!blank(&value)).then_some(value))
    }

    pub fn text(&self, name: &str) -> Result<Option<String>, String> {
        self.value(name)?.map(|v| text(v, name)).transpose()
    }

    pub fn number(&self, name: &str, default: u64, max: u64) -> Result<u64, String> {
        let Some(text) = self.text(name)? else {
            return Ok(default);
        };
        match text.trim().parse() {
            Ok(n) if (1..=max).contains(&n) => Ok(n),
            _ => Err(format!("Enter a whole number from 1 to {max} for {name}")),
        }
    }

    pub fn json(&self, name: &str) -> Result<Option<Value>, String> {
        self.value(name)?.map(|v| parse_json(v, name)).transpose()
    }

    pub fn field(&self, field: &Field) -> Result<Option<Value>, String> {
        let value = if field.literal {
            match &self.raw[field.name] {
                v if blank(v) => return Ok(None),
                v => v.clone(),
            }
        } else {
            match self.value(field.name)? {
                Some(v) => v,
                None => return Ok(None),
            }
        };
        convert(value, field.conversion, field.name).map(Some)
    }
}

pub fn parse_json(value: Value, name: &str) -> Result<Value, String> {
    match value {
        Value::String(s) => {
            serde_json::from_str(&s).map_err(|_| format!("Enter valid JSON for {name}"))
        }
        v => Ok(v),
    }
}

fn text(value: Value, name: &str) -> Result<String, String> {
    match value {
        Value::String(s) => Ok(s),
        Value::Number(n) => Ok(n.to_string()),
        Value::Bool(b) => Ok(b.to_string()),
        _ => Err(format!("Enter a single value for {name}")),
    }
}

/// Shopware IDs are UUIDs without dashes. Accept the dashed form as well.
pub fn id(value: &str, name: &str) -> Result<String, String> {
    let id = value.trim().replace('-', "").to_ascii_lowercase();
    if id.len() == 32 && id.bytes().all(|b| b.is_ascii_hexdigit()) {
        Ok(id)
    } else {
        Err(format!(
            "Select a record or enter its 32-character ID for {name}"
        ))
    }
}

pub fn segment(value: &str, name: &str) -> Result<String, String> {
    let value = value.trim();
    if matches!(value, "" | "." | "..")
        || value.contains(['/', '\\'])
        || value.chars().any(char::is_control)
    {
        return Err(format!("Enter {name} without slashes"));
    }
    Ok(value.into())
}

pub fn list(value: Value, name: &str) -> Result<Vec<String>, String> {
    let parts = match value {
        Value::Array(values) => values
            .into_iter()
            .map(|v| text(v, name))
            .collect::<Result<Vec<_>, _>>()?,
        value => text(value, name)?.split(',').map(String::from).collect(),
    };
    Ok(parts
        .iter()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .collect())
}

pub fn decimal(value: &str, name: &str) -> Result<f64, String> {
    value
        .trim()
        .parse()
        .ok()
        .filter(|n: &f64| n.is_finite())
        .ok_or_else(|| format!("Enter a number with a decimal point for {name}"))
}

fn convert(value: Value, conversion: &str, name: &str) -> Result<Value, String> {
    Ok(match conversion {
        "json" | "raw_json" => parse_json(value, name)?,
        "list" => json!(list(value, name)?),
        "ids" => list(value, name)?
            .iter()
            .map(|v| Ok(json!({"id": id(v, name)?})))
            .collect::<Result<Value, String>>()?,
        "int" => text(value, name)?
            .trim()
            .parse::<i64>()
            .map_err(|_| format!("Enter a whole number for {name}"))?
            .into(),
        "num" => decimal(&text(value, name)?, name)?.into(),
        "bool" => match text(value, name)?.as_str() {
            "true" => true.into(),
            "false" => false.into(),
            _ => return Err(format!("Choose Yes or No for {name}")),
        },
        "id" => id(&text(value, name)?, name)?.into(),
        "seg" => segment(&text(value, name)?, name)?.into(),
        "entity" => {
            let entity = text(value, name)?.trim().replace('-', "_");
            if entity.is_empty()
                || !entity
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
            {
                return Err("Enter the record type in lowercase, such as product_price".into());
            }
            entity.into()
        }
        _ => text(value, name)?.into(),
    })
}

/// Set `a.b` as a nested key.
pub fn insert(body: &mut Map<String, Value>, key: &str, value: Value) {
    match key.split_once('.') {
        Some((parent, child)) => {
            let nested = body.entry(parent).or_insert_with(|| json!({}));
            if let Some(nested) = nested.as_object_mut() {
                insert(nested, child, value);
            }
        }
        None => {
            body.insert(key.into(), value);
        }
    }
}
