"""Autonomia de ponta a ponta com processos reais: supervisor -> daemon -> executor.
ATENÇÃO: os 'agentes' aqui são scripts (dublês). Provam o mecanismo do motor (matar motor, órfão, retomada),
NÃO substituem a prova com Claude/Codex/DeepSeek reais, que segue pendente (ver ROADMAP)."""
import json, os, subprocess, sys, time, unittest

from motor.db import Db
from tests.helpers import Env, PY

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOW = ("import sys,os,time\nm=sys.argv[1]\n"
        "if not os.path.exists(m):\n open(m,'w').write(str(os.getpid())); print('iniciando',flush=True); time.sleep(40)\n"
        "open('out.txt','w').write('ok'); print('feito',flush=True)\n")


def alive(pid):
    r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in r.stdout


class AutonomyTests(unittest.TestCase):
    def test_engine_killed_midtask_supervisor_restarts_and_mission_completes_without_human_command(self):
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
               "MOTOR_CFG": json.dumps({"use_vcs": False, "require_push": False, "lease_ttl": 3, "check_interval": 1, "instructions": []})}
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
                orphan, owner = int(pid), t["lease_owner"]; break
            time.sleep(0.3)
        self.assertIsNotNone(orphan, "execução não iniciou")
        engine_pid = int(owner.rsplit(":", 2)[1])
        self.assertTrue(alive(orphan))
        # MORTE BRUSCA do motor (sem /T): o executor filho fica órfão e vivo
        subprocess.run(["taskkill", "/PID", str(engine_pid), "/F"], capture_output=True)
        time.sleep(0.5); self.assertTrue(alive(orphan), "o executor deveria ter ficado órfão")
        # nenhum comando humano daqui em diante: só espera
        deadline = time.time() + 150
        while time.time() < deadline and db.one("SELECT state FROM tasks WHERE key='T1'")["state"] != "done":
            time.sleep(1)
        st = db.one("SELECT state FROM tasks WHERE key='T1'")["state"]
        self.assertEqual(st, "done", f"missão não concluiu sozinha; estado={st}")
        self.assertTrue(db.rows("SELECT * FROM events WHERE kind='recovered'"))
        self.assertTrue(db.rows("SELECT * FROM events WHERE kind='orphan_killed'"))
        self.assertFalse(alive(orphan), "executor órfão deveria ter sido encerrado na recuperação")
        self.assertEqual(db.get_ctl("paused"), None)                  # ninguém pausou/retomou manualmente
        self.assertEqual(db.one("SELECT verdict FROM audits")["verdict"], "aprovado")
        self.assertEqual(sup.wait(timeout=60), 0)
        db.close()


if __name__ == "__main__":
    unittest.main()
