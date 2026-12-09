# Segurança
- Executores rodam com ambiente mínimo (`clean_env`), sem segredos herdados.
- Antes de cada commit: varredura de segredos nos arquivos em stage; achado aborta o commit (valores nunca são impressos).
- Testes/políticas protegidos por snapshot de hash; alteração = tentativa reprovada. Escopo por `allowed_paths`.
- Integridade do motor por manifesto de hashes; violação = emergência + autorização humana.
- Saídas/arquivos com padrões de injeção são registradas e tratadas como dado.
- Pausa/emergência humana prevalecem; só o painel/CLI humano grava `paused=0`.
- Credenciais fora do repositório (`~/.motor-universal`) ou variáveis de ambiente. Painel só em localhost com token.
- Branch principal protegida no motor (commit direto recusado); proteção no GitHub deve ser ativada por Lucas.
