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

## 0.4.0-alpha — 2026-12-09
- Executores reais: detecção automática de Claude Code e Codex já instalados (`motor detect`, grava `state/adapters.local.json`, ignorado pelo git; nenhum caminho pessoal no repositório). Modo de auditoria somente leitura por CLI (`audit_argv`).
- Cota/limite de uso é condição própria: agente fica indisponível por um período, sem gastar tentativa e sem pedido humano; volta sozinho.
- Corrigido bug: tarefa em `awaiting_audit/awaiting_push` bloqueava as independentes (starvation). Agora segue as demais e sinaliza `pendente-externo`.
- Missão REAL com Claude Code (`realtests/real_mission.py`, evidência em `evidence/`): morte brusca do motor, recuperação autônoma, correção automática em 4 tentativas.
- 79 testes (4 novos). **Auditoria independente real e troca Claude<->Codex reais seguem pendentes** (Codex sem cota até 12/12; DeepSeek sem chave).

## 0.5.0-alpha — 2026-12-09
- 5 garantias: Job Object, execução em cópia + sync_back controlado, segredos em commit/push (falha fechada) + hooks, validação de dependências (`motor deps`), permissões imutáveis + conferência de configs dos executores.
- Corrigido: a varredura pré-push falhava aberta (erro do git virava "limpo"); agora falha fechada.
- Guarda externa (`motor/guard.py`) e definição do Agendador (`motor guard-xml`): **gerada, não instalada**; ver `docs/WINDOWS_SCHEDULER.md`.
- Política revisada (hash do arquivo, bytes LF fixados por `.gitattributes`): sem pip direto, sem editar `config/`/instruções, `--no-verify` negado.
- 119 testes.

## 0.5.1-alpha — 2026-12-09
- `motor/activity.py` + `py -m motor.cli activity`: distingue trabalho_em_andamento / trabalho_em_andamento_silencioso / aguardando_humano / sessao_aberta_ociosa por processos de agentes, escritas recentes e commits (somente leitura; nomes de processo apenas). Escrita ou commit recente prevalece sobre pedido humano pendente. 6 testes (125 no total).
- Pendência registrada: supervisores externos devem consumir esse comando em vez do estado da sessão.

## 0.6.0-alpha — 2026-12-09
- Encerramento de órfãos por identidade (pid + horário de criação): nunca mata processo alheio de PID reutilizado; registro sem identidade não é morto.
- Credenciais criptografadas em repouso com DPAPI (Windows); adulteração retorna None; legado em texto puro ainda legível; ambiente tem precedência.
- Painel: aprovar/rejeitar autorizações por id, aprovação da política somente digitando o SHA-256 do arquivo; rejeição bloqueia a tarefa de forma visível; interface sem innerHTML.
- 138 testes (13 novos).

## 0.6.1-alpha — 2026-12-09
- Release congelada (`py -m motor.cli release`): o daemon em producao roda de uma copia do commit (`state/releases/<sha>`), nao da arvore de trabalho. Edicoes de desenvolvimento deixam de disparar a guarda de integridade (falso positivo achado ao vivo: edicao de tests/ colocou o motor em emergencia). A guarda troca o daemon quando surge nova release (log `nova_versao`).
- Teste do XML agora hermetico (nao assume que a tarefa nao esta instalada). 144 testes.

## 0.6.2-alpha — 2026-12-09
- PostgreSQL: traducao de SQL corrigida (`%` literal -> `%%`, `?` -> `%s` so fora de literais); 3 testes de dialeto. Execucao real em servidor PostgreSQL continua NAO testada (sem servidor/psycopg; nada instalado).

## 0.6.3-alpha — 2026-12-09
- Corrigida a causa real do falso positivo de integridade: `python -m` poe o cwd antes do PYTHONPATH, entao o daemon (cwd na arvore de trabalho) importava codigo NAO congelado. Agora o daemon roda com cwd = release e o comando padrao usa `-P`. Testes cobrem cwd=release. Requer reiniciar a guarda e criar nova release (decisao do Lucas).

## 0.7.0-alpha — 2026-12-09
- Ambientes separados (dev / testes / producao) e atualizacao controlada: manifesto SHA-256 da release + selo fora da pasta, validacao antes de promover e antes de cada inicio, rollback automatico (release adulterada ou daemon morre em 120 s apos atualizar), release ruim marcada. 7 testes novos.

## 0.8.0-alpha — 2026-12-09
- Painel com autenticacao em camadas: token de leitura (header; na URL so abre a pagina e e removido do endereco) + token de ADMIN distinto, so por header, para toda acao que muda estado; checagem de Host (anti DNS-rebinding) e Origin (anti CSRF); bloqueio temporario apos falhas (429); expiracao da sessao (8 h); falhas auditadas sem gravar o valor; CSP com nonce (sem handlers inline), Cache-Control no-store. 7 testes novos. NAO verificado em navegador real (sem permissao para subir servidor de teste).

## 0.9.0-alpha — 2026-12-09
- Continuidade provisoria: dependentes de uma tarefa em `awaiting_audit`/`awaiting_push` continuam rodando (em copia isolada), mas NAO podem alterar os arquivos da dependencia nao aprovada, NAO sao auditadas/commitadas/publicadas antes dela, e cada commit contem apenas os arquivos da propria tarefa. Auditoria reprovada invalida (recursivamente) o que rodou sobre ela: volta a `ready` para refazer e retestar, com evidencia `invalidado`. Evidencia `provisorio` e evento `provisional_run` a cada execucao provisoria. A fila de auditoria retoma sozinha quando um auditor independente volta. Desligavel com `provisional: false`. Nenhuma aprovacao simulada; nenhuma API nova. 7 testes.

## 0.9.1-alpha — 2026-12-09
- `activity.effective_progress`: continuidade medida por artefatos (checkpoint, teste, sincronizacao, commit, tentativa) e nao por processo/heartbeat; detecta `DEFEITO_parado_com_trabalho_disponivel`, lista bloqueios conhecidos com a retomada automatica e prova que recurso indisponivel nao e re-tentado. `docs/CONTINUITY.md` registra a causa raiz (backlog fora do motor). 6 testes.
