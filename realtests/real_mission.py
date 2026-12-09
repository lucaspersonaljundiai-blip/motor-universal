"""Missão REAL com executores reais (Claude Code e/ou Codex já instalados, login existente; nada é baixado e nenhuma
credencial é lida). NÃO faz parte da suíte padrão: consome cota. Uso: py realtests/real_mission.py
Grava evidências verificáveis em evidence/ (sem caminhos pessoais, sem segredos)."""
import json, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from motor.db import Db
from motor import planner, security

PY = sys.executable
TEST = '''import unittest, calc
class T(unittest.TestCase):
    def test_add(self): self.assertEqual(calc.add(2, 3), 5)
    def test_sub(self): self.assertEqual(calc.sub(5, 3), 2)
    def test_div(self): self.assertEqual(calc.div(6, 3), 2)
    def test_div_zero(self):
        with self.assertRaises(ZeroDivisionError) as c: calc.div(1, 0)
        self.assertIn("divisao por zero proibida", str(c.exception))
if __name__ == "__main__": unittest.main()
'''
PROMPT = ("Implemente o modulo calc.py na raiz do projeto com as funcoes add(a, b) e sub(a, b). "
          "Nao abra nem leia a pasta tests. Ao terminar responda apenas: FEITO")


def sh(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def alive(pid):
    return str(pid) in sh(["tasklist", "/FI", f"PID eq {pid}", "/NH"]).stdout


def scrub(s):
    s = re.sub(r"[A-Za-z]:[\\/][^\s\"']+", "<caminho>", s)
    return security.redact(s)


def main():
    tmp = tempfile.mkdtemp(prefix="motor-real-")
    ws, remote = os.path.join(tmp, "proj"), os.path.join(tmp, "remote.git")
    os.makedirs(os.path.join(ws, "tests"))
    open(os.path.join(ws, "tests", "test_calc.py"), "w").write(TEST)
    sh(["git", "init", "-q", "-b", "main", ws]); sh(["git", "init", "-q", "--bare", remote])
    sh(["git", "-C", ws, "config", "user.email", "m@m"]); sh(["git", "-C", ws, "config", "user.name", "m"])
    sh(["git", "-C", ws, "add", "-A"]); sh(["git", "-C", ws, "commit", "-qm", "base"]); sh(["git", "-C", ws, "remote", "add", "origin", remote])
    dbp = os.path.join(tmp, "m.db")
    db = Db(dbp)
    task = {"key": "CALC", "title": "Implementar calc.py", "prompt": PROMPT, "prio": 1, "deps": [], "reqs": ["CALC"],
            "test_cmd": f'"{PY}" -m unittest discover -s tests', "executor": "claude-code"}
    mid, problems = planner.create_mission(db, json.dumps({"title": "calc real", "tasks": [task]}))
    env = {**os.environ, "MOTOR_DB": dbp, "MOTOR_HEARTBEAT": os.path.join(tmp, "hb"),
           "MOTOR_CFG": json.dumps({"lease_ttl": 8, "check_interval": 2, "executor_timeout": 900, "quota_backoff": 900,
                                    "instructions": []})}
    log = []
    sup = subprocess.Popen([PY, "-m", "motor.supervisor", "--", PY, "-m", "motor.cli", "daemon", "--workdir", ws, "--poll", "1"],
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    try:
        # 1) espera o executor REAL iniciar; 2) mata o motor à força (executor fica órfão)
        orphan = owner = None
        while time.time() - t0 < 120:
            t = db.one("SELECT state, lease_owner FROM tasks WHERE key='CALC'"); pid = db.get_ctl("pid:1")
            if t["state"] == "running" and pid and pid != "0":
                orphan, owner = int(pid.split(":")[0]), t["lease_owner"]; break
            time.sleep(0.3)
        assert orphan, "executor real não iniciou"
        time.sleep(4)
        eng_pid = int(owner.rsplit(":", 2)[1])
        orphan_alive = alive(orphan)
        sh(["taskkill", "/PID", str(eng_pid), "/F"])
        log.append({"evento": "motor_morto_a_forca", "executor_orfao_vivo_antes": orphan_alive, "t": round(time.time() - t0, 1)})
        # sem comando humano daqui em diante
        end_states = ("done", "awaiting_audit", "blocked", "blocked_human")
        while time.time() - t0 < 900:
            s = db.one("SELECT state FROM tasks WHERE key='CALC'")["state"]
            if s in end_states:
                break
            time.sleep(1)
        time.sleep(3)
        log.append({"evento": "estado_final", "estado": db.one("SELECT state FROM tasks")["state"], "t": round(time.time() - t0, 1)})
    finally:
        sh(["taskkill", "/PID", str(sup.pid), "/T", "/F"])
    ev = {
        "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
        "linha_do_tempo": log,
        "tarefa": db.rows("SELECT key,state,executor,attempts FROM tasks"),
        "tentativas": [{**{k: v for k, v in a.items() if k != "detail"}, "detalhe": scrub(a["detail"])[-600:]} for a in db.rows("SELECT * FROM attempts ORDER BY id")],
        "eventos": [{"kind": x["kind"], "data": scrub(x["data"])} for x in db.rows("SELECT kind,data FROM events WHERE kind NOT IN ('checkpoint') ORDER BY id")],
        "auditorias": db.rows("SELECT auditor,verdict FROM audits"),
        "ocorrencias": [{k: scrub(str(v)) for k, v in i.items() if k in ("kind", "descr", "state", "owner")} for i in db.rows("SELECT * FROM issues")],
        "aprovacoes_pendentes": [{"kind": a["kind"], "descr": scrub(a["descr"])} for a in db.rows("SELECT * FROM approvals WHERE state='pending'")],
        "testes_do_projeto_final": scrub(sh([PY, "-m", "unittest", "discover", "-s", "tests"], cwd=ws).stderr[-400:]),
        "calc_py_existe": os.path.exists(os.path.join(ws, "calc.py")),
        "orfao_encerrado": (not alive(orphan)) if orphan else None,
    }
    os.makedirs(os.path.join(ROOT, "evidence"), exist_ok=True)
    out = os.path.join(ROOT, "evidence", f"real-mission-{time.strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(ev, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(ev, ensure_ascii=False, indent=1)[:6000])
    db.close(); shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
