mod commands;
mod window;

use tauri::Manager;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // The frontend is embedded into this native process by Tauri.
    tauri::Builder::default()
        .plugin(tauri_plugin_store::Builder::default().build())
        .plugin(tauri_plugin_single_instance::init(|_app, _args, _cwd| {
            // Single instance callback - focus existing window
        }))
        .setup(|app| {
            if cfg!(debug_assertions) {
                app.handle().plugin(
                    tauri_plugin_log::Builder::default()
                        .level(log::LevelFilter::Info)
                        .build(),
                )?;
            }

            // Create system tray
            window::tray::create_tray(app);

            if std::env::args().any(|argument| argument == "--diagnostics") {
                if let Some(webview) = app.get_webview_window("pet") {
                    webview.set_title("PAIMON_DIAG pending")?;
                }
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::window_cmd::get_cursor_pos,
            commands::voice_cmd::gptsovits_status,
            commands::voice_cmd::start_gptsovits,
            commands::voice_cmd::stop_gptsovits,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
