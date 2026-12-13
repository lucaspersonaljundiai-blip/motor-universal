"""Autonomia de ponta a ponta com processos reais: supervisor -> daemon -> executor.
ATENÇÃO: os 'agentes' aqui são scripts (dublês). Provam o mecanismo do motor (matar motor, órfão, retomada),
NÃO substituem a prova com Claude/Codex/DeepSeek reais, que segue pendente (ver ROADMAP)."""
import json, os, subprocess, sys, time, unittest

from motor import sandbox
from motor.db import Db
from tests.helpers import Env, PY

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOW = ("import sys,os,time\nm=sys.argv[1]\n"
        "if not os.path.exists(m):\n open(m,'w').write(str(os.getpid())); print('iniciando',flush=True); time.sleep(40)\n"
        "open('out.txt','w').write('ok'); print('feito',flush=True)\n")


def alive(pid, born=None):
    """born = instante de criação: o Windows reutiliza PIDs, e outro processo com o mesmo número não é o órfão."""
    if born and sandbox.proc_ctime(pid) != born:
        return False
    r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in r.stdout


class AutonomyTests(unittest.TestCase):
    def test_job_object_kills_executor_with_engine_and_mission_still_completes(self):
        self._scenario(job=True)

    def test_without_job_isolation_orphan_is_killed_on_recovery(self):
        self._scenario(job=False)

    def _scenario(self, job):
        if os.name != "nt":
            self.skipTest("teste de órfão calibrado para Windows (taskkill)")
        e = Env(vcs=False); self.addCleanup(e.cleanup)
        open(os.path.join(e.scripts, "slow.py"), "w").write(SLOW)
        marker = os.path.join(e.tmp, "marker")
        cfg = [{"name": n, "enabled": False} for n in ("claude-code", "codex", "deepseek")] + [
            {"name": "exec-x", "argv": [PY, os.path.join(e.scripts, "slow.py"), marker], "capabilities": {"code": True, "audit": False, "vendor": "x"}},
            {"name": "aud-y", "argv": [PY, os.path.join(e.scripts, "auditor.py"), "VEREDITO: APROVADO"], "capabilities": {"audit": True, "code": False, "vendor": "y"}}]
        cfg_path = os.path.join(e.tmp, "adapters.json"); json.dump(cfg, open(cfg_path, "w"))
        e.mission([e.task("T1", executor="exec-x")])
        env = {**os.environ, "MOTOR_DB": os.path.join(e.tmp, "m.db"), "MOTOR_ADAPTERS": cfg_path,
               "MOTOR_HEARTBEAT": os.path.join(e.tmp, "hb"),
               "MOTOR_CFG": json.dumps({"use_vcs": False, "require_push": False, "lease_ttl": 3, "check_interval": 1, "instructions": [], "job_isolation": job})}
        sup = subprocess.Popen([PY, "-m", "motor.supervisor", "--", PY, "-m", "motor.cli", "daemon", "--workdir", e.ws,
                                "--exit-when-idle", "--poll", "0.5"], cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: subprocess.run(["taskkill", "/PID", str(sup.pid), "/T", "/F"], capture_output=True))
        db = Db(os.path.join(e.tmp, "m.db"))
        # espera a execução começar (executor vivo + pid registrado)
        deadline, orphan = time.time() + 40, None
        while time.time() < deadline:
            t = db.one("SELECT state, lease_owner FROM tasks WHERE key='T1'")
            pid = db.get_ctl("pid:1")
            if t["state"] == "running" and pid and pid != "0":
                orphan, owner = int(pid.split(":")[0]), t["lease_owner"]
                born = sandbox.proc_ctime(orphan); break
            time.sleep(0.3)
        self.assertIsNotNone(orphan, "execução não iniciou")
        engine_pid = int(owner.rsplit(":", 2)[1])
        self.assertTrue(born, "sem identidade do processo")
        self.assertTrue(alive(orphan, born))
        # MORTE BRUSCA do motor (sem /T): o executor filho fica órfão e vivo
        subprocess.run(["taskkill", "/PID", str(engine_pid), "/F"], capture_output=True)
        time.sleep(1.5)
        if job:
            self.assertFalse(alive(orphan, born), "Job Object: o executor deve morrer junto com o motor")
        else:
            self.assertTrue(alive(orphan, born), "sem Job Object o executor fica órfão")
        # nenhum comando humano daqui em diante: só espera
        deadline = time.time() + 150
        while time.time() < deadline and db.one("SELECT state FROM tasks WHERE key='T1'")["state"] != "done":
            time.sleep(1)
        st = db.one("SELECT state FROM tasks WHERE key='T1'")["state"]
        self.assertEqual(st, "done", f"missão não concluiu sozinha; estado={st}")
        self.assertTrue(db.rows("SELECT * FROM events WHERE kind='recovered'"))
        if not job:
            self.assertTrue(db.rows("SELECT * FROM events WHERE kind='orphan_killed'"))
        self.assertFalse(alive(orphan, born), "nenhum executor órfão pode sobrar")
        self.assertEqual(db.get_ctl("paused"), None)                  # ninguém pausou/retomou manualmente
        self.assertEqual(db.one("SELECT verdict FROM audits")["verdict"], "aprovado")
        self.assertEqual(sup.wait(timeout=60), 0)
        db.close()


if __name__ == "__main__":
    unittest.main()
