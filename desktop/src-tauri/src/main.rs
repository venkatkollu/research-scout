//! Research Scout desktop shell.
//!
//! The FastAPI backend ships frozen inside the app (PyInstaller, onedir so the
//! server runs in a single killable process). This process picks a free
//! loopback port, starts the backend against it, waits for `/api/health`, then
//! points the window at the UI the backend serves on that port. Closing the
//! window takes the backend down with it; a startup failure lands the user on
//! a readable error page instead of a blank window.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, File};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent};
use url::Url;

/// File name of the PyInstaller output (`.exe` is added on Windows).
const BACKEND_BIN: &str = "research-scout";
/// Must match the defaults in `backend/app/config.py`.
const APP_DIR_LINUX: &str = "research-scout";
const APP_DIR_WINDOWS: &str = "ResearchScout";

/// Shared handle to the backend child; `None` once it has been stopped. The
/// signal handler and the window-close path stop the same child exactly once.
type SharedBackend = Arc<Mutex<Option<Child>>>;

/// Managed tauri state so the exit event can reach the shared handle.
struct Backend(SharedBackend);

/// Same per-user data directory `app/config.py` computes, so the shell's log
/// file sits next to the database and `data/local.json`.
fn user_data_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("RESEARCH_SCOUT_HOME") {
        if !dir.is_empty() {
            return PathBuf::from(dir);
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."));
    if cfg!(windows) {
        std::env::var("APPDATA")
            .ok()
            .map(PathBuf::from)
            .filter(|p| !p.as_os_str().is_empty())
            .map(|p| p.join(APP_DIR_WINDOWS))
            .unwrap_or_else(|| home.join("AppData").join("Roaming").join(APP_DIR_WINDOWS))
    } else if cfg!(target_os = "macos") {
        home.join("Library").join("Application Support").join(APP_DIR_WINDOWS)
    } else {
        std::env::var("XDG_DATA_HOME")
            .ok()
            .filter(|s| !s.is_empty())
            .map(|s| PathBuf::from(s).join(APP_DIR_LINUX))
            .unwrap_or_else(|| home.join(".local").join("share").join(APP_DIR_LINUX))
    }
}

/// A free loopback port: bound and released before the backend binds it.
fn pick_port() -> std::io::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

fn find_binary(dir: &Path, depth: u8) -> Option<PathBuf> {
    if depth == 0 {
        return None;
    }
    for entry in fs::read_dir(dir).ok()?.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if let Some(found) = find_binary(&path, depth - 1) {
                return Some(found);
            }
        } else if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
            if name == BACKEND_BIN || name == format!("{BACKEND_BIN}.exe") {
                return Some(path);
            }
        }
    }
    None
}

/// Where the frozen backend lives: bundled resources first, then (for
/// `tauri dev`) the freshly built copy in the repository.
fn backend_binary(resource_dir: &Path) -> Option<PathBuf> {
    #[cfg(debug_assertions)]
    {
        let base = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("backend")
            .join("dist")
            .join(BACKEND_BIN);
        for candidate in [base.clone(), base.with_extension("exe")] {
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    let exe_dir = std::env::current_exe().ok().and_then(|p| p.parent().map(Path::to_path_buf));
    [Some(resource_dir.to_path_buf()), exe_dir]
        .into_iter()
        .flatten()
        .find_map(|dir| find_binary(&dir, 5))
}

/// Poll `/api/health` until the backend answers or the deadline passes.
fn wait_healthy(port: u16, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Ok(mut stream) = TcpStream::connect(("127.0.0.1", port)) {
            let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
            let request = format!("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
            if stream.write_all(request.as_bytes()).is_ok() {
                let mut buf = [0u8; 512];
                if let Ok(n) = stream.read(&mut buf) {
                    let head = String::from_utf8_lossy(&buf[..n]);
                    if head.starts_with("HTTP/1.1 200") || head.starts_with("HTTP/1.0 200") {
                        return true;
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    false
}

fn error_page(data_dir: &Path, message: &str) -> Option<PathBuf> {
    let path = data_dir.join("start-error.html");
    let html = format!(
        r#"<!doctype html>
<html><head><meta charset="utf-8"><title>Research Scout</title>
<style>
 body {{ font-family: system-ui, sans-serif; background:#0e1726; color:#e8eef7;
        display:flex; align-items:center; justify-content:center; margin:0; min-height:100vh; }}
 .card {{ max-width: 560px; padding: 32px 36px; background:#152238; border:1px solid #26374f;
        border-radius:10px; line-height:1.6; }}
 h1 {{ font-size:20px; margin:0 0 12px; }}
 code {{ background:#0e1726; padding:2px 6px; border-radius:4px; font-size:13px; }}
 p {{ font-size:14px; color:#aebdd2; }}
</style></head>
<body><div class="card">
 <h1>The local backend did not start</h1>
 <p>{message}</p>
 <p>Details are in <code>{log}</code>. Searches, credentials and campaigns all live
 in this app's data folder — nothing was lost.</p>
</div></body></html>"#,
        message = html_escape(message),
        log = html_escape(&data_dir.join("backend.log").display().to_string()),
    );
    fs::write(&path, html).ok()?;
    Some(path)
}

fn html_escape(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

fn stop_backend(backend: &SharedBackend) {
    if let Ok(mut guard) = backend.lock() {
        if let Some(mut child) = guard.take() {
            // PyInstaller's parent would otherwise outlive a plain kill on some
            // platforms; take the whole process group down when we can.
            #[cfg(unix)]
            {
                let pid = child.id();
                let _ = Command::new("kill")
                    .args(["-TERM", &format!("-{pid}")])
                    .status();
            }
            #[cfg(windows)]
            {
                let _ = Command::new("taskkill")
                    .args(["/PID", &child.id().to_string(), "/T", "/F"])
                    .status();
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn main() {
    let backend: SharedBackend = Arc::new(Mutex::new(None));

    // Tauri's cleanup only runs on window close; a signal (system shutdown,
    // `kill`, Ctrl+C) would otherwise leave the backend listening forever.
    {
        let backend = Arc::clone(&backend);
        let _ = ctrlc::set_handler(move || {
            stop_backend(&backend);
            std::process::exit(0);
        });
    }

    tauri::Builder::default()
        .setup(move |app| {
            let data_dir = user_data_dir();
            let _ = fs::create_dir_all(&data_dir);

            let resource_dir = app.path().resource_dir()?;
            let port = pick_port()?;

            let log = File::create(data_dir.join("backend.log"))
                .map_err(|err| format!("cannot write backend.log: {err}"))?;
            let log_err = log.try_clone()?;

            let binary = backend_binary(&resource_dir);
            let child = match &binary {
                Some(bin) => {
                    #[cfg(unix)]
                    {
                        use std::os::unix::fs::PermissionsExt;
                        let _ = fs::set_permissions(bin, fs::Permissions::from_mode(0o755));
                    }
                    Command::new(bin)
                        .env("RESEARCH_SCOUT_PORT", port.to_string())
                        .env("RESEARCH_SCOUT_HOME", &data_dir)
                        .current_dir(&data_dir)
                        .stdout(Stdio::from(log))
                        .stderr(Stdio::from(log_err))
                        .spawn()
                        .map_err(|err| format!("cannot start the backend: {err}"))
                }
                None => Err(format!(
                    "the bundled backend binary was not found under {}",
                    resource_dir.display()
                )),
            };

            let window = app
                .get_webview_window("main")
                .ok_or("main window missing")?;

            match child {
                Ok(child) if wait_healthy(port, Duration::from_secs(90)) => {
                    let url = Url::parse(&format!("http://127.0.0.1:{port}/"))?;
                    window.navigate(url)?;
                    window.show()?;
                    if let Ok(mut guard) = backend.lock() {
                        *guard = Some(child);
                    }
                    app.manage(Backend(backend));
                }
                Ok(mut child) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    show_error(&window, &data_dir, "the backend started but never answered /api/health")?;
                }
                Err(message) => show_error(&window, &data_dir, &message)?,
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Research Scout")
        .run(|app, event| match event {
            RunEvent::ExitRequested { .. } | RunEvent::Exit => {
                if let Some(backend) = app.try_state::<Backend>() {
                    stop_backend(&backend.0);
                }
            }
            _ => {}
        });
}

fn show_error(
    window: &tauri::WebviewWindow,
    data_dir: &Path,
    message: &str,
) -> tauri::Result<()> {
    // Nothing to manage: no backend is running to clean up later.
    if let Some(page) = error_page(data_dir, message) {
        if let Ok(url) = Url::from_file_path(&page) {
            let _ = window.navigate(url);
        }
    }
    window.show()?;
    Ok(())
}
