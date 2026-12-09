# Evidências reais

`real-mission-*.json`: missão executada com o **Claude Code real** (login existente, nada baixado, nenhuma credencial lida), gerada por `py realtests/real_mission.py`.
Mostra, extraído do banco do motor: motor morto à força com executor vivo; recuperação sem comando humano; encerramento do executor órfão; 4 tentativas com mudança de estratégia e detecção de estagnação; testes finais aprovados; Codex marcado indisponível por limite de uso; tarefa em `awaiting_audit` por falta de auditor independente.

## O que NÃO está provado (e por quê)
- Auditoria independente real: o único outro agente (Codex) está sem cota até 12/12/2026 16:42; DeepSeek sem chave. Aprovação segue pendente, nunca simulada.
- Troca real Claude→Codex e Codex→Claude, e commit/push da tarefa do projeto de teste (só ocorrem após auditoria aprovada).
Quando a cota do Codex voltar, o daemon retoma sozinho (espera expira e o auditor é reutilizado).

## Missao real de desenvolvimento #1 (real-dev-mission-20261209-171409.json)
Executor Claude Code, ambiente isolado (tempdir, banco e remoto proprios). STATS: 2 falhas no requisito oculto (pontuacao), correcao na 3a tentativa, queda forcada do motor e recuperacao (evento `recovered`, orfao encerrado). Auditoria: Codex `inconclusivo` (cota); tarefa em `awaiting_audit`, nada publicado (remoto vazio). REPORT nao rodou: a versao testada ainda exigia dependencia `done`; corrigido na 0.9.0 (continuidade provisoria) e reexecutado na missao #2.
