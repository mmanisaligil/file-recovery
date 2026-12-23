//! The app window. It starts the Python tool that comes with it, shows its page, and ends it when the window closes.
//!
//! The page gets no access to Tauri: there are no commands and no capabilities. Everything the tool can do goes
//! through its own server on 127.0.0.1, exactly as when it runs from source in a browser.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};

use tauri::webview::{DownloadEvent, NewWindowResponse};
use tauri::{Manager, Url, WebviewUrl, WebviewWindowBuilder};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Starts the server and returns it with the port it chose. It ends itself when this process goes away, because that
/// closes its input. The child is kept so the input stays open until then.
fn start_tool(runtime: &Path) -> Result<(Child, u16), String> {
    let mut child = Command::new(runtime.join("python.exe"))
        .args(["-B", "-m", "recovery", "--window"])
        .current_dir(runtime)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| format!("A part of the program is missing or was blocked. Install it again.\n\n{e}"))?;
    let mut line = String::new();
    if let Some(out) = child.stdout.take() {
        let _ = BufReader::new(out).read_line(&mut line);
    }
    match line.trim().split_once(' ') {
        Some(("READY", port)) => match port.parse() {
            Ok(port) => Ok((child, port)),
            Err(_) => Err("The program gave an unexpected answer when it started.".into()),
        },
        Some(("ERROR", text)) => Err(text.into()),
        _ => Err("The program stopped while it was starting. Install it again.".into()),
    }
}

/// Windows programs don't all accept the `\\?\` form that Rust can return.
fn plain(path: PathBuf) -> PathBuf {
    match path.to_str().and_then(|p| p.strip_prefix(r"\\?\")) {
        Some(p) if !p.starts_with("UNC") => PathBuf::from(p),
        _ => path,
    }
}

fn show_error(text: &str) {
    #[link(name = "user32")]
    extern "system" {
        fn MessageBoxW(owner: isize, text: *const u16, title: *const u16, kind: u32) -> i32;
    }
    let wide = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<u16>>();
    let (text, title) = (wide(text), wide("File Recovery"));
    // SAFETY: both strings end in a zero and outlive the call.
    unsafe { MessageBoxW(0, text.as_ptr(), title.as_ptr(), 0x10) };
}

fn main() {
    let app = tauri::Builder::default()
        .build(tauri::generate_context!())
        .expect("the window system could not start");

    let started = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())
        .and_then(|dir| start_tool(&plain(dir).join("runtime")));
    let (child, port) = match started {
        Ok(started) => started,
        Err(text) => {
            show_error(&text);
            std::process::exit(1);
        }
    };

    let home: Url = format!("http://127.0.0.1:{port}/").parse().expect("a valid address");
    let (here, also_here) = (home.origin(), home.origin());
    let window = WebviewWindowBuilder::new(&app, "main", WebviewUrl::External(home))
        .title("File Recovery")
        .inner_size(1280.0, 820.0)
        .min_inner_size(480.0, 480.0)
        .incognito(true) // keeps previews of recovered files out of the browser's cache on disk
        .zoom_hotkeys_enabled(true)
        .on_navigation(move |url| url.origin() == here)
        // Only the link that shows a recovered PDF in a window of its own.
        .on_new_window(move |url, _| {
            if url.origin() == also_here { NewWindowResponse::Allow } else { NewWindowResponse::Deny }
        })
        // Saving goes through Recover, which never writes to the drive being searched. The PDF viewer would not check.
        .on_download(|_, event| !matches!(event, DownloadEvent::Requested { .. }))
        .build();
    if let Err(e) = window {
        show_error(&format!("The window could not be opened. Microsoft Edge WebView2 may be missing.\n\n{e}"));
        std::process::exit(1);
    }

    app.run(|_, _| {});
    drop(child);
}
