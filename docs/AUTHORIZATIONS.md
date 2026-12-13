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
- Auditoria independente real: comprovada em 13/12/2026 (Codex reprovou RELLIST); nenhuma aprovação real ainda. RELLIST bloqueada por limite de tentativas; DeepSeek sem chave.
- PostgreSQL: tradução de SQL testada, execução em servidor real não.
- Credenciais fora do Windows não são criptografadas; sem isolamento de sistema de arquivos em nível de SO.
- Painel verificado em navegador em cópia isolada de 49967a4 (reteste relatado pela sessão de supervisão; `prompt()` substituído por stub no navegador de teste).
- Fase 12 (Time Sanguino): sem especificação; Lara intocada.
- Backlog ainda fora do banco de produção (issue 11); carga só por ordem direta.
- Release de produção `982478eeff00`; correções posteriores (pedidos repetidos, manifesto, painel, veredito) aguardam ordem de publicação.

## Mecanismo oficial de concessão (0.9.2)
1. O motor abre o pedido com `request_human(kind, descr, why)` (tipos de desenvolvimento: `dev_programacao`, `dev_testes`, `dev_commit`, `dev_push`, `publicacao_dev`).
2. Lucas aprova pelo painel (token de admin) ou pela CLI: a aprovação vira autorização de escopo exato, **validade de 7 dias**, origem `pedido#N`, registrada em `events` (`authorization_granted/used/revoked`).
3. Revogação: `py -m motor.cli authz revoke <id>`; listagem: `py -m motor.cli authz`.
4. **Produção separada:** `release_producao`, emergência e pausa nunca viram autorização permanente; cada release exige ordem direta e atual.
Gravar direto no banco de produção fora desse fluxo é bloqueado pelo sistema e não deve ser contornado.
