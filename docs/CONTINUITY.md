# Continuidade operacional: por que o desenvolvimento dependia de mensagens de retomada

## Causa raiz (verificada no estado real, não presumida)
1. **Backlog vazio no motor de produção.** O banco de produção não tem missão nem tarefa ativa; o daemon, por desenho, fica
   "ocioso/sem-missão". Todo o desenvolvimento real até aqui foi feito por **sessões interativas do Claude**, que só avançam
   por turnos (uma mensagem inicia cada turno). É isso que cria a dependência de "mensagens de retomada": o trabalho vivia na
   conversa, não no motor.
2. **A supervisão media sinais fracos** (sessão aberta, processo vivo, heartbeat) em vez de **progresso efetivo**. Resultado:
   `needs_input` com execução real e, no sentido inverso, "vivo" sem produzir nada.
3. **Gargalo de auditoria.** Sem auditor independente (Codex sem cota), a dependência ficava em `awaiting_audit` e travava
   as dependentes.

## O que já foi corrigido (0.5.1, 0.7, 0.9)
- `activity` + `effective_progress`: progresso = checkpoint, teste, sincronização, commit, tentativa concluída. Processo/heartbeat
  sem artefato = `processo_vivo_sem_progresso_efetivo`. Parado **com tarefa pronta** = `DEFEITO_parado_com_trabalho_disponivel`.
- Bloqueios conhecidos são listados com a forma de retomada automática; o motor **não repete tentativa** de recurso indisponível
  (`unavail:<nome>` até o prazo; teste prova que o auditor não é chamado enquanto bloqueado).
- Continuidade provisória: dependentes seguem em isolamento sem publicar nada não auditado; reprovação invalida e refaz.
- Atualização controlada (release selada + rollback) e guarda no Agendador: o motor reinicia sozinho.

## O que falta e exige decisão do Lucas
Para o motor **seguir sozinho de verdade** é preciso **carregar o backlog dentro dele**: criar no banco de produção uma missão
com as lacunas do `ROADMAP.md` (PostgreSQL real, criptografia de credenciais fora do Windows, isolamento de SO,
integração fase 12 etc.), para o daemon da guarda executá-las com o Claude Code em cópia isolada, com testes, retomada e
`awaiting_audit` até o Codex voltar. Isso **consome cota do Claude** e altera o projeto em segundo plano; por isso não é feito
sem ordem direta. Comando (não executado): `py -m motor.cli mission --file <plano.json>`.
