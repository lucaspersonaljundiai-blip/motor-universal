# Requisito: diagnóstico e destravamento (pedido de Lucas, relatado em 13/12/2026)

| Causa | O que o motor faz sozinho | Precisa de Lucas |
|---|---|---|
| Auditor reprovou | devolve os achados ao executor, muda a estratégia; na 2ª reprovação prefere outro agente; testa e audita de novo | só quando o limite acaba |
| Cota | espera e volta | não |
| Testes falhando | novas tentativas até o limite | ao esgotar |
| Proteção acionada | para a tarefa | sim |
| Executor não encontrado | avisa (`py -m motor.cli detect` repara) | caminho de executor é configuração: não é alterado sozinho |

Esgotado o limite, há **uma** pendência em linguagem simples (tipo `bloqueio`); aprovar no painel libera **um** novo ciclo,
rejeitar mantém parada. Tarefas independentes seguem. O diagnóstico aparece no painel (`diagnostico`).

Nunca automático: aprovar o reprovado, pular ou enfraquecer testes/guarda, mudar permissões ou configuração de executor,
limpar emergência ou pausa, release de produção, gasto, download ou credencial nova.
