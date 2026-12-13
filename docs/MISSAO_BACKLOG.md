# Backlog do motor (rascunho de missão — NÃO carregado)

Situação em 13/12/2026. Carregar no motor de produção é decisão do Lucas (ocorrência 11): o daemon
passa a chamar Claude e Codex sozinho e consome a cota das duas assinaturas.

Antes de carregar:
1. Publicar a release do `motor/work` atual. A release `982478eeff00` não tem as correções do veredito de
   auditoria, da contagem de reprovações e do destravamento.
2. Escrever, em `tests/`, o teste de aceitação de cada item (o executor não cria nem altera testes).

A missão a carregar é `acceptance/missao_releases.json` (3 tarefas com teste de aceitação). Este arquivo é só a
lista de referência: não carregar como missão.

## Itens que o motor pode executar
- ~~Rodar a suíte completa em PostgreSQL~~ — FEITO (13/12, 223 testes OK em PostgreSQL 17, relato da sessão par).
- ~~Ler o custo real informado pelos provedores~~ — FEITO para o Claude Code (13/12). O Codex não informa valor em
  dinheiro. Passa a valer depois de `py -m motor.cli detect` e da release. Na assinatura o valor é a estimativa do
  CLI, não cobrança; uma chamada mínima marcou US$ 0,27, e o limite padrão é US$ 20 acumulados.
- Criptografar credenciais fora do Windows sem dependência nova, ou registrar por que não é possível.
- Isolamento de arquivos em nível de sistema operacional para o executor.
- Painel: autenticação além do token local.
- Auditoria integral (`py -m motor.cli audit`) com auditor independente real (fase 11).

## Itens que dependem do Lucas
- Proteção de branch e criação da `main` no GitHub.
- Chave DeepSeek (opcional).
- Especificação da integração com o Time Sanguino (fase 12).
- Pedido 1315 no painel do ambiente de treino (tarefa `RELLIST`).
