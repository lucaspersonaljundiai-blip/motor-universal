# Changelog
## 0.1.0-alpha — 2026-12-09
Adicionado: núcleo (db, planner, engine, watchdog, issues, security, vcs, adapters, credentials, resources, dashboard, supervisor, cli) e suíte de testes (unitários, integração, e2e, segurança, adversariais, concorrência, desempenho, recuperação, stall real, troca de executor, perda de contexto).
Pendências: ver ROADMAP.md (lacunas conhecidas).

## 0.1.1-alpha — 2026-12-09
Corrigido: adaptadores de linha de comando agora resolvem shims `.cmd` no Windows (instalações npm do claude/codex).
Adicionado: `motor doctor` (diagnóstico de executores/auditores e independência mínima); testes do shim e do doctor.
Pendência: CLIs reais e DeepSeek não estão instalados/autenticados na máquina de construção; adaptadores reais seguem não exercitados.

## 0.2.0-alpha — 2026-12-09
Autonomia sem comando de retomada (complemento da missão):
- `motor daemon`: laço contínuo que retoma sozinho; pausa/emergência humanas seguem prevalecendo.
- Heartbeat tocado pelo monitor durante a execução (antes só entre passos: um executor longo faria o supervisor matar o motor).
- Lease com TTL configurável; PID do executor registrado; na recuperação, executor órfão de motor morto é encerrado antes de re-executar (evita execução duplicada).
- Configuração por ambiente (`MOTOR_DB`, `MOTOR_ADAPTERS`, `MOTOR_HEARTBEAT`, `MOTOR_CFG`).
- Teste e2e `tests/test_autonomy.py`: supervisor -> daemon -> executor; motor morto à força no meio da tarefa; missão conclui sozinha. Verificado que o teste falha se a morte do órfão for removida.
**Limite da evidência:** executores desse teste são scripts (dublês). Não conta como prova com Claude/Codex/DeepSeek reais, que segue pendente.

## 0.3.0-alpha — 2026-12-09
- 5 estados de operação (em_andamento, paralisacao, permissao, autenticacao, sem_progresso) com padrões configuráveis por projeto.
- Watchdog só confirma pedido de permissão/login sem progresso real; sinais de progresso: arquivos e commits. Operação que avança nunca é reiniciada.
- Pedido de permissão/login bloqueia só a tarefa (`blocked_human`, sem gastar tentativa); independentes continuam; retoma após aprovação humana.
- `request_human` (aprovações com justificativa, deduplicadas, pendência dona `lucas`); o motor nunca se autoaprova.
- `motor/policy.py` + `docs/permissions.proposed.json`: política consolidada **proposta**, validador (sem bypass/irrestrito/fora do repo/push em main), aprovação única válida enquanto o hash não mudar. Não instalada.
- Corrigido bug de design: sinal "aguardando-humano" encerrava o laço antes das tarefas independentes.
- 75 testes (19 novos).
