//! Configuração das atualizações assinadas (F12-T05, INV-21).

use serde_json::Value;
use std::fs;
use std::path::PathBuf;

fn read(relative: &str) -> String {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(relative);
    fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn updater() -> Value {
    let config: Value = serde_json::from_str(&read("tauri.conf.json")).expect("JSON");
    config["plugins"]["updater"].clone()
}

#[test]
fn updater_pubkey_present_and_https_endpoint() {
    let updater = updater();
    let pubkey = updater["pubkey"].as_str().expect("pubkey");
    assert!(pubkey.len() > 40, "chave pública em falta ou truncada");
    assert!(
        !pubkey.to_lowercase().contains("placeholder") && !pubkey.contains("TODO"),
        "chave pública de preenchimento"
    );
    let endpoints = updater["endpoints"].as_array().expect("endpoints");
    assert!(!endpoints.is_empty());
    for endpoint in endpoints {
        let url = endpoint.as_str().expect("url");
        assert!(url.starts_with("https://"), "só HTTPS: {url}");
        assert!(
            url.ends_with("latest.json"),
            "tem de apontar para latest.json: {url}"
        );
    }
}

#[test]
fn updater_artifacts_are_generated_and_signed_on_release() {
    let config: Value = serde_json::from_str(&read("tauri.conf.json")).expect("JSON");
    assert_eq!(
        config["bundle"]["createUpdaterArtifacts"],
        Value::Bool(true)
    );
    let workflow = read("../../../.github/workflows/desktop-release.yml");
    assert!(
        workflow.contains("TAURI_SIGNING_PRIVATE_KEY"),
        "o release assina os artefactos"
    );
    assert!(
        workflow.contains("desktop-v*"),
        "o release corre por tags desktop-v*"
    );
    assert!(
        !workflow.contains("pull_request"),
        "o release nunca corre em PRs"
    );
}

#[test]
fn private_key_never_in_repository() {
    for file in [
        "tauri.conf.json",
        "../../../.github/workflows/desktop-release.yml",
    ] {
        let text = read(file);
        assert!(
            !text.contains("untrusted comment: minisign encrypted secret key"),
            "{file}"
        );
        assert!(
            !text.contains("RWRTY0Iy"),
            "{file}: parece uma chave secreta minisign"
        );
    }
}

#[test]
fn deny_toml_restricts_licenses_and_sources() {
    let deny = read("deny.toml");
    assert!(deny.contains("[licenses]") && deny.contains("allow"));
    for forbidden in ["GPL-3.0", "AGPL"] {
        let allow_section = deny.split("[bans]").next().unwrap_or(&deny);
        let allowed_line = allow_section
            .lines()
            .any(|l| l.contains(forbidden) && !l.trim_start().starts_with('#'));
        assert!(
            !allowed_line,
            "licença não permitida na lista de allow: {forbidden}"
        );
    }
    assert!(deny.contains("unknown-registry = \"deny\""));
    assert!(deny.contains("unknown-git = \"deny\""));
}
