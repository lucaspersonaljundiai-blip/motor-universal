# Changelog
## 0.1.0-alpha — 2026-12-09
Adicionado: núcleo (db, planner, engine, watchdog, issues, security, vcs, adapters, credentials, resources, dashboard, supervisor, cli) e suíte de testes (unitários, integração, e2e, segurança, adversariais, concorrência, desempenho, recuperação, stall real, troca de executor, perda de contexto).
Pendências: ver ROADMAP.md (lacunas conhecidas).

## 0.1.1-alpha — 2026-12-09
Corrigido: adaptadores de linha de comando agora resolvem shims `.cmd` no Windows (instalações npm do claude/codex).
Adicionado: `motor doctor` (diagnóstico de executores/auditores e independência mínima); testes do shim e do doctor.
Pendência: CLIs reais e DeepSeek não estão instalados/autenticados na máquina de construção; adaptadores reais seguem não exercitados.
