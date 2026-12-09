# Evidências reais

`real-mission-*.json`: missão executada com o **Claude Code real** (login existente, nada baixado, nenhuma credencial lida), gerada por `py realtests/real_mission.py`.
Mostra, extraído do banco do motor: motor morto à força com executor vivo; recuperação sem comando humano; encerramento do executor órfão; 4 tentativas com mudança de estratégia e detecção de estagnação; testes finais aprovados; Codex marcado indisponível por limite de uso; tarefa em `awaiting_audit` por falta de auditor independente.

## O que NÃO está provado (e por quê)
- Auditoria independente real: o único outro agente (Codex) está sem cota até 12/12/2026 16:42; DeepSeek sem chave. Aprovação segue pendente, nunca simulada.
- Troca real Claude→Codex e Codex→Claude, e commit/push da tarefa do projeto de teste (só ocorrem após auditoria aprovada).
Quando a cota do Codex voltar, o daemon retoma sozinho (espera expira e o auditor é reutilizado).
