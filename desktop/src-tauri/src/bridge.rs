use std::{
    collections::HashMap,
    sync::{atomic::{AtomicBool, Ordering}, Mutex},
    time::Duration,
};

use reqwest::{redirect::Policy, Client, Method, Response};
use serde::Serialize;
use serde_json::{json, Value};
use tauri::{ipc::Channel, State, WebviewWindow};
use tokio::sync::oneshot;

use crate::Host;

type Result<T> = std::result::Result<T, &'static str>;
const OFFLINE: &str = "disconnected";
const DENIED: &str = "forbidden";
const MAX_REPLY: usize = 16 * 1024 * 1024;

#[derive(Serialize)]
pub struct Reply {
    pub status: u16,
    pub reply: Value,
}

pub struct Bridge {
    pub detached: AtomicBool,
    origin: String,
    secret: String,
    csrf: Mutex<Option<String>>,
    http: Client,
    subscriptions: Mutex<HashMap<String, oneshot::Sender<()>>>,
}

pub fn local(url: &tauri::Url) -> bool {
    let origin = if cfg!(windows) { "http://tauri.localhost" } else { "tauri://localhost" };
    url.as_str().strip_prefix(origin).is_some_and(|tail| tail.starts_with('/'))
        && matches!(url.path(), "/" | "/index.html")
        && url.query().is_none()
}

fn authorize(window: &WebviewWindow) -> Result<()> {
    if window.label() != "main" || !local(&window.url().map_err(|_| DENIED)?) {
        return Err(DENIED);
    }
    Ok(())
}

fn identifier(value: &str) -> bool {
    (1..=128).contains(&value.len())
        && value.bytes().all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
}

fn route(method: &str, path: &str) -> Result<Method> {
    if path.len() > 4096 || path.contains(['#', '\\']) {
        return Err(DENIED);
    }
    let (base, query) = path.split_once('?').unwrap_or((path, ""));
    let parts: Vec<_> = base.split('/').collect();
    let keys: &[&str] = match (method, parts.as_slice()) {
        ("GET", ["", "jobs"]) => &["limit", "offset", "status"],
        ("GET", ["", "jobs", id]) if identifier(id) => &["limit", "cursor", "detail"],
        ("GET", ["", "library"]) => &["query", "uploader", "bvid", "asset_kind", "archive_id",
            "root_id", "limit", "cursor", "offset"],
        ("GET", ["", "bootstrap" | "health" | "presets" | "settings" | "basket"])
        | ("GET", ["", "auth", "status"])
        | ("POST", ["", "jobs" | "inspect" | "presets" | "explore"])
        | ("POST", ["", "basket", "edit" | "preview" | "submit"])
        | ("POST", ["", "tracks", "plan"])
        | ("POST", ["", "auth", "qr", "start" | "poll"])
        | ("POST", ["", "auth", "logout"])
        | ("POST", ["", "batch", "validate" | "submit"])
        | ("POST", ["", "library", "verify" | "locate" | "repair"]) => &[],
        ("GET", ["", "library", id])
        | ("GET" | "PUT", ["", "presets", id])
        | ("POST", ["", "jobs", id, "pause" | "resume" | "cancel" | "retry_failed"])
            if identifier(id) => &[],
        _ => return Err(DENIED),
    };
    if path != base && (query.is_empty() || query.chars().any(char::is_control)
        || query.split('&').any(|arg| !arg.split_once('=').is_some_and(|(k, _)| keys.contains(&k)))) {
        return Err(DENIED);
    }
    Method::from_bytes(method.as_bytes()).map_err(|_| DENIED)
}

fn strip_tokens(value: &mut Value) {
    match value {
        Value::Object(fields) => {
            fields.remove("csrf_token");
            fields.remove("token");
            fields.remove("secret");
            for child in fields.values_mut() {
                strip_tokens(child);
            }
        }
        Value::Array(items) => items.iter_mut().for_each(strip_tokens),
        _ => {}
    }
}

impl Bridge {
    pub fn new(port: u16, secret: String) -> Result<Self> {
        let http = Client::builder()
            .no_proxy()
            .redirect(Policy::none())
            .retry(reqwest::retry::never())
            .connect_timeout(Duration::from_secs(2))
            .read_timeout(Duration::from_secs(30))
            .build().map_err(|_| OFFLINE)?;
        Ok(Self {
            detached: AtomicBool::new(false),
            origin: format!("http://127.0.0.1:{port}"),
            secret,
            csrf: Mutex::new(None),
            http,
            subscriptions: Mutex::new(HashMap::new()),
        })
    }

    pub async fn request(&self, method: &str, path: &str, body: Value) -> Result<Reply> {
        let verb = route(method, path)?;
        let mut request = self.http.request(verb.clone(), format!("{}/api{path}", self.origin))
            .header("X-Kilidown-Session", &self.secret)
            .timeout(Duration::from_secs(if path == "/bootstrap" { 5 } else { 60 }));
        if verb != Method::GET {
            if !body.is_object() || body.to_string().len() > 4 * 1024 * 1024 {
                return Err(DENIED);
            }
            let token = self.csrf.lock().unwrap().clone().ok_or(DENIED)?;
            request = request.header("Origin", &self.origin)
                .header("X-Kilidown-Token", token).json(&body);
        } else if !body.is_null() {
            return Err(DENIED);
        }
        let mut response = request.send().await.map_err(|_| OFFLINE)?;
        let status = response.status().as_u16();
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| OFFLINE)? {
            if bytes.len() + chunk.len() > MAX_REPLY {
                return Err(OFFLINE);
            }
            bytes.extend_from_slice(&chunk);
        }
        let mut reply: Value = serde_json::from_slice(&bytes).map_err(|_| OFFLINE)?;
        if path == "/bootstrap" && status == 200 && reply["ok"] == true {
            let token = reply["data"]["csrf_token"].as_str()
                .or_else(|| reply["data"]["token"].as_str())
                .filter(|s| !s.is_empty()).ok_or(OFFLINE)?;
            *self.csrf.lock().unwrap() = Some(token.to_owned());
        }
        strip_tokens(&mut reply);
        Ok(Reply { status, reply })
    }

    pub async fn data(&self, method: &str, path: &str, body: Value) -> Result<Value> {
        let mut result = self.request(method, path, body).await?;
        if result.status != 200 || result.reply["ok"] != true {
            return Err(OFFLINE);
        }
        Ok(result.reply["data"].take())
    }

    pub fn disconnect(&self) {
        self.subscriptions.lock().unwrap().clear();
        self.csrf.lock().unwrap().take();
    }
}

#[tauri::command]
pub async fn api_request(window: WebviewWindow, host: State<'_, Host>, path: String,
                         method: String, body: Option<Value>) -> Result<Reply> {
    authorize(&window)?;
    if host.closing.load(Ordering::Acquire) {
        return Err(OFFLINE);
    }
    if path == "/bootstrap" && method == "GET" {
        host.reconnect().await?;
    }
    let state = host.session.read().await;
    let session = state.as_ref().ok_or(OFFLINE)?;
    if !session.tools_ready && method != "GET" {
        return Err("missing_tools");
    }
    let bridge = session.bridge.clone();
    drop(state);
    let result = bridge.request(&method, &path, body.unwrap_or(Value::Null)).await?;
    if let Some(guarantee) = result.reply["data"]["background_guarantee"].as_str() {
        bridge.detached.store(guarantee == "detached", Ordering::Release);
    }
    Ok(result)
}

// Sidecar emits LF-delimited job.snapshot and done events only.
async fn forward(mut response: Response, events: &Channel<Value>) -> Result<()> {
    if !response.status().is_success() {
        return Err(OFFLINE);
    }
    let mut pending = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| OFFLINE)? {
        for byte in chunk {
            pending.push(byte);
            if pending.len() > MAX_REPLY {
                return Err(OFFLINE);
            }
            if pending.ends_with(b"\n\n") {
                let frame = std::str::from_utf8(&pending).map_err(|_| OFFLINE)?;
                if frame.starts_with("event: done\n") {
                    return events.send(json!({"done": true})).map_err(|_| OFFLINE);
                }
                let data = frame.strip_prefix("event: job.snapshot\ndata: ").ok_or(OFFLINE)?;
                let mut reply: Value = serde_json::from_str(data).map_err(|_| OFFLINE)?;
                if reply["ok"] != true {
                    return Err(OFFLINE);
                }
                strip_tokens(&mut reply);
                events.send(reply).map_err(|_| OFFLINE)?;
                pending.clear();
            }
        }
    }
    Err(OFFLINE)
}

#[tauri::command]
pub async fn watch(window: WebviewWindow, host: State<'_, Host>, id: String,
                   subscription: String, events: Channel<Value>) -> Result<()> {
    authorize(&window)?;
    if host.closing.load(Ordering::Acquire) || !identifier(&id) || !identifier(&subscription) {
        return Err(DENIED);
    }
    let state = host.session.read().await;
    let bridge = &state.as_ref().ok_or(OFFLINE)?.bridge;
    let (send, cancel) = oneshot::channel();
    {
        let mut active = bridge.subscriptions.lock().unwrap();
        if active.len() >= 64 || active.contains_key(&subscription) {
            return Err(DENIED);
        }
        active.insert(subscription.clone(), send);
    }
    let request = bridge.http.get(format!("{}/api/jobs/{id}/events", bridge.origin))
        .header("X-Kilidown-Session", &bridge.secret);
    drop(state);
    let result = tokio::select! {
        _ = cancel => return Ok(()),
        result = async {
            let response = request.send().await.map_err(|_| OFFLINE)?;
            forward(response, &events).await
        } => result,
    };
    if let Some(session) = host.session.read().await.as_ref() {
        session.bridge.subscriptions.lock().unwrap().remove(&subscription);
    }
    result
}

#[tauri::command]
pub async fn unwatch(window: WebviewWindow, host: State<'_, Host>, subscription: String) -> Result<()> {
    authorize(&window)?;
    if let Some(session) = host.session.read().await.as_ref() {
        session.bridge.subscriptions.lock().unwrap().remove(&subscription);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reject_untrusted_routes_and_origins() {
        for path in ["/jobs/../health", "/jobs/%2f", "//evil", "/jobs?url=x", "/jobs/a/run"] {
            assert!(route("GET", path).is_err());
        }
        assert!(route("POST", "/jobs/job_1/retry_failed").is_ok());
        assert!(route("GET", "/jobs/job_1/retry_failed").is_err());
        assert!(!local(&"http://tauri.localhost.evil/".parse().unwrap()));
        assert!(!local(&"https://localhost/".parse().unwrap()));
    }

    #[test]
    fn redact_nested_credentials() {
        let mut value = json!({"data": [{"token": "a", "csrf_token": "b", "ok": true}]});
        strip_tokens(&mut value);
        assert_eq!(value, json!({"data": [{"ok": true}]}));
    }
}
