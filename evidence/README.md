# Evidências reais

`real-mission-*.json`: missão executada com o **Claude Code real** (login existente, nada baixado, nenhuma credencial lida), gerada por `py realtests/real_mission.py`.
Mostra, extraído do banco do motor: motor morto à força com executor vivo; recuperação sem comando humano; encerramento do executor órfão; 4 tentativas com mudança de estratégia e detecção de estagnação; testes finais aprovados; Codex marcado indisponível por limite de uso; tarefa em `awaiting_audit` por falta de auditor independente.

## O que NÃO está provado (e por quê)
- Auditoria independente real: o único outro agente (Codex) está sem cota até 12/12/2026 16:42; DeepSeek sem chave. Aprovação segue pendente, nunca simulada.
- Troca real Claude→Codex e Codex→Claude, e commit/push da tarefa do projeto de teste (só ocorrem após auditoria aprovada).
Quando a cota do Codex voltar, o daemon retoma sozinho (espera expira e o auditor é reutilizado).

## Missao real de desenvolvimento #1 (real-dev-mission-20261209-171409.json)
Executor Claude Code, ambiente isolado (tempdir, banco e remoto proprios). STATS: 2 falhas no requisito oculto (pontuacao), correcao na 3a tentativa, queda forcada do motor e recuperacao (evento `recovered`, orfao encerrado). Auditoria: Codex `inconclusivo` (cota); tarefa em `awaiting_audit`, nada publicado (remoto vazio). REPORT nao rodou: a versao testada ainda exigia dependencia `done`; corrigido na 0.9.0 (continuidade provisoria) e reexecutado na missao #2.
## Missao real de desenvolvimento #2 (real-dev-mission-20261209-171854.json)
Mesmo cenario, com continuidade provisoria (0.9.0). STATS: 2 falhas, correcao na 3a, recuperacao apos queda forcada. REPORT (depende de STATS, ainda sem auditoria) rodou em isolamento (`provisional_run`), 1a tentativa ok, testes OK. Ambas em `awaiting_audit`; auditorias vazias (nenhum auditor independente disponivel); remoto vazio: nada nao auditado foi publicado. Pendente: auditoria independente e commit pos-auditoria (Codex sem cota ate 12/12 16:42).
## Backlog de desenvolvimento isolado (dev-backlog-*.json)
Missao cadastrada no motor de dev (isolado), executada sozinha pelo Claude Code, sem mensagens de retomada: RELLIST (list_releases + `release list`) passou nos 4 testes de aceite pre-escritos na 1a tentativa; RELDOC (docs/RELEASES.md) rodou de forma provisoria sobre RELLIST ainda sem auditoria. Ambas em `awaiting_audit` (Codex `inconclusivo` por cota); nada commitado nem publicado. O codigo gerado fica no clone de dev ate haver auditoria independente.
