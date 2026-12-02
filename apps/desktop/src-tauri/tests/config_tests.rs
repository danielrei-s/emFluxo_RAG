//! Testes de configuração de segurança da app desktop (F12-T01, INV-08, INV-11).
//! Leem os JSON reais, por isso falham se alguém afrouxar a CSP ou as capacidades.

use serde_json::Value;
use std::fs;
use std::path::PathBuf;

fn read_json(relative: &str) -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(relative);
    let text = fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    serde_json::from_str(&text).expect("JSON válido")
}

fn csp() -> String {
    read_json("tauri.conf.json")["app"]["security"]["csp"]
        .as_str()
        .expect("csp tem de ser uma string")
        .to_string()
}

fn directive(csp: &str, name: &str) -> Vec<String> {
    csp.split(';')
        .map(str::trim)
        .find_map(|part| {
            let mut tokens = part.split_whitespace();
            (tokens.next() == Some(name)).then(|| tokens.map(str::to_string).collect())
        })
        .unwrap_or_else(|| panic!("diretiva em falta: {name}"))
}

#[test]
fn csp_has_required_directives_and_no_unsafe_eval() {
    let csp = csp();
    assert_eq!(directive(&csp, "default-src"), ["'self'"]);
    assert_eq!(
        directive(&csp, "connect-src"),
        ["'self'", "http://127.0.0.1:*"]
    );
    assert_eq!(directive(&csp, "img-src"), ["'self'", "data:"]);
    assert_eq!(directive(&csp, "style-src"), ["'self'"]);
    assert_eq!(directive(&csp, "script-src"), ["'self'"]);
    assert_eq!(directive(&csp, "object-src"), ["'none'"]);
    assert_eq!(directive(&csp, "frame-ancestors"), ["'none'"]);
    for forbidden in [
        "unsafe-eval",
        "unsafe-inline",
        "*.",
        "https:",
        "ws:",
        "wss:",
    ] {
        assert!(
            !csp.contains(forbidden),
            "a CSP não pode conter {forbidden}"
        );
    }
    // A única origem http permitida é o loopback do motor local (INV-11).
    for token in csp
        .split(|c: char| c.is_whitespace() || c == ';')
        .filter(|t| t.starts_with("http:"))
    {
        assert_eq!(
            token, "http://127.0.0.1:*",
            "origem http não autorizada: {token}"
        );
    }
}

#[test]
fn no_remote_content_and_no_global_tauri() {
    let config = read_json("tauri.conf.json");
    assert_eq!(config["app"]["withGlobalTauri"], Value::Bool(false));
    let windows = config["app"]["windows"].as_array().expect("janelas");
    assert!(!windows.is_empty());
    for window in windows {
        if let Some(url) = window.get("url").and_then(Value::as_str) {
            assert!(
                !url.starts_with("http://") && !url.starts_with("https://"),
                "a janela não pode carregar URLs remotos: {url}"
            );
        }
    }
    let dev_url = config["build"]["devUrl"].as_str().unwrap_or("");
    assert!(dev_url.is_empty() || dev_url.starts_with("http://localhost:"));
    // Um segundo conjunto de regras (dangerousRemoteDomainIpcAccess) abriria o IPC a sites.
    assert!(config["app"]["security"]
        .get("dangerousDisableAssetCspModification")
        .is_none());
}

#[test]
fn capabilities_minimal() {
    let capability = read_json("capabilities/default.json");
    let mut permissions: Vec<String> = capability["permissions"]
        .as_array()
        .expect("permissões")
        .iter()
        .map(|p| match p {
            Value::String(s) => s.clone(),
            Value::Object(o) => o["identifier"].as_str().expect("identifier").to_string(),
            other => panic!("permissão inesperada: {other}"),
        })
        .collect();
    permissions.sort();
    assert_eq!(
        permissions,
        ["core:default", "dialog:allow-open", "opener:allow-open-url"],
        "só estas permissões; novas exigem rever a ADR-0011"
    );
    assert_eq!(capability["windows"], serde_json::json!(["main"]));
    assert!(
        capability.get("remote").is_none(),
        "nenhum domínio remoto no IPC"
    );
}

#[test]
fn open_url_only_for_login_domains() {
    let capability = read_json("capabilities/default.json");
    let scoped = capability["permissions"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["identifier"] == "opener:allow-open-url")
        .expect("opener:allow-open-url com âmbito");
    let urls: Vec<&str> = scoped["allow"]
        .as_array()
        .expect("allow")
        .iter()
        .map(|e| e["url"].as_str().expect("url"))
        .collect();
    assert!(!urls.is_empty());
    for url in urls {
        assert!(url.starts_with("https://"), "só https: {url}");
        assert!(
            url.contains(".supabase.co/") || url.contains("emfluxo"),
            "domínio não autorizado: {url}"
        );
    }
}

#[test]
fn no_shell_or_fs_plugins_in_capabilities() {
    let text = fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("capabilities/default.json"),
    )
    .unwrap();
    for forbidden in ["shell:", "fs:", "http:", "process:"] {
        assert!(
            !text.contains(forbidden),
            "capacidade proibida: {forbidden}"
        );
    }
}
