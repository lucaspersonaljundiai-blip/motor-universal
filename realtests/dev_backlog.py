"""Ambiente de DESENVOLVIMENTO isolado que executa itens do backlog com o próprio motor (Claude Code como executor).
Nada aqui toca a versão operacional: clone próprio do repositório, remoto git LOCAL (nada vai ao GitHub daqui), banco,
heartbeat e estado próprios, motor rodando de uma CÓPIA CONGELADA do commit atual. Limites: tempo total, tentativas por tarefa,
timeout por execução. Auditoria independente continua obrigatória: sem ela as tarefas ficam em awaiting_audit.
Os TESTES são escritos por humanos/planejamento e entram na base do clone (tests/ é protegido: o executor não os cria nem altera);
o executor só implementa o código que faz os testes passarem.
Uso (bloqueia enquanto o motor roda): py realtests/dev_backlog.py [--home <pasta>]   Pausar: ctl 'paused'=1 no banco de dev."""
import argparse, io, json, os, shutil, subprocess, sys, time, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from motor.db import Db
from motor import planner

PY = sys.executable

TEST_RELEASE_LIST = '''import os, subprocess, tempfile, unittest
from motor import release


class ReleaseListTests(unittest.TestCase):
    def setUp(self):
        self.repo, self.st = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.g = lambda *a: subprocess.run(["git", "-C", self.repo, *a], capture_output=True, check=True)
        self.g("init", "-q"); self.g("config", "user.email", "t@t"); self.g("config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "motor")); self.f = os.path.join(self.repo, "motor", "a.py")
        open(self.f, "w").write("V=1\\n"); self.g("add", "-A"); self.g("commit", "-qm", "c1")

    def second(self):
        open(self.f, "w").write("V=2\\n"); self.g("commit", "-qam", "c2")
        return release.create(self.repo, self.st)

    def index(self):
        return {r["sha"]: r for r in release.list_releases(self.st)}

    def test_empty_state_lists_nothing(self):
        self.assertEqual(release.list_releases(self.st), [])

    def test_current_previous_and_ok_flags(self):
        s1, _ = release.create(self.repo, self.st); s2, _ = self.second()
        L = self.index()
        self.assertEqual(set(L), {s1, s2})
        self.assertTrue(L[s2]["current"]); self.assertFalse(L[s1]["current"])
        self.assertTrue(L[s1]["previous"]); self.assertFalse(L[s2]["previous"])
        self.assertTrue(L[s1]["ok"] and L[s2]["ok"]); self.assertFalse(L[s1]["bad"] or L[s2]["bad"])

    def test_tampered_release_is_not_ok_and_rollback_marks_it_bad(self):
        s1, _ = release.create(self.repo, self.st); s2, p2 = self.second()
        open(os.path.join(p2, "motor", "a.py"), "w").write("evil")
        self.assertFalse(self.index()[s2]["ok"])
        release.rollback(self.st)
        L = self.index()
        self.assertTrue(L[s2]["bad"]); self.assertTrue(L[s1]["current"])

    def test_only_real_releases_are_listed(self):
        release.create(self.repo, self.st)
        for r in release.list_releases(self.st):
            self.assertEqual(len(r["sha"]), 12)
            self.assertEqual(sorted(r), ["bad", "current", "ok", "previous", "sha"])


if __name__ == "__main__":
    unittest.main()
'''

CHECK_DOC = ("import sys;t=open('docs/RELEASES.md',encoding='utf-8').read();"
             "sys.exit(0 if all(w in t for w in ('release list','release verify','release rollback','PREVIOUS')) else 1)")

TASKS = [
    {"key": "RELLIST", "title": "release.list_releases e comando 'release list'",
     "prompt": ("Em motor/release.py acrescente list_releases(state_dir): devolve a lista (ordenada por sha) de releases existentes em "
                "<state_dir>/releases (somente PASTAS), cada uma como dict com exatamente as chaves sha (str de 12 caracteres), current (bool), "
                "previous (bool, igual ao arquivo PREVIOUS), bad (bool, presente no arquivo BAD) e ok (bool, verify(state_dir, sha) vazio). "
                "Sem releases devolve []. Em motor/cli.py faca 'release list' imprimir essa lista em JSON (como o 'release verify' ja faz). "
                "Use as funcoes existentes de motor/release.py (current, verify, is_bad, _read). Nao altere nenhum outro arquivo. "
                "O teste tests/test_dev_release_list.py ja existe e NAO pode ser alterado. Ao terminar responda apenas: FEITO"),
     "test_cmd": f'"{PY}" -m unittest tests.test_dev_release_list', "allowed_paths": ["motor/release.py", "motor/cli.py"],
     "prio": 1, "deps": [], "reqs": ["RELLIST"]},
    {"key": "RELDOC", "title": "Documentar o ciclo de releases",
     "prompt": ("Crie docs/RELEASES.md (portugues) explicando o ciclo de release do motor: 'py -m motor.cli release' cria e promove (guarda a anterior "
                "como PREVIOUS), 'release list' lista, 'release verify' valida o manifesto selado, 'release rollback' volta para a anterior "
                "marcando a atual como ruim. Mencione que a guarda faz rollback automatico se a release estiver adulterada ou o daemon morrer "
                "logo apos atualizar. Nao altere outros arquivos. Ao terminar responda apenas: FEITO"),
     "test_cmd": f'"{PY}" -c "{CHECK_DOC}"', "allowed_paths": ["docs/RELEASES.md"],
     "prio": 2, "deps": ["RELLIST"], "reqs": ["RELDOC"]},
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
        with open(os.path.join(work, "tests", "test_dev_release_list.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(TEST_RELEASE_LIST)                                         # teste protegido, escrito ANTES e fora do executor
        sh(["git", "-C", work, "add", "tests/test_dev_release_list.py"])
        sh(["git", "-C", work, "commit", "-qm", "base: teste de aceite escrito pelo planejamento (protegido)"])
    if not os.path.isdir(frozen):
        os.makedirs(frozen)
        z = subprocess.run(["git", "-C", ROOT, "archive", "--format=zip", "HEAD"], capture_output=True).stdout
        zipfile.ZipFile(io.BytesIO(z)).extractall(frozen)
    loc = os.path.join(ROOT, "state", "adapters.local.json")          # caminhos locais dos executores (nao versionado)
    if os.path.exists(loc):
        os.makedirs(os.path.join(frozen, "state"), exist_ok=True)
        shutil.copy2(loc, os.path.join(frozen, "state", "adapters.local.json"))
    db = Db(os.path.join(home, "motor-dev.db"))
    if not db.one("SELECT id FROM missions"):
        planner.create_mission(db, json.dumps({"title": "Backlog (desenvolvimento isolado)", "tasks": [
            {**t, "executor": "claude-code"} for t in TASKS]}))
    return work, frozen, db


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--home", default=os.path.join(os.path.expanduser("~"), "motor-dev-3"))
    a = ap.parse_args()
    work, frozen, db = setup(a.home)
    env = {**os.environ, "PYTHONPATH": frozen, "MOTOR_DB": os.path.join(a.home, "motor-dev.db"), "MOTOR_HEARTBEAT": os.path.join(a.home, "heartbeat"),
           "MOTOR_CFG": json.dumps({"branch": "motor/dev-backlog", "lease_ttl": 30, "check_interval": 5, "executor_timeout": 900,
                                    "quota_backoff": 900, "instructions": [],
                                    "limits": {"max_seconds": 3 * 3600, "max_attempts_per_task": 4, "max_cost": 20.0}})}
    print("ambiente de dev pronto; motor rodando da copia congelada; remoto local; limites: 3 h, 4 tentativas/tarefa", flush=True)
    sup = subprocess.Popen([PY, "-P", "-m", "motor.supervisor", "--", PY, "-P", "-m", "motor.cli", "daemon", "--workdir", work, "--poll", "2"],
                           cwd=frozen, env=env)
    sup.wait()


if __name__ == "__main__":
    main()
