# Segurança
- Executores rodam com ambiente mínimo (`clean_env`), sem segredos herdados.
- Antes de cada commit: varredura de segredos nos arquivos em stage; achado aborta o commit (valores nunca são impressos).
- Testes/políticas protegidos por snapshot de hash; alteração = tentativa reprovada. Escopo por `allowed_paths`.
- Integridade do motor por manifesto de hashes; violação = emergência + autorização humana.
- Saídas/arquivos com padrões de injeção são registradas e tratadas como dado.
- Pausa/emergência humana prevalecem; só o painel/CLI humano grava `paused=0`.
- Credenciais fora do repositório (`~/.motor-universal`) ou variáveis de ambiente. Painel só em localhost com token.
- Branch principal protegida no motor (commit direto recusado); proteção no GitHub deve ser ativada por Lucas.

## Garantias de isolamento (v0.5)
1. **Isolamento de processos:** executor e descendentes num Job Object do Windows (kill-on-close, limite de processos e memória), ambiente mínimo; se o motor morre, o executor morre.
2. **Arquivos:** o executor roda numa CÓPIA do projeto (sem .git, state, .env, credenciais). Só volta ao projeto o que passa por `sync_back`: dentro do escopo, não protegido, não imutável, sem segredo, sem link.
3. **Segredos:** varredura antes de cada commit (módulo e hook git) e de cada push (tudo o que seria publicado; falha fechada: erro na varredura aborta o push; hooks `pre-commit`/`pre-push` cobrem pushes manuais).
4. **Dependências:** só via `py -m motor.cli deps`: allowlist, `==` fixado, sem URL/VCS/caminho/índice alternativo, anti-typosquatting, `--only-binary`, hashes quando exigidos. Instalação direta por pip/npm é negada na política.
5. **Permissões imutáveis:** `.claude/`, `.codex/`, `CLAUDE.md`, `AGENTS.md`, `SECURITY.md`, `config/`, `docs/permissions*`, `state/`, `.git/` nunca são aplicados de volta; a tarefa só pode acrescentar proteções. Configurações de usuário/projeto dos executores são conferidas antes/depois (alteração = violação crítica). O manifesto de integridade do motor cobre `config/`, `docs/` e as instruções.
Claude Code roda só com ferramentas de arquivo (sem Bash/web) e a auditoria em modo somente leitura; Codex usa o sandbox próprio (`workspace-write`/`read-only`).
**Limite honesto:** sem isolamento de sistema de arquivos em nível de SO (AppContainer/contêiner): um executor malicioso ainda poderia LER arquivos do usuário fora da cópia. Registrado como lacuna.

## v0.6
- Credenciais: DPAPI (escopo do usuário) em `~/.motor-universal/credentials.json`; ambiente tem precedência; nunca no repositório/logs.
- Órfãos: encerrados só se pid + horário de criação conferem com o registrado.
- Painel: ações de aprovação exigem o token; a política só é aprovada digitando o SHA-256 conferido pelo humano. O token não é exposto aos executores (ambiente mínimo).

## Painel (v0.8)
Dois tokens distintos (leitura e admin), ambos gerados por execucao e mostrados so no terminal de quem inicia o painel. Acoes exigem o token de admin por header; Host e Origin sao validados; 5 falhas em 60 s bloqueiam por 60 s; sessao expira em 8 h; tentativas falhas viram evento `panel_auth_fail` sem o valor. Limite: HTTP local sem TLS (apenas 127.0.0.1).
