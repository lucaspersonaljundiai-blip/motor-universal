# Roadmap
| Fase | Estado |
|---|---|
| 1 Repo/docs/arquitetura | feito e publicado em github.com/lucaspersonaljundiai-blip/motor-universal (branch `motor/work`) |
| 2 Planejador/executor/persistência | feito, testado |
| 3 Watchdog/checkpoint/recuperação | feito, testado |
| 4 Erros/pendências/lacunas | feito, testado |
| 5 Segurança/permissões | feito (parcial: ver lacunas) |
| 6 Adaptadores | feito; **CLIs reais (claude/codex) e DeepSeek ainda não exercitados contra o serviço real** |
| 7 GitHub/versionamento | feito; push confirmado por hash no GitHub real (v0.1.0-alpha) |
| 8 Testes/auditorias independentes | suíte feita; auditoria por IA real pendente |
| 9 Painel | básico feito |
| 10 Supervisor externo/DR | supervisor feito e testado; serviço do SO (Agendador de Tarefas) pendente |
| 11 Auditoria integral | **não executada** — exige auditores reais |
| 12 Integração Time Sanguino | **não iniciada** (aguarda validação) |
## Lacunas conhecidas (obrigatórias)
1. Ativar proteção de branch no GitHub e criar a branch `main` estável (ação de Lucas nas configurações do repositório).
2. ~~Testar PostgreSQL real~~ — FEITO em 13/12: 223 testes OK em PostgreSQL 17 (`evidence/suite-pg17-20261213.txt`).
3. Reversão automática de arquivos protegidos adulterados (hoje: reprova a tentativa).
4. ~~Credenciais sem criptografia em repouso~~ — FEITO na v0.6 (DPAPI no Windows; fora do Windows ainda texto puro com permissão restrita).
5. Flags reais dos CLIs claude/codex e DeepSeek a validar; custo real não é lido dos provedores.
6. Execução paralela (hoje sequencial), sandbox de SO/contêiner para isolamento forte.
7. ~~Painel sem tela de aprovar/negar~~ — FEITO na v0.6 (aprovar/rejeitar por id e aprovação da política por hash). Resta: autenticação além do token local.
8. Auditoria final com IAs reais.

## Autonomia real (complemento) — estado
| Requisito | Estado |
|---|---|
| Checar atividade a cada 60 s / investigar após 5 min | feito, testado (stall real) |
| Ausência de progresso real | feito (hash do workspace; estagnação gera pendência) |
| Retomar interrompidas / último checkpoint | feito, testado, incl. morte brusca do motor |
| Mudar estratégia / trocar executor / continuar independentes | feito, testado |
| Recuperar falhas do próprio motor (supervisor externo) | feito e testado; **instalação como serviço do SO (Agendador de Tarefas) pendente** |
| Credenciais centralizadas, menos logins | parcial (arquivo local sem criptografia) |
| **Prova com executores REAIS** | **PENDENTE: nenhum agente real operacional (ver pendências de integração)** |
~~Encerramento de órfão por PID podia atingir PID reutilizado~~ — FEITO na v0.6 (identidade = pid + horário de criação; sem identidade ou divergente, não mata).

## Bloqueios humanos registrados (estado)
Pendentes: aprovar a política de permissões; baixar o binário nativo do Claude Code; login do Claude, instalação do Codex e chave DeepSeek. Executores/auditores reais seguem não operacionais ⇒ prova real (P3) bloqueada; tarefas independentes continuam.

## Estado das integrações reais (2026-12-09)
| Agente | Instalado | Autenticado | Operacional | Observação |
|---|---|---|---|---|
| Claude Code 2.1.337 | sim | sim (login existente) | **sim, provado** | executou missão real |
| Codex 0.174 | sim | sim | **não agora** | limite de uso até 12/12/2026 16:42 |
| DeepSeek | não | sem chave | não | opcional |
Prova real completa (auditoria independente + troca de executor + commit pós-auditoria) depende da cota do Codex ou de uma chave DeepSeek.

## Lacunas novas (v0.5)
- Isolamento de sistema de arquivos em nível de SO (AppContainer/contêiner) ainda não existe.
- Guarda no Agendador: definição pronta, **aguardando aprovação para instalar e provar com o app Claude fechado**.
- Provas reais pendentes: auditoria independente, troca Claude<->Codex (Codex sem cota até 12/12), commit pós-auditoria.
