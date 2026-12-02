//! Shell Tauri do emFluxo: superfície mínima (F12-T01). O motor local é lançado e vigiado
//! daqui (F12-T02); os comandos de ficheiros chegam na F12-T04.

pub mod commands;
pub mod engine;

use engine::{EngineCommand, EngineState, RestartDecision, HANDSHAKE_TIMEOUT};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::{Manager, RunEvent};

/// Processo do motor, partilhado com o vigia e com o fecho da app.
type SharedChild = Arc<Mutex<Option<std::process::Child>>>;

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

/// Vigia: lança o motor, publica o handshake e reinicia com atraso exponencial.
fn supervise(
    app: tauri::AppHandle,
    command: EngineCommand,
    data_dir: PathBuf,
    log_path: PathBuf,
    child: SharedChild,
) {
    let mut starts: Vec<u64> = Vec::new();
    while let RestartDecision::Restart { delay_secs } =
        engine::restart_decision(&starts, now_secs())
    {
        thread::sleep(Duration::from_secs(delay_secs));
        starts.push(now_secs());
        match engine::launch(&command, &data_dir, &log_path, HANDSHAKE_TIMEOUT) {
            Ok((process, info)) => {
                *child.lock().expect("lock") = Some(process);
                app.state::<EngineState>().set_ready(info);
                // Espera que o processo termine (sem manter o lock durante a espera).
                loop {
                    thread::sleep(Duration::from_millis(500));
                    let mut guard = child.lock().expect("lock");
                    let Some(process) = guard.as_mut() else {
                        return; // a app está a fechar
                    };
                    if matches!(process.try_wait(), Ok(Some(_))) {
                        *guard = None;
                        break;
                    }
                }
                app.state::<EngineState>().clear();
            }
            Err(_) => app.state::<EngineState>().clear(),
        }
    }
}

/// Arranca a aplicação.
///
/// # Panics
/// Se o runtime do Tauri não conseguir iniciar (sem janela não há nada a fazer).
pub fn run() {
    let child: SharedChild = Arc::new(Mutex::new(None));
    let child_for_setup = Arc::clone(&child);
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(EngineState::default())
        .invoke_handler(tauri::generate_handler![commands::get_engine_info])
        .setup(move |app| {
            let data_dir = app.path().app_data_dir()?;
            let log_path = app.path().app_log_dir()?.join("engine.log");
            let sidecar = std::env::current_exe()?
                .parent()
                .map(|p| {
                    p.join(if cfg!(windows) {
                        "rag-local.exe"
                    } else {
                        "rag-local"
                    })
                })
                .unwrap_or_default();
            let command = EngineCommand::from_env_or_sidecar(&sidecar);
            let handle = app.handle().clone();
            let child = Arc::clone(&child_for_setup);
            thread::spawn(move || supervise(handle, command, data_dir, log_path, child));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("erro ao construir a aplicação Tauri");
    app.run(move |_handle, event| {
        if matches!(event, RunEvent::Exit) {
            if let Some(mut process) = child.lock().expect("lock").take() {
                let _ = process.kill();
                let _ = process.wait();
            }
        }
    });
}
