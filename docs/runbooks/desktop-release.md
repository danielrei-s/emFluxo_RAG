# Runbook · Release da app desktop

Aplica-se à F12-T05. O workflow é `.github/workflows/desktop-release.yml` e corre por tag
`desktop-v*` (ou manualmente).

## Estado atual (MVP)

- O par de chaves das atualizações em uso é **de teste**: a chave pública está em
  `apps/desktop/src-tauri/tauri.conf.json` e a privada foi gerada fora do repositório
  (`~/.tauri/emfluxo-test.key`, sem palavra-passe). Serve para validar o pipeline; **não** deve
  assinar versões entregues a clientes.
- O endpoint de atualização aponta para `releases/latest/download/latest.json` do repositório.
  Num repositório privado o updater não consegue descarregar sem autenticação: é preciso um
  alojamento público (decisão da HR-14).
- Sem certificados de code signing (Windows e Apple): os instaladores geram-se mas o sistema
  mostra avisos de segurança (HR-14 e HR-15).

## 🧑 O que tens de fazer (HR-14)

1. Gerar a chave de produção, com palavra-passe:
   `pnpm --filter desktop tauri signer generate -w <ficheiro>`
2. Guardar a privada e a palavra-passe como segredos do GitHub `TAURI_SIGNING_PRIVATE_KEY` e
   `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` (e num cofre; perdê-la impede atualizar as apps já
   instaladas). Nunca a coloques no repositório nem no chat.
3. Substituir `plugins.updater.pubkey` em `tauri.conf.json` pela nova chave pública.
4. Escolher e configurar o alojamento público do `latest.json` e atualizar `endpoints`.
5. (HR-15) Certificados de code signing: Windows (Authenticode) e Apple Developer ID.
   Acrescentar os segredos correspondentes ao workflow quando existirem.

## Publicar uma versão

1. Atualizar a versão em `tauri.conf.json` e em `Cargo.toml`.
2. `git tag desktop-v0.1.0 && git push origin desktop-v0.1.0`.
3. O workflow corre `cargo deny check licenses sources` e constrói em Windows (NSIS/MSI), macOS
   (DMG universal) e Linux (AppImage), com os artefactos de atualização assinados.
4. Descarregar os artefactos do workflow, juntar o `latest.json` e publicá-lo no alojamento.

## Verificações

- `cargo test` (inclui `updater_config_tests.rs`), `cargo clippy -D warnings`,
  `cargo deny check licenses sources` e `actionlint` nos workflows.
