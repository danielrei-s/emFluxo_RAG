//! Ciclo de vida do motor local (F12-T02): arranque, handshake, vigilância e reinício.
//!
//! O motor é lançado a partir do Rust (sem plugin de shell, logo a webview não pode executar
//! comandos). Imprime uma linha JSON `{"event":"ready","port":P,"token":T}` no stdout; o
//! token nunca vai para logs nem para `Debug`.

use serde::{Deserialize, Serialize};
use std::fmt;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

/// Janela e limite da política de reinício: no máximo 5 arranques em 10 minutos.
const RESTART_WINDOW_SECS: u64 = 600;
const MAX_STARTS_IN_WINDOW: usize = 5;
const MAX_BACKOFF_SECS: u64 = 30;
/// Tempo máximo à espera da linha `ready`.
pub const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, PartialEq, Eq)]
pub enum EngineError {
    /// O motor ainda não está pronto (ou foi parado).
    NotReady,
    /// Não chegou a linha `ready` a tempo.
    HandshakeTimeout,
    /// A primeira linha do stdout não é um handshake válido.
    BadHandshake(String),
    /// Falha ao lançar o processo.
    Spawn(String),
}

impl fmt::Display for EngineError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::NotReady => write!(f, "o motor local ainda não está pronto"),
            Self::HandshakeTimeout => write!(f, "o motor local não respondeu a tempo"),
            Self::BadHandshake(why) => write!(f, "handshake inválido: {why}"),
            Self::Spawn(why) => write!(f, "não foi possível lançar o motor local: {why}"),
        }
    }
}

impl std::error::Error for EngineError {}

/// Porta e token do servidor local. O `Debug` não mostra o token.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct EngineInfo {
    pub port: u16,
    pub token: String,
}

impl fmt::Debug for EngineInfo {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("EngineInfo")
            .field("port", &self.port)
            .field("token", &"***")
            .finish()
    }
}

/// Programa e argumentos iniciais do motor (os de `serve` acrescentam-se em `launch`).
#[derive(Debug, Clone)]
pub struct EngineCommand {
    pub program: String,
    pub args: Vec<String>,
}

impl EngineCommand {
    /// Em desenvolvimento pode ser `uv run rag-local` (variável `RAG_ENGINE_CMD`, separada por
    /// espaços); em produção, o binário `rag-local` ao lado da aplicação.
    pub fn from_env_or_sidecar(sidecar: &Path) -> Self {
        if let Ok(raw) = std::env::var("RAG_ENGINE_CMD") {
            let mut parts = raw.split_whitespace().map(str::to_string);
            if let Some(program) = parts.next() {
                return Self {
                    program,
                    args: parts.collect(),
                };
            }
        }
        Self {
            program: sidecar.to_string_lossy().into_owned(),
            args: Vec::new(),
        }
    }
}

/// Interpreta a linha de handshake do motor.
pub fn parse_handshake(line: &str) -> Result<EngineInfo, EngineError> {
    let bad = |why: &str| EngineError::BadHandshake(why.to_string());
    let value: serde_json::Value =
        serde_json::from_str(line.trim()).map_err(|_| bad("não é JSON"))?;
    if value.get("event").and_then(|v| v.as_str()) != Some("ready") {
        return Err(bad("evento diferente de ready"));
    }
    let port = value
        .get("port")
        .and_then(serde_json::Value::as_u64)
        .and_then(|p| u16::try_from(p).ok())
        .filter(|p| *p != 0)
        .ok_or_else(|| bad("porta inválida"))?;
    let token = value
        .get("token")
        .and_then(|v| v.as_str())
        .filter(|t| !t.is_empty())
        .ok_or_else(|| bad("token em falta"))?;
    Ok(EngineInfo {
        port,
        token: token.to_string(),
    })
}

/// Lê a primeira linha do stdout com um limite de tempo. O leitor corre numa thread própria,
/// por isso o timeout não depende de o processo fechar o stdout.
fn read_handshake<R: Read + Send + 'static>(
    stdout: R,
    timeout: Duration,
) -> Result<EngineInfo, EngineError> {
    let (sender, receiver) = mpsc::channel();
    thread::spawn(move || {
        let mut line = String::new();
        let _ = BufReader::new(stdout).read_line(&mut line);
        let _ = sender.send(line);
    });
    match receiver.recv_timeout(timeout) {
        Ok(line) => parse_handshake(&line),
        Err(_) => Err(EngineError::HandshakeTimeout),
    }
}

/// Lança o motor (`serve --port 0 --parent-pid <pid> --data-dir <dir>`), espera pelo handshake
/// e envia o stderr para `log_path`. Se falhar, mata o processo.
pub fn launch(
    command: &EngineCommand,
    data_dir: &Path,
    log_path: &Path,
    timeout: Duration,
) -> Result<(Child, EngineInfo), EngineError> {
    if let Some(parent) = log_path.parent() {
        fs::create_dir_all(parent).map_err(|e| EngineError::Spawn(e.to_string()))?;
    }
    let log = File::options()
        .create(true)
        .append(true)
        .open(log_path)
        .map_err(|e| EngineError::Spawn(e.to_string()))?;
    let mut child = Command::new(&command.program)
        .args(&command.args)
        .args([
            "serve",
            "--port",
            "0",
            "--parent-pid",
            &std::process::id().to_string(),
        ])
        .arg("--data-dir")
        .arg(data_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(log))
        .spawn()
        .map_err(|e| EngineError::Spawn(e.to_string()))?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| EngineError::Spawn("sem stdout".into()))?;
    match read_handshake(stdout, timeout) {
        Ok(info) => Ok((child, info)),
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(error)
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum RestartDecision {
    Restart { delay_secs: u64 },
    GiveUp,
}

/// Política de reinício (função pura). `prior_starts` são os instantes (em segundos) dos
/// arranques anteriores; só contam os dos últimos 10 minutos. Atraso: 0, 1, 2, 4, 8 s…;
/// à 5.ª falha na janela desiste e a UI mostra o erro.
pub fn restart_decision(prior_starts: &[u64], now: u64) -> RestartDecision {
    let recent = prior_starts
        .iter()
        .filter(|t| now.saturating_sub(**t) < RESTART_WINDOW_SECS)
        .count();
    if recent >= MAX_STARTS_IN_WINDOW {
        return RestartDecision::GiveUp;
    }
    let delay_secs = if recent == 0 {
        0
    } else {
        (1u64 << (recent - 1)).min(MAX_BACKOFF_SECS)
    };
    RestartDecision::Restart { delay_secs }
}

/// Estado partilhado com os comandos. Só tem valor depois do handshake.
#[derive(Default)]
pub struct EngineState {
    info: Mutex<Option<EngineInfo>>,
}

impl EngineState {
    pub fn set_ready(&self, info: EngineInfo) {
        *self.info.lock().expect("lock") = Some(info);
    }

    pub fn clear(&self) {
        *self.info.lock().expect("lock") = None;
    }

    pub fn info(&self) -> Result<EngineInfo, EngineError> {
        self.info
            .lock()
            .expect("lock")
            .clone()
            .ok_or(EngineError::NotReady)
    }
}
