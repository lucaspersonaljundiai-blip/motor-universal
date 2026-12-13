# Backlog do motor (rascunho de missão — NÃO carregado)

Situação em 13/12/2026. Carregar no motor de produção é decisão do Lucas (ocorrência 11): o daemon
passa a chamar Claude e Codex sozinho e consome a cota das duas assinaturas.

Antes de carregar:
1. Publicar a release do `motor/work` atual. A release `982478eeff00` não tem as correções do veredito de
   auditoria, da contagem de reprovações e do destravamento.
2. Escrever, em `tests/`, o teste de aceitação de cada item (o executor não cria nem altera testes).

## Itens que o motor pode executar
- Rodar a suíte completa em PostgreSQL e corrigir o que falhar (ocorrência 14). Exige um servidor de teste
  que não seja do NEXUS.
- Ler o custo real informado pelos provedores, para o limite de gasto valer de verdade.
- Criptografar credenciais fora do Windows sem dependência nova, ou registrar por que não é possível.
- Isolamento de arquivos em nível de sistema operacional para o executor.
- Painel: autenticação além do token local.
- Auditoria integral (`py -m motor.cli audit`) com auditor independente real (fase 11).

## Itens que dependem do Lucas
- Proteção de branch e criação da `main` no GitHub.
- Chave DeepSeek (opcional).
- Especificação da integração com o Time Sanguino (fase 12).
- Pedido 1315 no painel do ambiente de treino (tarefa `RELLIST`).
