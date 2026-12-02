//! Testes do ciclo de vida do motor (F12-T02).

use emfluxo_desktop_lib::engine::{
    launch, parse_handshake, restart_decision, EngineCommand, EngineError, EngineInfo, EngineState,
    RestartDecision,
};
use std::path::PathBuf;
use std::time::Duration;

fn python() -> String {
    for candidate in ["python3", "python"] {
        let ok = std::process::Command::new(candidate)
            .arg("--version")
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false);
        if ok {
            return candidate.to_string();
        }
    }
    panic!("python não encontrado para o motor falso");
}

fn fake(mode: &str) -> EngineCommand {
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/fake_engine.py");
    EngineCommand {
        program: python(),
        args: vec![script.to_string_lossy().into_owned(), mode.to_string()],
    }
}

fn scratch(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("emfluxo-engine-{}-{name}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

#[test]
fn parses_handshake() {
    let info = parse_handshake(r#"{"event":"ready","port":4321,"token":"abc","version":"1.0"}"#)
        .expect("handshake válido");
    assert_eq!(
        info,
        EngineInfo {
            port: 4321,
            token: "abc".into()
        }
    );
}

#[test]
fn rejects_bad_handshakes() {
    for line in [
        "",
        "não é json",
        r#"{"event":"starting"}"#,
        r#"{"event":"ready","port":0,"token":"t"}"#,
        r#"{"event":"ready","port":80,"token":""}"#,
        r#"{"event":"ready","port":80}"#,
    ] {
        assert!(
            matches!(parse_handshake(line), Err(EngineError::BadHandshake(_))),
            "{line}"
        );
    }
}

#[test]
fn handshake_timeout() {
    let dir = scratch("timeout");
    let err = launch(
        &fake("slow"),
        &dir,
        &dir.join("engine.log"),
        Duration::from_millis(500),
    )
    .expect_err("sem ready tem de dar timeout");
    assert!(matches!(err, EngineError::HandshakeTimeout), "{err:?}");
}

#[test]
fn launch_reads_ready_and_logs_stderr() {
    let dir = scratch("ok");
    let log = dir.join("engine.log");
    let (mut child, info) =
        launch(&fake("ok"), &dir, &log, Duration::from_secs(20)).expect("arranca");
    assert_eq!((info.port, info.token.as_str()), (4321, "tok-123"));
    child.kill().ok();
    child.wait().ok();
    std::thread::sleep(Duration::from_millis(300));
    let text = std::fs::read_to_string(&log).unwrap_or_default();
    assert!(
        text.contains("fake engine a arrancar"),
        "stderr tem de ir para o log: {text:?}"
    );
}

#[test]
fn garbage_handshake_is_an_error() {
    let dir = scratch("garbage");
    let err = launch(
        &fake("garbage"),
        &dir,
        &dir.join("engine.log"),
        Duration::from_secs(20),
    )
    .expect_err("linha inválida");
    assert!(matches!(err, EngineError::BadHandshake(_)), "{err:?}");
}

#[test]
fn restart_policy_backoff_and_limit() {
    let now = 10_000;
    assert_eq!(
        restart_decision(&[], now),
        RestartDecision::Restart { delay_secs: 0 }
    );
    assert_eq!(
        restart_decision(&[now - 5], now),
        RestartDecision::Restart { delay_secs: 1 }
    );
    assert_eq!(
        restart_decision(&[now - 9, now - 5], now),
        RestartDecision::Restart { delay_secs: 2 }
    );
    assert_eq!(
        restart_decision(&[now - 40, now - 30, now - 20], now),
        RestartDecision::Restart { delay_secs: 4 }
    );
    assert_eq!(
        restart_decision(&[now - 50, now - 40, now - 30, now - 20], now),
        RestartDecision::Restart { delay_secs: 8 }
    );
    let five = [now - 100, now - 80, now - 60, now - 40, now - 20];
    assert_eq!(restart_decision(&five, now), RestartDecision::GiveUp);
    // Arranques com mais de 10 minutos já não contam.
    let old = [now - 700, now - 690, now - 680, now - 670, now - 660];
    assert_eq!(
        restart_decision(&old, now),
        RestartDecision::Restart { delay_secs: 0 }
    );
}

#[test]
fn engine_info_not_exposed_before_ready() {
    let state = EngineState::default();
    assert!(matches!(state.info(), Err(EngineError::NotReady)));
    state.set_ready(EngineInfo {
        port: 1,
        token: "t".into(),
    });
    assert_eq!(state.info().unwrap().port, 1);
    state.clear();
    assert!(matches!(state.info(), Err(EngineError::NotReady)));
}

#[test]
fn engine_info_debug_hides_token() {
    let shown = format!(
        "{:?}",
        EngineInfo {
            port: 9,
            token: "segredo".into()
        }
    );
    assert!(!shown.contains("segredo"));
}

/// Opcional: contra o motor Python real. Ex.: RAG_ENGINE_CMD="uv run rag-local".
#[test]
fn real_engine_handshake_when_configured() {
    let Ok(raw) = std::env::var("RAG_ENGINE_CMD") else {
        return;
    };
    let mut parts = raw.split_whitespace().map(str::to_string);
    let command = EngineCommand {
        program: parts.next().expect("programa"),
        args: parts.collect(),
    };
    let dir = scratch("real");
    let (mut child, info) = launch(
        &command,
        &dir.join("data"),
        &dir.join("engine.log"),
        Duration::from_secs(60),
    )
    .expect("o motor real tem de dar handshake");
    assert!(info.port > 0 && !info.token.is_empty());
    child.kill().ok();
    child.wait().ok();
}
