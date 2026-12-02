//! Comandos expostos à webview (só à nossa janela: não há acesso remoto ao IPC).

use crate::engine::{EngineInfo, EngineState};
use tauri::State;

/// Porta e token do motor local. Falha enquanto o motor não estiver pronto.
#[tauri::command]
pub fn get_engine_info(state: State<'_, EngineState>) -> Result<EngineInfo, String> {
    state.info().map_err(|e| e.to_string())
}
