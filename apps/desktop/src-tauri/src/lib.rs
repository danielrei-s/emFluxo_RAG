//! Shell Tauri do emFluxo (F12-T01): superfície mínima. O ciclo de vida do motor
//! chega na F12-T02 e os comandos de ficheiros na F12-T04.

/// Arranca a aplicação.
///
/// # Panics
/// Se o runtime do Tauri não conseguir iniciar (sem janela não há nada a fazer).
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .run(tauri::generate_context!())
        .expect("erro ao executar a aplicação Tauri");
}
