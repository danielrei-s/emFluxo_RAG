# ADR-0011 · Distribuição da app desktop

- **Estado:** aceite
- **Data:** 2026-12-02 · **Tarefa:** F12-T01

## Contexto

A app desktop (Tauri v2) é o único sítio onde correm em conjunto uma webview e o motor local,
que lê ficheiros do utilizador. A menor superfície de ataque possível é um requisito (INV-08,
INV-11): a webview não deve poder executar comandos, ler o disco nem falar com a Internet.

## Decisão

1. **CSP fechada** em `tauri.conf.json`: `default-src 'self'`; `connect-src` só `'self'` e o
   loopback do motor (`http://127.0.0.1:*`); sem `unsafe-eval`, `unsafe-inline`, `ws:` nem
   origens remotas. `withGlobalTauri` desligado e nenhuma janela carrega URLs remotos.
2. **Capacidades mínimas** (`capabilities/default.json`), só estas: `core:default`, diálogo de
   abrir pasta (`dialog:allow-open`) e `opener:allow-open-url` limitado a `https://*.supabase.co/*`
   (login). Sem plugins de shell, ficheiros, HTTP ou processos. O motor é lançado pelo Rust
   (F12-T02) e os ficheiros abrem-se por um comando Rust próprio (F12-T04). Os testes
   `config_tests.rs` falham se alguma destas regras for afrouxada.
3. **Distribuição fora das lojas.** macOS sem App Sandbox (o motor precisa de ler pastas
   escolhidas pelo utilizador e de lançar o sidecar), com assinatura e notarização (HR-14).
   Windows com instalador assinado. Canais **estável** e **beta**, com atualizações assinadas
   (F12-T08).
4. **Versões Tauri.** O crate `tauri` fica em `~2.12` para coincidir com `@tauri-apps/api`
   (a CLI recusa versões menor diferentes). A quarentena de 7 dias do pnpm atrasa o pacote npm
   em relação ao crate; subir os dois em conjunto.

## Consequências

- O domínio do portal (além do Supabase) terá de ser acrescentado à lista de `opener` quando
  existir (HR-09), com o teste `open_url_only_for_login_domains` atualizado.
- Sem App Store: a distribuição e as atualizações são responsabilidade nossa.
