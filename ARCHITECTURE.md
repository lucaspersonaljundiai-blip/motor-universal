# Arquitetura (monólito modular, Python stdlib)
| Componente | Módulo |
|---|---|
| Persistência | `db.py` (SQLite padrão, PostgreSQL via `MOTOR_DSN`) |
| Planejador | `planner.py` (JSON/Markdown → requisitos, tarefas, deps; detecta ciclo e lacuna) |
| Executor/Loop/Auditoria/Cobertura | `engine.py` |
| Supervisor de continuidade | `watchdog.py` (leases CAS, checkpoints, monitor de stall, recuperação) |
| Ocorrências | `issues.py` (sem API de exclusão; resolução exige evidência) |
| Fiscal | `security.py` |
| Adaptadores | `adapters.py` + `config/adapters.json` |
| Versões | `vcs.py` |
| Credenciais / Recursos | `credentials.py` / `resources.py` |
| Painel | `dashboard.py` (127.0.0.1 + token) |
| Supervisor externo | `supervisor.py` |
Estados de tarefa: ready → running → ready | blocked | awaiting_audit | awaiting_push | done.
`done` exige: testes ok + auditor distinto do executor aprovando + evidência + HEAD local == hash remoto.
Sinais de **atividade** (saída, mudança no workspace) provam vida; **progresso** é mudança real do hash do workspace entre tentativas. Mensagens não são progresso.
