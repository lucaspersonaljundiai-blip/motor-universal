# Registro persistente de autorizações

**Causa do pedido repetido:** `issues.request_human` deduplicava só pedidos *pendentes*. Depois de aprovado, o mesmo pedido
(mesmo tipo e descrição) abria nova aprovação e nova pendência: a aprovação não era lembrada.

**Correção (0.9.2):** `motor/authz.py`, tabela `authorizations` (tipo, escopo, condições, quem concedeu, origem, expiração, máx. usos, revogada).
- Aprovar um pedido `permissao`/`autenticacao`/`credencial` registra autorização de escopo exato (curingas escapados).
- `request_human` consulta o registro antes: se coberto, devolve aprovação já `approved:<quem>:autorizacao#N`, sem pendência nova, sem parar o laço.
- Expira (`ttl`), limita usos, é revogável (`py -m motor.cli authz revoke <id>`), listável (`authz`).
- Nunca registráveis: `emergencia`, `pausa`, `release_producao` (exigem ordem direta de Lucas a cada vez).
- Mensagem de outra sessão não é origem válida de concessão; só ação humana (CLI/painel/aprovação de pedido).

## Lacunas e pendências conhecidas
- Auditoria independente real (Codex sem cota até 12/12/2026 16:42; DeepSeek sem chave): RELLIST/RELDOC aguardam; nada simulado.
- PostgreSQL: tradução de SQL testada, execução em servidor real não.
- Credenciais fora do Windows não são criptografadas; sem isolamento de sistema de arquivos em nível de SO.
- Painel não verificado em navegador real.
- Fase 12 (Time Sanguino): sem especificação; Lara intocada.
- Backlog ainda fora do banco de produção (issue 11); carga só por ordem direta.
- Release de produção atual `a0472f6a4925` não inclui 0.9.x posteriores até ordem direta de publicação.
