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

## Ambientes (v0.7)
- **Desenvolvimento:** árvore de trabalho / worktree; edição livre; o daemon NÃO a lê.
- **Testes:** suíte roda em cópias isoladas (tempdirs); a release candidata é validada (manifesto SHA-256 + selo fora da pasta) antes de ser promovida.
- **Produção:** somente a release congelada (`state/releases/<sha>`), com cwd = release; o manifesto de integridade do motor é o da release. Atualização = `py -m motor.cli release` (cria, valida, promove, guarda a anterior). A guarda revalida a release antes de cada início, faz **rollback** automático se ela estiver adulterada ou se o daemon morrer em até 120 s após atualizar, e marca a ruim (`BAD`). Comandos: `release`, `release verify`, `release rollback`.

## Continuidade provisória (v0.9)
Dependência em `awaiting_audit/awaiting_push` libera as dependentes para rodar isoladas (`prov:<id>` registra sobre quê). Garantias: (1) arquivos da dependência são imutáveis para a dependente; (2) dependente só é auditada/commitada depois que TODAS as dependências estão `done`; (3) commit por caminhos da própria tarefa (`files:<id>`), então código não auditado nunca é publicado junto; (4) reprovação invalida recursivamente as dependentes provisórias; (5) auditor independente continua obrigatório para `done`.
