// A4S 客户端 Tauri 入口：拉起本地 Python 后端 + 托盘常驻 + 主窗口显隐。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    fs::File,
    net::{SocketAddr, TcpStream},
    process::{Child, Command, Stdio},
    sync::Mutex,
    time::{Duration, Instant},
};

use tauri::{
    path::BaseDirectory,
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Manager,
};

const BACKEND_PORT: u16 = 18765;

/// 保存 sidecar 句柄，退出时结束进程，避免残留后端。
struct BackendProcess(Mutex<Option<Child>>);

fn spawn_backend(app: &tauri::AppHandle) -> Result<Child, Box<dyn std::error::Error>> {
    let exe = app
        .path()
        .resolve("binaries/a4s-backend/a4s-backend.exe", BaseDirectory::Resource)?;
    let data_dir = app.path().app_data_dir()?;
    std::fs::create_dir_all(&data_dir)?;

    let log_path = data_dir.join("backend.log");
    let mut command = Command::new(exe);
    command
        .env("A4S_PORT", BACKEND_PORT.to_string())
        .env("A4S_DATA_DIR", &data_dir)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .current_dir(&data_dir)
        .stdin(Stdio::null());

    if let Ok(file) = File::create(&log_path) {
        if let Ok(err) = file.try_clone() {
            command.stdout(Stdio::from(file)).stderr(Stdio::from(err));
        }
    }

    Ok(command.spawn()?)
}

fn wait_for_backend() {
    let addr: SocketAddr = ([127, 0, 0, 1], BACKEND_PORT).into();
    let deadline = Instant::now() + Duration::from_secs(30);
    while Instant::now() < deadline {
        if TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok() {
            return;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            // 开发态由 start.bat 单独启动 8000 端口后端，Tauri 只连 Vite 代理。
            #[cfg(not(debug_assertions))]
            {
                match spawn_backend(app.handle()) {
                    Ok(child) => {
                        app.manage(BackendProcess(Mutex::new(Some(child))));
                        wait_for_backend();
                    }
                    Err(err) => eprintln!("启动本地后端失败：{err}"),
                }
            }

            let mut tray = TrayIconBuilder::with_id("main")
                .tooltip("A4S 本地知识库")
                .on_tray_icon_event(|tray, event| {
                    // 左键点击托盘：显示并聚焦主窗口
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        if let Some(win) = tray.app_handle().get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                });
            if let Some(icon) = app.default_window_icon().cloned() {
                tray = tray.icon(icon);
            }
            tray.build(app)?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("运行 A4S 桌面端失败")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(state) = app.try_state::<BackendProcess>() {
                    if let Ok(mut guard) = state.0.lock() {
                        if let Some(mut child) = guard.take() {
                            let _ = child.kill();
                            let _ = child.wait();
                        }
                    }
                }
            }
        });
}
