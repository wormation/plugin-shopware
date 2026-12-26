//! Shopware 6 Admin API nodes for Wormation.
use serde_json::Value;
use url::Url;
use wormation_plugin_sdk::guest_v3::{self as api, *};

mod config;
mod criteria;
mod registry;
mod reply;
mod run;
#[cfg(test)]
mod tests;

use config::Config;
use run::{Client, Run};

/// Host limit for JSON in both directions, enabled by `httpBodyMiB`.
const BODY_LIMIT: u32 = 10 * 1024 * 1024;
const FILE_LIMIT: u32 = 64 * 1024 * 1024;
const MAX_ITEMS: usize = 100_000;
const MAX_OUTPUT_BYTES: usize = 16 * 1024 * 1024;

struct Shopware;

struct HostClient<'a> {
    source: &'a Source,
    binary: Option<&'a str>,
    batch: bool,
}

impl Client for HostClient<'_> {
    fn fetch(&self, req: &host::HttpRequest) -> Result<host::HttpResponse, String> {
        host::http_fetch(req)
    }
    fn download(&self, req: &host::HttpRequest) -> Result<String, String> {
        host::download(req)
    }
    fn upload(
        &self,
        req: &host::HttpRequest,
        metadata: &str,
    ) -> Result<host::HttpResponse, String> {
        let id = self
            .binary
            .ok_or("connect a step that provides a file in binary.id")?;
        host::upload(req, self.source, id, metadata)
    }
    fn random(&self) -> Result<String, String> {
        if !self.batch {
            return Err("Fill in New record ID".into());
        }
        let text = host::render("$randomHex", self.source)?;
        serde_json::from_str::<String>(&text)
            .ok()
            .filter(|s| s.len() == 64)
            .ok_or_else(|| "The host returned no random ID".into())
    }
}

impl api::exports::wormation::node::node::Guest for Shopware {
    fn descriptors() -> Vec<Descriptor> {
        registry::NODES
            .iter()
            .map(|node| {
                let mut requires = vec![Capability::Http, Capability::Expressions];
                requires.push(match node.mode {
                    "download" => Capability::BinaryDownload,
                    "upload" => Capability::BinaryUpload,
                    _ => Capability::Batch,
                });
                Descriptor {
                    kind: node.kind.into(),
                    display_name: node.title.into(),
                    category: "Integrations".into(),
                    description: node.description.into(),
                    icon: "plugin:shopware".into(),
                    inputs: vec!["main".into()],
                    outputs: vec!["main".into()],
                    dynamic_outputs: false,
                    automatic_retry: false,
                    requires,
                    config_schema: node.form.trim_end().into(),
                }
            })
            .collect()
    }

    fn output_ports(_: String, _: String) -> Vec<String> {
        vec!["main".into()]
    }

    fn execute(kind: String, ctx: Context) -> Result<NodeResult, NodeError> {
        let node = registry::NODES
            .iter()
            .find(|n| n.kind == kind)
            .ok_or_else(|| NodeError::Config("Unknown Shopware node".into()))?;
        let batch = node.mode == "batch";
        if ctx.resumed || ctx.batch.is_some() != batch {
            return Err(NodeError::Config("Expected a new Shopware run".into()));
        }
        let raw: Value = serde_json::from_str(&ctx.config)
            .map_err(|_| NodeError::Config("The node settings are not valid JSON".into()))?;
        let routes: Value = serde_json::from_str(node.routes).expect("generated routes");
        let selected = select(&raw, &routes).map_err(NodeError::Config)?;
        let offset = ctx.batch.as_ref().map_or(0, |b| b.offset);

        let mut rows = vec![];
        let (mut count, mut bytes) = (0, 2);
        for port in ctx.inputs.iter().filter(|p| p.port == "main") {
            let items = binaries(&port.items, node.mode == "upload")?;
            if items.len() > 16 {
                return Err(NodeError::Config(
                    "Up to 16 files per run. Use a Loop step for more".into(),
                ));
            }
            for (index, binary) in items.iter().enumerate() {
                let source = Source {
                    port: "main".into(),
                    index: offset + index as u32,
                };
                let render = |field: &str| -> Result<Value, String> {
                    let text = host::render(field, &source).map_err(|_| {
                        let label = routes["labels"][field].as_str().unwrap_or(field);
                        format!("Check the value or expression in {label}")
                    })?;
                    serde_json::from_str(&text).map_err(|_| format!("Check the value in {field}"))
                };
                let config = Config {
                    raw: &raw,
                    render: &render,
                };
                let client = HostClient {
                    source: &source,
                    binary: binary.as_deref(),
                    batch,
                };
                let run = Run {
                    base: &selected.base,
                    config: &config,
                    routes: &routes,
                    client: &client,
                };
                let result = match selected.action {
                    Some(route) => run.action(route, selected.operation),
                    None => run.entity(selected.resource, selected.operation),
                };
                match result {
                    Ok(items) => {
                        for item in items {
                            count += 1;
                            bytes += item.len() + 1;
                            if count > MAX_ITEMS || bytes > MAX_OUTPUT_BYTES {
                                return Err(NodeError::Execution(
                                    "The result is larger than 16 MiB. Select fewer fields, add filters or process fewer items per run".into(),
                                ));
                            }
                            rows.push(Outcome::Item(OutputItem {
                                port: "main".into(),
                                item,
                                origin: Some(source.clone()),
                            }));
                        }
                    }
                    Err(message) => {
                        rows.push(Outcome::Failure(ItemError {
                            origin: source,
                            message: format!("{}: {message}", selected.label),
                        }));
                        if !ctx.collect_item_errors {
                            return Ok(NodeResult::Output(rows));
                        }
                    }
                }
            }
        }
        Ok(NodeResult::Output(rows))
    }
}
api::export_v3!(Shopware with_types_in api);

fn binaries(items: &str, upload: bool) -> Result<Vec<Option<String>>, NodeError> {
    let invalid = |_| NodeError::Config("Invalid input items".into());
    if !upload {
        return Ok(serde_json::from_str::<Vec<serde::de::IgnoredAny>>(items)
            .map_err(invalid)?
            .iter()
            .map(|_| None)
            .collect());
    }
    #[derive(serde::Deserialize)]
    struct File {
        id: Option<String>,
    }
    #[derive(serde::Deserialize)]
    struct Item {
        binary: Option<File>,
    }
    Ok(serde_json::from_str::<Vec<Item>>(items)
        .map_err(invalid)?
        .into_iter()
        .map(|item| item.binary.and_then(|b| b.id))
        .collect())
}

struct Selected<'a> {
    base: String,
    resource: &'a str,
    operation: &'a str,
    action: Option<&'a Value>,
    label: String,
}

/// Check everything that does not depend on an item before the first request.
fn select<'a>(config: &'a Value, routes: &'a Value) -> Result<Selected<'a>, String> {
    let base = base(&config["credential"])?;
    let operation = config["operation"].as_str().ok_or("Select an operation")?;
    let resource = config["resource"].as_str().unwrap_or_default();
    let action = routes["actions"].get(operation);
    let label = if let Some(action) = action {
        if action["r"].as_str().unwrap_or_default() != resource {
            return Err("Select an operation of this resource".into());
        }
        action["l"].as_str().unwrap_or_default().to_owned()
    } else {
        let entity = routes["entities"]
            .get(resource)
            .ok_or("Select a resource")?;
        let name = routes["crud"][operation]
            .as_str()
            .ok_or("Select an operation of this resource")?;
        format!("{name} ({})", entity["l"].as_str().unwrap_or_default())
    };
    let confirm = action.map_or(operation == "delete", |a| a["confirm"] == true);
    if confirm && config[format!("confirm_{operation}")] != operation {
        return Err(format!("{label}: Confirm this operation"));
    }
    if !matches!(config["useRawData"], Value::Null | Value::Bool(_)) {
        return Err("Raw data must be a boolean".into());
    }
    Ok(Selected {
        base,
        resource,
        operation,
        action,
        label,
    })
}

fn base(credential: &Value) -> Result<String, String> {
    let raw = credential["url"]
        .as_str()
        .ok_or("Select a Shopware connection")?
        .trim()
        .trim_end_matches('/');
    let hint = "Use the HTTPS address of the Admin API in the connection, such as https://shop.example.com/api";
    let url = Url::parse(raw).map_err(|_| hint)?;
    if url.scheme() != "https"
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
        || raw.contains(['%', '\\'])
        || raw.contains("{{")
        || raw.contains("/../")
    {
        return Err(hint.into());
    }
    Ok(raw.into())
}
