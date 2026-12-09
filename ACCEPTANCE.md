# Critérios de aprovação
Tarefa concluída = requisitos + testes aprovados + auditoria independente aprovada + evidências + commit confirmado no remoto + estado persistido.
Missão concluída = `py -m motor.cli audit` retorna `complete: true` (cada requisito ↔ tarefa ↔ auditoria ↔ evidência) e nenhuma ocorrência obrigatória aberta.
Auditoria independente indisponível ⇒ aprovação permanece pendente (nunca simulada).
Suíte: `py -W ignore -m unittest discover -s tests -t .` deve passar integralmente.
