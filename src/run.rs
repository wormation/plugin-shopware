//! One input item: build the request, send it and map the answer to items.
use crate::config::{Config, Field, decimal, id, insert, segment};
use crate::{BODY_LIMIT, FILE_LIMIT, MAX_ITEMS, MAX_OUTPUT_BYTES, criteria, host, reply};
use serde_json::{Map, Value, json, value::RawValue};
use url::Url;

/// The ID of the live version in every Shopware installation.
const LIVE: &str = "0fa91ce3e96a4bc2be4bd9ce752c3425";

pub trait Client {
    fn fetch(&self, req: &host::HttpRequest) -> Result<host::HttpResponse, String>;
    fn download(&self, req: &host::HttpRequest) -> Result<String, String>;
    fn upload(&self, req: &host::HttpRequest, metadata: &str)
    -> Result<host::HttpResponse, String>;
    /// Two random UUIDs as 64 hexadecimal characters.
    fn random(&self) -> Result<String, String>;
}

const PAGES: u64 = 100;

pub struct Run<'a> {
    pub base: &'a str,
    pub config: &'a Config<'a>,
    /// Generated entities, actions and labels of this node.
    pub routes: &'a Value,
    pub client: &'a dyn Client,
}

type Pairs = Vec<(String, String)>;

impl Run<'_> {
    fn label(&self, name: &str) -> String {
        self.routes["labels"][name].as_str().unwrap_or(name).into()
    }

    fn require(&self, names: &Value) -> Result<(), String> {
        for name in names
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
        {
            if self
                .config
                .value(name)
                .or_else(|_| {
                    // Literal fields cannot be rendered.
                    Ok::<_, String>(self.config.literal(name).map(Value::from))
                })?
                .is_none()
            {
                return Err(format!("Fill in {}", self.label(name)));
            }
        }
        Ok(())
    }

    fn url(&self, segments: &[String], query: &Pairs) -> Result<String, String> {
        let mut url = Url::parse(self.base).map_err(|_| "Check the API base URL")?;
        url.path_segments_mut()
            .map_err(|()| "Check the API base URL")?
            .pop_if_empty()
            .extend(segments);
        if !query.is_empty() {
            url.query_pairs_mut().extend_pairs(query);
        }
        Ok(url.into())
    }

    fn request(
        &self,
        method: &str,
        segments: &[String],
        query: &Pairs,
        body: Option<&Value>,
        write: bool,
    ) -> Result<host::HttpRequest, String> {
        let mut headers = vec![("accept".into(), "application/json".into())];
        if body.is_some() {
            headers.push(("content-type".into(), "application/json".into()));
        }
        if self.config.flag("moreOptions")? {
            if let Some(value) = self.config.text("languageId")? {
                headers.push(("sw-language-id".into(), id(&value, "Language")?));
            }
            if let Some(value) = self.config.text("versionId")? {
                headers.push(("sw-version-id".into(), id(&value, "Version ID")?));
            }
            if !write && self.config.flag("inheritance")? {
                headers.push(("sw-inheritance".into(), "1".into()));
            }
            if write && self.config.flag("skipFlows")? {
                headers.push(("sw-skip-trigger-flow".into(), "1".into()));
            }
            if write && let Some(value) = self.config.literal("indexing") {
                if !matches!(value, "use-queue-indexing" | "disable-indexing") {
                    return Err("Choose an indexing option".into());
                }
                headers.push(("indexing-behavior".into(), value.into()));
            }
        }
        let body = body.map(|b| b.to_string().into_bytes());
        if body.as_ref().is_some_and(|b| b.len() > BODY_LIMIT as usize) {
            return Err("The request is larger than 10 MiB. Send less data per item".into());
        }
        Ok(host::HttpRequest {
            method: method.into(),
            url: self.url(segments, query)?,
            headers,
            body,
            timeout_ms: 30_000,
            max_response_bytes: BODY_LIMIT,
        })
    }

    /// `target` names the record to check after a lost answer to a write.
    fn send(
        &self,
        req: &host::HttpRequest,
        write: bool,
        target: Option<&str>,
    ) -> Result<host::HttpResponse, String> {
        let answer = self.client.fetch(req).map_err(|error| {
            let error = error.trim_end_matches('.');
            if !write && error.contains("exceeds requested limit") {
                return "The answer is larger than 10 MB. Lower Records per request in More options, or fill in Only these fields".to_owned();
            }
            match (write, target) {
                (false, _) => format!("No answer from Shopware ({error}). Check the API base URL and the approved destination."),
                (true, Some(id)) => format!("No answer from Shopware ({error}). The change may have been saved. Check record {id} before you repeat it."),
                (true, None) => format!("No answer from Shopware ({error}). The change may have been saved. Check Shopware before you repeat it."),
            }
        })?;
        if (200..300).contains(&answer.status) {
            Ok(answer)
        } else {
            Err(reply::http_error(&answer, self.base.trim_end_matches('/')))
        }
    }

    fn fields(&self, list: &Value) -> Result<Map<String, Value>, String> {
        let mut result = Map::new();
        for spec in list.as_array().into_iter().flatten() {
            let field = Field::parse(spec);
            if let Some(value) = self
                .config
                .field(&field)
                .map_err(|e| e.replace(field.name, &self.label(field.name)))?
            {
                insert(&mut result, field.key, value);
            }
        }
        Ok(result)
    }

    pub fn entity(&self, resource: &str, operation: &str) -> Result<Vec<String>, String> {
        let entity = &self.routes["entities"][resource];
        let name = resource.to_owned();
        match operation {
            "getMany" => self.get_many(resource, entity),
            "search" => {
                let body = self
                    .config
                    .json("criteria")?
                    .unwrap_or_else(|| json!({"limit": 25}));
                if !body.is_object() {
                    return Err("Enter the search criteria as a JSON object".into());
                }
                let req = self.request(
                    "POST",
                    &["search".into(), name],
                    &vec![],
                    Some(&body),
                    false,
                )?;
                let answer = self.send(&req, false, None)?;
                self.records(resource, answer)
            }
            "aggregate" => self.aggregate(resource, entity),
            "get" => {
                let record = self.record()?;
                let mut query = vec![];
                criteria::flatten(
                    "",
                    &Value::Object(criteria::selection(self.config, resource)?),
                    &mut query,
                );
                query.retain(|(key, _)| key != "[]");
                let path = [name.clone(), record.clone()];
                let req = self.request("GET", &path, &query, None, false)?;
                let answer = self.send(&req, false, None)?;
                if !answer.body.is_empty() {
                    return self.records(resource, answer);
                }
                // Shopware answers /script/{id} from its app script endpoint, without a record.
                query.extend([
                    ("limit".into(), "1".into()),
                    ("filter[0][type]".into(), "equals".into()),
                    ("filter[0][field]".into(), "id".into()),
                    ("filter[0][value]".into(), record),
                ]);
                let req = self.request("GET", &[name], &query, None, false)?;
                let items = self.records(resource, self.send(&req, false, None)?)?;
                if items.is_empty() {
                    return Err("Shopware has no record with this ID".into());
                }
                Ok(items)
            }
            "create" => {
                let random = self.client.random()?;
                let record = match self.config.text("newId")? {
                    Some(value) => id(&value, "New record ID")?,
                    None => random[..32].to_owned(),
                };
                self.require(&entity["n"])?;
                let mut body = self.payload(resource, entity, Some(&random[32..]))?;
                body.insert("id".into(), record.clone().into());
                self.save("POST", vec![name], body, &record, resource)
            }
            "update" => {
                let record = self.record()?;
                let body = self.payload(resource, entity, None)?;
                if body.is_empty() {
                    return Err("Fill in at least one field to change".into());
                }
                self.save("PATCH", vec![name, record.clone()], body, &record, resource)
            }
            "delete" => {
                let record = self.record()?;
                let req = self.request("DELETE", &[name, record.clone()], &vec![], None, true)?;
                let answer = self.send(&req, true, Some(&record))?;
                self.one(answer, json!({"id": record, "deleted": true}))
            }
            _ => Err("Select an operation".into()),
        }
    }

    fn record(&self) -> Result<String, String> {
        let value = self.config.text("recordId")?.ok_or("Fill in Record")?;
        id(&value, "Record")
    }

    fn save(
        &self,
        method: &str,
        path: Vec<String>,
        body: Map<String, Value>,
        record: &str,
        resource: &str,
    ) -> Result<Vec<String>, String> {
        let query = vec![("_response".into(), "detail".into())];
        let req = self.request(method, &path, &query, Some(&body.into()), true)?;
        let answer = self.send(&req, true, Some(record))?;
        if answer.body.is_empty() {
            return self.one(answer, json!({"id": record}));
        }
        // Notifications get a new ID and return nothing else.
        if let Ok(value) = parse(&answer)
            && value.get("data").is_none()
            && value["id"].is_string()
        {
            return self.one(answer, json!({"id": value["id"]}));
        }
        self.records(resource, answer).map_err(|e| {
            format!("Record {record} was saved, but its answer could not be read. {e}")
        })
    }

    fn payload(
        &self,
        resource: &str,
        entity: &Value,
        address: Option<&str>,
    ) -> Result<Map<String, Value>, String> {
        let extra = format!("json_{}", resource.replace('-', "_"));
        let mut body = match self.config.json(&extra)? {
            None => Map::new(),
            Some(Value::Object(map)) => map,
            Some(_) => return Err("Enter the fields as a JSON object".into()),
        };
        for (key, value) in self.fields(&entity["g"])? {
            body.insert(key, value);
        }
        match entity["special"].as_str() {
            Some("price") => {
                if let Some(price) = self.price()? {
                    body.insert("price".into(), price);
                }
            }
            Some("address") => {
                if let Some(address) = address {
                    let fields = self.fields(&entity["address"])?;
                    if !fields.is_empty() {
                        let mut entry = fields;
                        entry.insert("id".into(), address.into());
                        for key in ["salutationId", "firstName", "lastName"] {
                            if let Some(value) = body.get(key) {
                                entry.insert(key.into(), value.clone());
                            }
                        }
                        body.insert("defaultBillingAddress".into(), entry.into());
                        body.insert("defaultShippingAddressId".into(), address.into());
                    }
                }
            }
            _ => {}
        }
        Ok(body)
    }

    fn price(&self) -> Result<Option<Value>, String> {
        let read = |name: &str| -> Result<Option<f64>, String> {
            self.config
                .text(name)?
                .map(|v| decimal(&v, &self.label(name)))
                .transpose()
        };
        let (gross, net, percent) = (read("grossPrice")?, read("netPrice")?, read("taxPercent")?);
        let Some(gross) = gross else {
            return if net.is_some() {
                Err("Fill in Gross price as well".into())
            } else {
                Ok(None)
            };
        };
        let net = match (net, percent) {
            (Some(net), _) => net,
            (None, Some(percent)) if percent >= 0.0 => {
                // Keep enough digits to calculate the same gross price again.
                (gross / (1.0 + percent / 100.0) * 1e10).round() / 1e10
            }
            (None, Some(_)) => return Err("Enter a positive tax percentage".into()),
            (None, None) => return Err("Fill in Net price or Tax percentage".into()),
        };
        let currency = match self.config.text("priceCurrencyId")? {
            Some(value) => id(&value, "Price currency")?,
            // Every Shopware installation uses this ID for its default currency.
            None => "b7d2554b0ce847cd82f3ac9bd1c0dfca".into(),
        };
        Ok(Some(
            json!([{"currencyId": currency, "gross": gross, "net": net, "linked": true}]),
        ))
    }

    fn get_many(&self, resource: &str, entity: &Value) -> Result<Vec<String>, String> {
        let config = self.config;
        let more = config.flag("moreOptions")?;
        let all = config.flag("returnAll")?;
        let term = config.text("term")?;
        let mut parts = criteria::selection(config, resource)?;
        let filters = criteria::filters(config, entity, more)?;
        let filters = Value::from(filters);
        let mut query = vec![];
        if criteria::has_null(&filters) {
            query.extend(criteria::compressed(&filters));
        } else if filters != json!([]) {
            parts.insert("filter".into(), filters);
        }
        let size = match (all, more) {
            (true, true) => config.number("pageSize", 100, 500)?,
            (true, false) => 100,
            (false, _) => config.number("limit", 50, 500)?,
        };
        let first = if !all && more {
            config.number("page", 1, 1_000_000)?
        } else {
            1
        };
        if !parts.is_empty() {
            criteria::flatten("", &parts.into(), &mut query);
        }
        query.push(("sort".into(), criteria::sort(config, term.is_some())?));
        if let Some(term) = term {
            query.push(("term".into(), term));
        }
        query.push(("limit".into(), size.to_string()));
        let mut items = vec![];
        let mut bytes = 0;
        for page in first..first + PAGES {
            let mut paged = query.clone();
            paged.push(("page".into(), page.to_string()));
            let req = self.request("GET", &[resource.to_owned()], &paged, None, false)?;
            let answer = self.send(&req, false, None)?;
            if !all {
                return self.records(resource, answer);
            }
            let rows = rows(resource, &answer.body)?;
            let last = (rows.len() as u64) < size;
            bytes += rows.iter().map(String::len).sum::<usize>();
            items.extend(rows);
            if items.len() > MAX_ITEMS || bytes > MAX_OUTPUT_BYTES {
                return Err("The result is larger than 16 MiB. Select fewer fields with Only these fields, or add filters".into());
            }
            if last {
                return Ok(items);
            }
        }
        Err(format!(
            "There are more than {} records. Add filters, or raise Records per request under More options",
            PAGES * size
        ))
    }

    fn aggregate(&self, resource: &str, entity: &Value) -> Result<Vec<String>, String> {
        let config = self.config;
        let function = config.literal("aggregation").unwrap_or("count");
        let custom = function == "custom";
        let aggregations = if custom {
            match config.json("aggregationJson")? {
                Some(value @ Value::Array(_)) => value,
                Some(value @ Value::Object(_)) => json!([value]),
                _ => return Err("Enter the aggregations as a JSON list".into()),
            }
        } else {
            let field = match config.text("aggregationField")? {
                Some(field) => field.trim().to_owned(),
                None if function == "count" => "id".into(),
                None => return Err("Fill in Field to calculate".into()),
            };
            json!([{"name": "result", "type": function, "field": field}])
        };
        let mut body = json!({"limit": 1, "aggregations": aggregations});
        let filters = criteria::filters(config, entity, config.flag("moreOptions")?)?;
        if !filters.is_empty() {
            body["filter"] = filters.into();
        }
        if let Some(term) = config.text("term")? {
            body["term"] = term.into();
        }
        let path = ["aggregate".into(), resource.to_owned()];
        let req = self.request("POST", &path, &vec![], Some(&body), false)?;
        let answer = self.send(&req, false, None)?;
        let mut parsed = parse(&answer)?;
        reply::strip(&mut parsed, false);
        if config.flag("useRawData")? {
            return Ok(vec![reply::envelope(&answer, parsed).to_string()]);
        }
        let mut result = parsed["aggregations"].take();
        if !custom {
            result = result["result"].take();
        }
        if !result.is_object() {
            return Err("Shopware returned no result for this calculation".into());
        }
        Ok(vec![result.to_string()])
    }

    /// Emit the entries of `data`, or one full answer.
    fn records(&self, resource: &str, answer: host::HttpResponse) -> Result<Vec<String>, String> {
        if self.config.flag("useRawData")? {
            let mut body = parse(&answer)?;
            reply::strip(&mut body, resource.ends_with("-recovery"));
            return Ok(vec![reply::envelope(&answer, body).to_string()]);
        }
        rows(resource, &answer.body)
    }

    fn one(&self, answer: host::HttpResponse, value: Value) -> Result<Vec<String>, String> {
        Ok(vec![if self.config.flag("useRawData")? {
            reply::envelope(&answer, value).to_string()
        } else {
            value.to_string()
        }])
    }

    fn path(&self, route: &Value) -> Result<Vec<String>, String> {
        let template = route["p"].as_str().ok_or("Unknown operation")?;
        if template == "{path}" {
            return custom_path(&self.config.text("path")?.ok_or("Fill in Path")?);
        }
        let mut result = vec![];
        for part in template[1..].split('/') {
            let Some(token) = part.strip_prefix('{').and_then(|p| p.strip_suffix('}')) else {
                result.push(part.to_owned());
                continue;
            };
            let field = Field::parse(&route["params"][token]);
            let label = self.label(field.name);
            let value = self
                .config
                .field(&field)
                .map_err(|e| e.replace(field.name, &label))?
                .ok_or_else(|| format!("Fill in {label}"))?;
            result.push(segment(value.as_str().unwrap_or_default(), &label)?);
        }
        Ok(result)
    }

    fn query(&self, route: &Value) -> Result<Pairs, String> {
        let mut result = vec![];
        if route["q"][0][0] == "*" {
            if let Some(rows) = self.config.value("requestQuery")? {
                for row in rows.as_array().ok_or("Enter query parameters as rows")? {
                    let name = row["name"].as_str().unwrap_or_default();
                    if name.trim().is_empty() {
                        continue;
                    }
                    let value = match &row["value"] {
                        Value::String(s) => s.clone(),
                        Value::Null => String::new(),
                        v => v.to_string(),
                    };
                    result.push((name.into(), value));
                }
            }
            return Ok(result);
        }
        criteria::flatten("", &self.fields(&route["q"])?.into(), &mut result);
        result.retain(|(key, _)| key != "[]");
        Ok(result)
    }

    pub fn action(&self, route: &Value, operation: &str) -> Result<Vec<String>, String> {
        self.require(&route["need"])?;
        let codec = route["codec"].as_str().unwrap_or("json");
        if codec == "download" {
            return self.download(route);
        }
        if codec == "upload" {
            return self.upload(route, operation);
        }
        let method = route["m"].as_str().ok_or("Unknown operation")?;
        let segments = self.path(route)?;
        let query = self.query(route)?;
        let fields = self.fields(&route["b"])?;
        let mut body = match route["root"].as_str() {
            Some(name) => self.config.json(name)?,
            None => None,
        };
        if route["b"].as_array().is_some_and(|b| !b.is_empty()) {
            let mut merged = match body.take() {
                None => Map::new(),
                Some(Value::Object(map)) => map,
                Some(_) => return Err("Enter the additional settings as a JSON object".into()),
            };
            merged.extend(fields);
            body = Some(merged.into());
        }
        if let Some(Value::Object(body)) = &mut body {
            self.defaults(operation, body)?;
        }
        let write = method != "GET";
        let mut target = None;
        match codec {
            "documents" => {
                let mut entry = body.take().unwrap_or_default();
                entry["type"] = segments[segments.len() - 2].clone().into();
                body = Some(json!([entry]));
            }
            "sync" if operation != "syncCustom" => {
                let mut entry = body.take().unwrap_or_default();
                if !entry["payload"].as_array().is_some_and(|p| !p.is_empty()) {
                    return Err("Enter at least one record as a JSON list".into());
                }
                entry["action"] = if operation == "remove" {
                    "delete"
                } else {
                    "upsert"
                }
                .into();
                body = Some(json!([entry]));
            }
            "sync" if !body.as_ref().is_some_and(Value::is_array) => {
                return Err("Enter the operations as a JSON list".into());
            }
            _ => {
                target = body
                    .as_ref()
                    .and_then(|b| b["id"].as_str())
                    .map(String::from);
            }
        }
        let req = if codec == "form" {
            self.form(&segments, body.unwrap_or_default())?
        } else {
            self.request(method, &segments, &query, body.as_ref(), write)?
        };
        let answer = self.send(&req, write, target.as_deref())?;
        self.answer(codec, answer)
    }

    /// Values Shopware requires but does not document.
    fn defaults(&self, operation: &str, body: &mut Map<String, Value>) -> Result<(), String> {
        let extension = match operation {
            "iterateIndexer" => {
                body.entry("offset").or_insert(json!(0));
                return Ok(());
            }
            "mediaFromContent" => self.config.text("extension")?,
            "mediaFromUrl" | "linkMedia" => body["url"]
                .as_str()
                .and_then(|u| url::Url::parse(u).ok())
                .and_then(|u| u.path().rsplit('/').next().map(String::from))
                .and_then(|name| name.rsplit_once('.').map(|(_, e)| e.to_owned())),
            _ => return Ok(()),
        };
        // Shopware reads the file type from this name, not from the file.
        if let (Some(name), Some(extension)) = (body.get("fileName"), extension) {
            let name = name.as_str().unwrap_or_default();
            let suffix = format!(".{}", extension.trim().trim_start_matches('.'));
            if !name.to_lowercase().ends_with(&suffix.to_lowercase()) {
                let name = format!("{name}{suffix}");
                body.insert("fileName".into(), name.into());
            }
        }
        Ok(())
    }

    fn answer(&self, codec: &str, answer: host::HttpResponse) -> Result<Vec<String>, String> {
        if answer.body.iter().all(u8::is_ascii_whitespace) {
            return self.one(answer, json!({"success": true}));
        }
        if codec == "text" {
            let content = std::str::from_utf8(&answer.body)
                .map_err(|_| "Shopware returned a file instead of text")?
                .to_owned();
            return self.one(answer, json!({"content": content}));
        }
        let mut body = parse(&answer)?;
        // The sign-in token is the purpose of its operation, and has its own key.
        reply::strip(&mut body, false);
        if codec == "documents" {
            let problems = reply::problems(&answer.body);
            let failed = match &body["errors"] {
                Value::Array(errors) => !errors.is_empty(),
                Value::Object(errors) => !errors.is_empty(),
                _ => false,
            };
            if failed {
                let text = if problems.is_empty() {
                    body["errors"].to_string().chars().take(300).collect()
                } else {
                    problems.join("; ")
                };
                return Err(format!("Shopware created no document. {text}"));
            }
            if !self.config.flag("useRawData")? {
                body = body["data"].take();
            }
        }
        if self.config.flag("useRawData")? {
            return Ok(vec![reply::envelope(&answer, body).to_string()]);
        }
        Ok(match body {
            Value::Array(values) => values.into_iter().map(item).collect(),
            value => vec![item(value)],
        })
    }

    /// Multipart body with the entered content as its only file.
    fn form(&self, segments: &[String], body: Value) -> Result<host::HttpRequest, String> {
        const BOUNDARY: &str = "wormation-6f1c2b7e9a";
        let mut fields = match body {
            Value::Object(map) => map,
            _ => Map::new(),
        };
        let content = fields.remove("file").unwrap_or_default();
        let content = content.as_str().unwrap_or_default();
        let bytes = match self.config.literal("contentEncoding").unwrap_or("text") {
            "text" => content.as_bytes().to_vec(),
            "base64" => base64(content).ok_or("Enter valid Base64 for File content")?,
            _ => return Err("Choose a content format".into()),
        };
        let mut parts = vec![];
        let mut out = vec![];
        criteria::flatten("", &fields.into(), &mut parts);
        for (name, value) in &parts {
            if value.contains(BOUNDARY) {
                return Err("The file details contain an unsupported value".into());
            }
            out.extend(
                format!("--{BOUNDARY}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n")
                    .bytes(),
            );
        }
        let extension = self
            .config
            .text("extension")?
            .ok_or("Fill in File extension")?;
        let extension = extension.trim().trim_start_matches('.').to_owned();
        if extension.is_empty() || !extension.bytes().all(|b| b.is_ascii_alphanumeric()) {
            return Err("Enter the file extension with letters and digits only".into());
        }
        out.extend(
            format!("--{BOUNDARY}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"upload.{extension}\"\r\nContent-Type: application/octet-stream\r\n\r\n").bytes(),
        );
        out.extend(bytes);
        out.extend(format!("\r\n--{BOUNDARY}--\r\n").bytes());
        if out.len() > BODY_LIMIT as usize {
            return Err("The file is larger than 10 MiB. Use Add from a URL".into());
        }
        let mut req = self.request("POST", segments, &vec![], None, true)?;
        req.headers.push((
            "content-type".into(),
            format!("multipart/form-data; boundary={BOUNDARY}"),
        ));
        req.body = Some(out);
        Ok(req)
    }

    fn download(&self, route: &Value) -> Result<Vec<String>, String> {
        let template = route["p"].as_str().unwrap_or_default();
        let media = template.starts_with("/_action/media/");
        let first = |name: &str| -> Result<String, String> {
            let value = self
                .config
                .text(name)?
                .ok_or_else(|| format!("Fill in {}", self.label(name)))?;
            id(&value, &self.label(name))
        };
        let (key, record) = if media {
            ("mediaId", first("mediaId")?)
        } else {
            ("documentId", first("documentId")?)
        };
        let mut info = json!({});
        // The link code and the public address are part of the record.
        if media || template.contains("{deepLinkCode}") {
            let (entity, names): (_, &[&str]) = if media {
                ("media", &["fileName", "fileExtension", "url"])
            } else {
                ("document", &["deepLinkCode"])
            };
            let query = names
                .iter()
                .enumerate()
                .map(|(i, name)| (format!("includes[{entity}][{i}]"), (*name).to_owned()))
                .collect();
            let path = [entity.to_owned(), record.clone()];
            let req = self.request("GET", &path, &query, None, false)?;
            info = parse(&self.send(&req, false, None)?)?["data"].take();
        }
        let mut segments = vec![];
        for part in template[1..].split('/') {
            segments.push(match part {
                "{mediaId}" | "{documentId}" => record.clone(),
                "{deepLinkCode}" => segment(
                    info["deepLinkCode"]
                        .as_str()
                        .ok_or("This document has no download link")?,
                    "the link code",
                )?,
                "{format}" => segment(
                    &self.config.text("format")?.ok_or("Fill in File format")?,
                    "File format",
                )?,
                part => part.to_owned(),
            });
        }
        let mut req = self.request("GET", &segments, &vec![], None, false)?;
        req.headers = vec![("accept".into(), "*/*".into())];
        req.max_response_bytes = FILE_LIMIT;
        let mut result = Map::new();
        result.insert(key.into(), record.into());
        let name = match (info["fileName"].as_str(), info["fileExtension"].as_str()) {
            (Some(name), Some(extension)) => Some(format!("{name}.{extension}")),
            _ => None,
        };
        let file: Value = match self.client.download(&req) {
            Ok(text) => {
                serde_json::from_str(&text).map_err(|_| "The host returned no file reference")?
            }
            Err(error) if media && error.contains("status 30") => {
                let url = info["url"]
                    .as_str()
                    .ok_or("Shopware redirected the download to an unknown address")?;
                result.insert("fileName".into(), json!(name));
                result.insert("url".into(), url.into());
                return Ok(vec![Value::Object(result).to_string()]);
            }
            Err(error) => {
                return Err(format!(
                    "Download failed: {}. Check the record, its permissions and the 64 MiB limit",
                    error.trim_end_matches('.')
                ));
            }
        };
        let sent =
            reply::header(&file["headers"], "content-disposition").and_then(reply::file_name);
        result.insert("fileName".into(), json!(name.or(sent)));
        if let Some(kind) = reply::header(&file["headers"], "content-type") {
            result.insert("mimeType".into(), kind.into());
        }
        result.insert("binary".into(), file["binary"].clone());
        Ok(vec![Value::Object(result).to_string()])
    }

    fn upload(&self, route: &Value, operation: &str) -> Result<Vec<String>, String> {
        let mut query = self.query(route)?;
        if operation == "uploadDocumentV2" && !query.iter().any(|(k, _)| k == "orderVersionId") {
            query.push(("orderVersionId".into(), LIVE.into()));
        }
        let mut record = None;
        if operation == "uploadMedia" {
            let mut body = self.fields(&route["b"])?;
            if let Some(value) = self.config.text("newId")? {
                body.insert("id".into(), id(&value, "New record ID")?.into());
            }
            // Shopware rejects an empty object.
            body.entry("private").or_insert(json!(false));
            let detail = vec![("_response".into(), "detail".into())];
            let req = self.request("POST", &["media".into()], &detail, Some(&body.into()), true)?;
            let saved = parse(&self.send(&req, true, None)?)?;
            let new = saved["data"]["id"].as_str().unwrap_or_default();
            record = Some(id(new, "the new media record")?);
        }
        let mut segments = vec![];
        if let Some(new) = &record {
            segments.extend([
                "_action".into(),
                "media".into(),
                new.clone(),
                "upload".into(),
            ]);
        } else {
            segments = self.path(route)?;
        }
        let mut req = self.request("POST", &segments, &query, None, true)?;
        req.max_response_bytes = 65_536;
        let media = self
            .config
            .text("mimeType")?
            .unwrap_or_else(|| "application/octet-stream".into());
        let metadata = json!({"format": "raw", "mediaType": media.trim()}).to_string();
        let suffix = record
            .as_ref()
            .map(|id| format!(" The media record {id} has no file yet. Use Replace an existing file to add it, or delete it."))
            .unwrap_or_default();
        let answer = self.client.upload(&req, &metadata).map_err(|e| {
            format!(
                "Upload failed: {}. Check Shopware before you repeat it.{suffix}",
                e.trim_end_matches('.')
            )
        })?;
        if !(200..300).contains(&answer.status) {
            return Err(reply::http_error(&answer, self.base) + &suffix);
        }
        let mut result = if answer.body.is_empty() {
            json!({})
        } else {
            parse(&answer)?
        };
        if segments[1] == "media" {
            result["mediaId"] = segments[2].clone().into();
        } else if segments[1] == "document" {
            result["documentId"] = segments[2].clone().into();
        }
        for (key, value) in query {
            if matches!(key.as_str(), "fileName" | "extension") {
                result[key] = value.into();
            }
        }
        Ok(vec![result.to_string()])
    }
}

fn parse(answer: &host::HttpResponse) -> Result<Value, String> {
    serde_json::from_slice(&answer.body).map_err(|_| {
        "Shopware did not return JSON. Check that the API base URL points to the Admin API, such as https://shop.example.com/api".into()
    })
}

fn item(value: Value) -> String {
    if value.is_object() {
        value.to_string()
    } else {
        json!({ "value": value }).to_string()
    }
}

#[derive(serde::Deserialize)]
struct Page<'a> {
    #[serde(borrow)]
    data: &'a RawValue,
}

/// Copy records as text. Only pages that may contain a secret are parsed.
fn rows(resource: &str, body: &[u8]) -> Result<Vec<String>, String> {
    let error = || {
        "Shopware did not return records. Check that the API base URL points to the Admin API, such as https://shop.example.com/api".to_owned()
    };
    let page: Page = serde_json::from_slice(body).map_err(|_| error())?;
    let data = page.data.get();
    let records: Vec<&RawValue> = if data.starts_with('[') {
        serde_json::from_str(data).map_err(|_| error())?
    } else {
        vec![page.data]
    };
    let recovery = resource.ends_with("-recovery");
    records
        .into_iter()
        .map(|record| {
            let text = record.get();
            if !text.starts_with('{') || reply::suspicious(text, recovery) {
                let mut value: Value = serde_json::from_str(text).map_err(|_| error())?;
                reply::strip(&mut value, recovery);
                return Ok(item(value));
            }
            Ok(text.to_owned())
        })
        .collect()
}

fn custom_path(path: &str) -> Result<Vec<String>, String> {
    let path = path.trim();
    let hint = "Enter a path below the API base URL, such as /product. Add query parameters in their own field";
    if path.contains(['?', '#', '%', '\\', ':']) || path.chars().any(char::is_control) {
        return Err(hint.into());
    }
    let path = path.strip_prefix('/').unwrap_or(path);
    let segments: Vec<_> = path.split('/').map(String::from).collect();
    if segments
        .iter()
        .any(|s| matches!(s.as_str(), "" | "." | ".."))
    {
        return Err(hint.into());
    }
    match segments[0].as_str() {
        "api" => {
            Err("Leave out /api. The API base URL in the connection already contains it".into())
        }
        "oauth" => Err("Sign-in paths are not available. The connection signs in for you".into()),
        _ => Ok(segments),
    }
}

fn base64(text: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(text.len() / 4 * 3);
    let (mut buffer, mut bits, mut padding) = (0u32, 0, 0);
    for byte in text.bytes().filter(|b| !b.is_ascii_whitespace()) {
        let value = match byte {
            b'A'..=b'Z' => byte - b'A',
            b'a'..=b'z' => byte - b'a' + 26,
            b'0'..=b'9' => byte - b'0' + 52,
            b'+' | b'-' => 62,
            b'/' | b'_' => 63,
            b'=' => {
                padding += 1;
                continue;
            }
            _ => return None,
        };
        if padding > 0 {
            return None;
        }
        buffer = buffer << 6 | u32::from(value);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((buffer >> bits) as u8);
            buffer &= (1 << bits) - 1;
        }
    }
    (padding <= 2 && bits < 6 && buffer == 0).then_some(out)
}
