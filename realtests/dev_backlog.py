"""Ambiente de DESENVOLVIMENTO isolado que executa o backlog do ROADMAP com o próprio motor (Claude Code como executor).
Nada aqui toca a versão operacional: clone próprio do repositório, remoto git LOCAL (nada vai ao GitHub daqui), banco,
heartbeat e estado próprios, motor rodando de uma CÓPIA CONGELADA do commit atual. Limites: tempo total, tentativas por tarefa,
timeout por execução. Auditoria independente continua obrigatória: sem ela as tarefas ficam em awaiting_audit.
Uso (bloqueia enquanto o motor roda): py realtests/dev_backlog.py [--home <pasta>]   Pausar: ctl 'paused'=1 no banco de dev."""
import argparse, io, json, os, shutil, subprocess, sys, time, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from motor.db import Db
from motor import planner

PY = sys.executable
EXISTS = lambda f: f'"{PY}" -c "import os,sys;sys.exit(0 if os.path.exists(\'{f}\') else 1)"'

TASKS = [
    {"key": "CRED", "title": "Credenciais fora do Windows falham fechadas",
     "prompt": ("Em motor/credentials.py, fora do Windows (IS_NT falso) a funcao put() hoje grava texto puro. Mude para falhar fechado: "
                "levantar OSError('sem criptografia nesta plataforma') a menos que a variavel de ambiente MOTOR_ALLOW_PLAINTEXT seja '1'; "
                "no Windows nada muda. Crie tests/test_dev_credentials_posix.py com testes unittest que simulam IS_NT=False via monkeypatch de "
                "motor.credentials.IS_NT e usam MOTOR_HOME temporario, cobrindo: falha por padrao, sucesso com MOTOR_ALLOW_PLAINTEXT=1, e que "
                "get() continua funcionando. Nao altere outros arquivos. Ao terminar responda apenas: FEITO"),
     "test_cmd": f'"{PY}" -m unittest tests.test_dev_credentials_posix', "allowed_paths": ["motor/credentials.py", "tests/test_dev_credentials_posix.py"],
     "prio": 1, "deps": [], "reqs": ["CRED"]},
    {"key": "PGPORT", "title": "Auditoria de portabilidade SQL para PostgreSQL",
     "prompt": ("Procure em motor/*.py construcoes SQL especificas de SQLite fora do ramo sqlite de motor/db.py (INSERT OR, REPLACE INTO, "
                "datetime('now'), strftime, GLOB, PRAGMA, AUTOINCREMENT fora do schema, LIMIT com ?). Corrija o que achar mantendo o comportamento "
                "no SQLite. Crie tests/test_dev_pg_portability.py com um teste que le motor/*.py e falha se encontrar essas construcoes. "
                "Nao altere testes existentes. Ao terminar responda apenas: FEITO"),
     "test_cmd": f'"{PY}" -m unittest tests.test_dev_pg_portability', "allowed_paths": ["motor/*.py", "tests/test_dev_pg_portability.py"],
     "prio": 2, "deps": [], "reqs": ["PGPORT"]},
    {"key": "CREDDOC", "title": "Documentar credenciais por plataforma",
     "prompt": ("Crie docs/CREDENTIALS.md (portugues) explicando: Windows usa DPAPI; fora do Windows put() falha fechado a menos que "
                "MOTOR_ALLOW_PLAINTEXT=1 (texto puro, so para desenvolvimento); variavel de ambiente tem precedencia; nunca no repositorio. "
                "Nao altere outros arquivos. Ao terminar responda apenas: FEITO"),
     "test_cmd": f'"{PY}" -c "import sys;t=open(\'docs/CREDENTIALS.md\',encoding=\'utf-8\').read();sys.exit(0 if \'MOTOR_ALLOW_PLAINTEXT\' in t and \'DPAPI\' in t else 1)"',
     "allowed_paths": ["docs/CREDENTIALS.md"], "prio": 3, "deps": ["CRED"], "reqs": ["CREDDOC"]},
]


def sh(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def setup(home):
    head = sh(["git", "-C", ROOT, "rev-parse", "--short=12", "HEAD"]).stdout.strip()
    work, remote, frozen = (os.path.join(home, n) for n in ("work", "remote.git", f"frozen-{head}"))   # uma copia por commit; nunca apaga
    os.makedirs(home, exist_ok=True)
    if not os.path.isdir(work):
        sh(["git", "init", "-q", "--bare", remote])
        sh(["git", "clone", "-q", ROOT, work])
        sh(["git", "-C", work, "remote", "set-url", "origin", remote])         # nada vai ao GitHub a partir do ambiente de dev
        sh(["git", "-C", work, "config", "user.email", "motor@localhost"]); sh(["git", "-C", work, "config", "user.name", "motor-dev"])
        sh(["git", "-C", work, "checkout", "-q", "-b", "motor/dev-backlog"])
    if not os.path.isdir(frozen):
        os.makedirs(frozen)
        zipfile.ZipFile(io.BytesIO(subprocess.run(["git", "-C", ROOT, "archive", "--format=zip", "HEAD"], capture_output=True).stdout)).extractall(frozen)
    loc = os.path.join(ROOT, "state", "adapters.local.json")          # caminhos locais dos executores (nao versionado)
    if os.path.exists(loc):
        os.makedirs(os.path.join(frozen, "state"), exist_ok=True)
        shutil.copy2(loc, os.path.join(frozen, "state", "adapters.local.json"))
    db = Db(os.path.join(home, "motor-dev.db"))
    if not db.one("SELECT id FROM missions"):
        planner.create_mission(db, json.dumps({"title": "Backlog do ROADMAP (desenvolvimento isolado)", "tasks": [
            {**t, "executor": "claude-code"} for t in TASKS]}))
    return work, frozen, db


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--home", default=os.path.join(os.path.expanduser("~"), "motor-dev"))
    a = ap.parse_args()
    work, frozen, db = setup(a.home)
    env = {**os.environ, "PYTHONPATH": frozen, "MOTOR_DB": os.path.join(a.home, "motor-dev.db"), "MOTOR_HEARTBEAT": os.path.join(a.home, "heartbeat"),
           "MOTOR_CFG": json.dumps({"branch": "motor/dev-backlog", "lease_ttl": 30, "check_interval": 5, "executor_timeout": 900,
                                    "quota_backoff": 900, "instructions": [],
                                    "limits": {"max_seconds": 3 * 3600, "max_attempts_per_task": 4, "max_cost": 20.0}})}
    print("ambiente de dev pronto; motor rodando da copia congelada; remoto local; limites: 3 h, 4 tentativas/tarefa", flush=True)
    sys.stdout.flush()
    sup = subprocess.Popen([PY, "-P", "-m", "motor.supervisor", "--", PY, "-P", "-m", "motor.cli", "daemon", "--workdir", work, "--poll", "2"],
                           cwd=frozen, env=env)
    sup.wait()


if __name__ == "__main__":
    main()
