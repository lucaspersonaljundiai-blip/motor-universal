# Missão
Construir um motor universal de execução, supervisão, fiscalização, auditoria e recuperação de tarefas de IAs, independente de modelo.
Princípios: simplicidade, eficiência, rapidez, segurança, autonomia máxima, mínima intervenção humana, continuidade, reaproveitamento. Lucas é a autoridade máxima.
## Requisitos (resumo; texto integral do pedido de Lucas é a referência)
Loop universal de 18 passos em código; persistência (PostgreSQL por DSN, SQLite padrão); watchdog (60s/5min, checkpoints, leases, recuperação, supervisor externo); gerenciador de ERROS/PENDÊNCIAS/LACUNAS; fiscalização (escopo, testes manipulados, segredos, injeção, integridade do motor); adaptadores Claude/Codex/DeepSeek/futuros; git com branches, push confirmado, tags, recuperação; testes e auditoria independente; painel; intervenção humana mínima; auditoria final de cobertura.
Fases 1–12 conforme `ROADMAP.md`. A integração ao Time Sanguino (fase 12) só começa após validação; o motor é construído isolado.
