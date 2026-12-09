# Motor Universal de Execução Autônoma

Motor que executa, supervisiona, fiscaliza, audita e recupera tarefas realizadas por IAs (Claude Code, Codex, DeepSeek e futuras), independente do modelo. Autoridade máxima: **Lucas**.

**Status:** v0.1.0-alpha — núcleo funcional e testado (ver `ACCEPTANCE.md` e `ROADMAP.md` para o que ainda falta).

## Instalação
Requer Python 3.11+ e git. Sem dependências externas (PostgreSQL opcional: `pip install psycopg` + `MOTOR_DSN`).
```
py -m unittest discover -s tests -t .      # roda toda a suíte
py -m motor.cli mission missao.json         # cria missão (JSON com tasks ou Markdown com "FASE n — ...")
py -m motor.cli run --workdir <projeto>     # executa o loop
py -m motor.cli status | audit | pause | resume | adapters | serve
```
Missão em JSON: `{"title":..., "tasks":[{"key":"A","title":..,"prompt":..,"test_cmd":"...","deps":[],"allowed_paths":[]}]}`.
Supervisor externo: `py -m motor.supervisor -- py -m motor.cli run --workdir <projeto>`.
Leia `AGENTS.md`, `MISSION.md`, `ARCHITECTURE.md`, `SECURITY.md`.
