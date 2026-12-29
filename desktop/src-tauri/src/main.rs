#![cfg_attr(windows, windows_subsystem = "windows")]

mod bridge;
mod storage;

use std::{
    env,
    fs::File,
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{atomic::{AtomicBool, Ordering}, Arc},
    thread,
    time::{Duration, Instant},
};

use bridge::Bridge;
use rfd::{MessageButtons, MessageDialog, MessageDialogResult};
use serde::Deserialize;
use serde_json::{json, Value};
use tauri::{webview::NewWindowResponse, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tokio::{sync::RwLock, time::timeout};

const START_FAILED: &str = "Sidecar unavailable";
type Result<T> = std::result::Result<T, &'static str>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ready {
    v: u8,
    instance: String,
    port: u16,
    pid: u32,
}

#[cfg(all(debug_assertions, feature = "dev-sidecar"))]
fn server_command(_: &Path) -> Result<Command> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().parent().unwrap();
    let python = root.join(if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" });
    storage::validate(&python).map_err(|_| START_FAILED)?;
    let mut command = Command::new(python);
    command.args(["-B", "-I", "-m", "kilidown.entrypoints.desktop"]);
    Ok(command)
}

#[cfg(not(all(debug_assertions, feature = "dev-sidecar")))]
fn server_command(install: &Path) -> Result<Command> {
    use sha2::{Digest, Sha256};
    // The packaging build pins the fixed server role; never search PATH.
    let server = install.join(format!("kilidown-server{}", env::consts::EXE_SUFFIX));
    storage::validate(&server).map_err(|_| START_FAILED)?;
    let expected = option_env!("KILIDOWN_SERVER_SHA256").ok_or(START_FAILED)?;
    let mut digest = Sha256::new();
    let mut file = File::open(&server).map_err(|_| START_FAILED)?;
    std::io::copy(&mut file, &mut digest).map_err(|_| START_FAILED)?;
    if format!("{:x}", digest.finalize()) != expected {
        return Err(START_FAILED);
    }
    Ok(Command::new(server))
}

struct Sidecar(Child);

impl Drop for Sidecar {
    fn drop(&mut self) {
        if let Some(mut pipe) = self.0.stdin.take() {
            let _ = pipe.write_all(b"stop\n");
        }
        let end = Instant::now() + Duration::from_secs(3);
        while Instant::now() < end {
            if matches!(self.0.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

struct Session {
    bridge: Arc<Bridge>,
    process: Sidecar,
    tools_ready: bool,
}

impl Session {
    async fn start(install: &Path) -> Result<Self> {
        let mut command = server_command(install)?;
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let child = command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null())
            .spawn().map_err(|_| START_FAILED)?;
        let mut process = Sidecar(child);
        let secret = rand::random::<[u8; 32]>().map(|b| format!("{b:02x}")).concat();
        let instance = format!("{:032x}", rand::random::<u128>());
        let frame = json!({"v": 1, "secret": secret, "instance": instance});
        let input = process.0.stdin.as_mut().ok_or(START_FAILED)?;
        writeln!(input, "{frame}").map_err(|_| START_FAILED)?;
        let output = process.0.stdout.take().ok_or(START_FAILED)?;
        let (sender, receiver) = tokio::sync::oneshot::channel();
        thread::spawn(move || {
            let mut line = String::new();
            if BufReader::new(output.take(1025)).read_line(&mut line).is_ok()
                && line.len() <= 1024 && line.ends_with('\n') {
                let _ = sender.send(line);
            }
        });
        let line = receiver.await.map_err(|_| START_FAILED)?;
        let ready: Ready = serde_json::from_str(&line).map_err(|_| START_FAILED)?;
        if ready.v != 1 || ready.instance != instance || ready.pid != process.0.id() || ready.port == 0 {
            return Err(START_FAILED);
        }
        let bridge = Bridge::new(ready.port, secret)?;
        let health = bridge.data("GET", "/health", Value::Null).await?;
        if health["status"] != "ok"
            || !health["sqlite_version"].as_str().is_some_and(|s| !s.is_empty())
            || !health["sqlite_source_id"].as_str().is_some_and(|s| !s.is_empty())
            || !matches!(health["worker_state"].as_str(), Some("idle" | "running")) {
            return Err(START_FAILED);
        }
        let tools_ready = health["ffmpeg_available"].as_bool().ok_or(START_FAILED)?;
        Ok(Self { bridge: Arc::new(bridge), process, tools_ready })
    }

    async fn pause(&self) -> Result<()> {
        self.bridge.data("GET", "/bootstrap", Value::Null).await?;
        let mut offset = 0;
        loop {
            let path = format!("/jobs?limit=100&offset={offset}");
            let page = self.bridge.data("GET", &path, Value::Null).await?;
            for job in page["jobs"].as_array().ok_or(START_FAILED)? {
                if matches!(job["status"].as_str(), Some("queued" | "running" | "retry_wait")) {
                    let id = job["job_id"].as_str().ok_or(START_FAILED)?;
                    self.bridge.data("POST", &format!("/jobs/{id}/pause"), json!({})).await?;
                }
            }
            match page["next_cursor"].as_u64() {
                Some(next) if next > offset => offset = next,
                None if page["next_cursor"].is_null() => return Ok(()),
                _ => return Err(START_FAILED),
            }
        }
    }
}

struct Host {
    install: PathBuf,
    session: RwLock<Option<Session>>,
    closing: AtomicBool,
    _lock: File,
}

impl Host {
    async fn reconnect(&self) -> Result<()> {
        let mut state = self.session.write().await;
        if self.closing.load(Ordering::Acquire) {
            return Err(START_FAILED);
        }
        if let Some(session) = state.as_mut() {
            session.bridge.disconnect();
            if session.process.0.try_wait().map_err(|_| START_FAILED)?.is_none() {
                return Ok(());
            }
        }
        state.take();
        *state = Some(timeout(Duration::from_secs(10), Session::start(&self.install))
            .await.map_err(|_| START_FAILED)??);
        Ok(())
    }

    async fn stop(&self, pause: bool) -> Result<()> {
        let mut state = self.session.write().await;
        if let Some(session) = state.as_ref() {
            if pause {
                session.pause().await?;
            }
            session.bridge.disconnect();
        }
        state.take();
        Ok(())
    }
}

fn alert(message: &str) {
    MessageDialog::new().set_title("Kilidown").set_description(message).show();
}

fn close(window: &tauri::Window) {
    let host = window.state::<Host>();
    if host.closing.swap(true, Ordering::AcqRel) {
        return;
    }
    let detached = host.session.try_read().ok().is_some_and(|state| {
        state.as_ref().is_some_and(|session| session.bridge.detached.load(Ordering::Acquire))
    });
    let prompt = if detached {
        "继续已提交任务并退出，或暂停后退出？"
    } else {
        "当前环境无法保证后台任务持续运行。继续已提交任务并退出，或暂停后退出？"
    };
    let choice = MessageDialog::new().set_title("Kilidown").set_description(prompt)
        .set_buttons(MessageButtons::YesNoCancelCustom(
            "继续已提交任务".into(), "暂停后退出".into(), "返回".into()))
        .show();
    let pause = match choice {
        MessageDialogResult::Custom(label) if label == "暂停后退出" => true,
        MessageDialogResult::Custom(label) if label == "继续已提交任务" => false,
        _ => {
            host.closing.store(false, Ordering::Release);
            return;
        }
    };
    let window = window.clone();
    tauri::async_runtime::spawn(async move {
        let host = window.state::<Host>();
        if host.stop(pause).await.is_err() {
            host.closing.store(false, Ordering::Release);
            alert("未能确认全部任务暂停，请检查任务状态。");
        } else {
            window.app_handle().exit(0);
        }
    });
}

fn main() {
    let Ok(storage) = storage::prepare() else {
        alert("请检查安装路径、数据卷、可用空间和目录权限，或切回已打开的 Kilidown 实例。");
        return;
    };
    let host = Host {
        install: storage.install,
        session: RwLock::new(None),
        closing: AtomicBool::new(false),
        _lock: storage.lock,
    };
    if tauri::async_runtime::block_on(host.reconnect()).is_err() {
        alert("本地服务未就绪，请检查安装文件后重试。");
        return;
    }
    let app = tauri::Builder::default()
        .manage(host)
        .invoke_handler(tauri::generate_handler![bridge::api_request, bridge::watch, bridge::unwatch])
        .setup(move |app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Kilidown")
                .inner_size(1180.0, 800.0)
                .data_directory(storage.udf)
                .devtools(false)
                .disable_drag_drop_handler()
                .on_navigation(bridge::local)
                .on_new_window(|_, _| NewWindowResponse::Deny)
                .on_download(|_, _| false)
                .build()?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                close(window);
            }
        })
        .build(tauri::generate_context!());
    match app {
        Ok(app) => app.run(|handle, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                let _ = tauri::async_runtime::block_on(handle.state::<Host>().stop(false));
            }
        }),
        Err(_) => alert("窗口启动失败，请检查系统 WebView 运行时。"),
    }
}
