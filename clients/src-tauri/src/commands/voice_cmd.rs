use serde::Serialize;
use std::fs::{self, OpenOptions};
use std::process::{Child, Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

const HEALTH_URL: &str = "http://127.0.0.1:8021/health";
const CONTROL_URL: &str = "http://127.0.0.1:8021/control";

static CHILD: OnceLock<Mutex<Option<Child>>> = OnceLock::new();

fn child_slot() -> &'static Mutex<Option<Child>> {
    CHILD.get_or_init(|| Mutex::new(None))
}

#[derive(Serialize)]
pub struct GptSovitsStatus {
    running: bool,
    state: String,
    provider: Option<String>,
}

fn health_status() -> Option<GptSovitsStatus> {
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
        .ok()?;
    let response = client.get(HEALTH_URL).send().ok()?;
    if !response.status().is_success() {
        return None;
    }
    let payload: serde_json::Value = response.json().ok()?;
    let loaded = payload.get("loaded").and_then(|value| value.as_bool()) == Some(true);
    Some(GptSovitsStatus {
        running: loaded,
        state: if loaded { "running" } else { "loading" }.to_string(),
        provider: payload
            .get("provider")
            .and_then(|value| value.as_str())
            .map(str::to_string),
    })
}

#[tauri::command]
pub fn gptsovits_status() -> GptSovitsStatus {
    if let Some(status) = health_status() {
        return status;
    }
    let mut slot = child_slot()
        .lock()
        .expect("GPT-SoVITS child mutex poisoned");
    if let Some(child) = slot.as_mut() {
        if child.try_wait().ok().flatten().is_none() {
            return GptSovitsStatus {
                running: false,
                state: "loading".to_string(),
                provider: Some("gpt-sovits-v4".to_string()),
            };
        }
        *slot = None;
    }
    GptSovitsStatus {
        running: false,
        state: "stopped".to_string(),
        provider: None,
    }
}

#[tauri::command]
pub fn start_gptsovits() -> Result<String, String> {
    if health_status().is_some() {
        return Ok("GPT-SoVITS 已经在运行".to_string());
    }
    let python = std::env::var("PAIMON_VOICE_PYTHON").map_err(|_| "请配置 PAIMON_VOICE_PYTHON")?;
    let service_dir = std::env::var("PAIMON_VOICE_SERVICE_DIR").map_err(|_| "请配置 PAIMON_VOICE_SERVICE_DIR")?;
    let log_dir = std::env::temp_dir().join("paimon-companion-voice");
    if !std::path::Path::new(&python).is_file() {
        return Err(format!("找不到 GPT-SoVITS Python：{python}"));
    }
    if !std::path::Path::new(&service_dir).is_dir() {
        return Err(format!("找不到 GPT-SoVITS 服务目录：{service_dir}"));
    }

    let mut slot = child_slot().lock().map_err(|error| error.to_string())?;
    if let Some(child) = slot.as_mut() {
        if child
            .try_wait()
            .map_err(|error| error.to_string())?
            .is_none()
        {
            return Ok("GPT-SoVITS 正在启动".to_string());
        }
        *slot = None;
    }

    fs::create_dir_all(&log_dir).map_err(|error| error.to_string())?;
    let stdout = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_dir.join("gptsovits-desktop.stdout.log"))
        .map_err(|error| error.to_string())?;
    let stderr = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_dir.join("gptsovits-desktop.stderr.log"))
        .map_err(|error| error.to_string())?;

    let mut command = Command::new(&python);
    command
        .args([
            "-m",
            "uvicorn",
            "gptsovits_server:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8021",
        ])
        .current_dir(&service_dir)




        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        .env("is_g2pw", "True")
        .env("PAIMON_DESKTOP_PID", std::process::id().to_string())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));
    #[cfg(target_os = "windows")]
    command.creation_flags(0x08000000);

    let child = command.spawn().map_err(|error| error.to_string())?;
    *slot = Some(child);
    Ok("GPT-SoVITS 正在后台加载，通常需要 20–60 秒".to_string())
}

#[tauri::command]
pub fn stop_gptsovits() -> Result<String, String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(3))
        .build()
        .map_err(|error| error.to_string())?;
    let stopped_remotely = client
        .post(CONTROL_URL)
        .json(&serde_json::json!({"command": "stop"}))
        .send()
        .map(|response| response.status().is_success())
        .unwrap_or(false);

    let mut slot = child_slot().lock().map_err(|error| error.to_string())?;
    if !stopped_remotely {
        if let Some(child) = slot.as_mut() {
            child.kill().map_err(|error| error.to_string())?;
        }
    }
    *slot = None;
    Ok("GPT-SoVITS 已停止；后续语音会回退到 Noiz".to_string())
}
