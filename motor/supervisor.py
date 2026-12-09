"""Supervisor externo: processo separado que inicia o motor, vigia o heartbeat e o reinicia
(com backoff) se morrer ou travar. Respeita pausa/emergência de Lucas: não reinicia nesse caso.
Uso: py -m motor.supervisor -- py -m motor.cli run --workdir X"""
from __future__ import annotations
import os, subprocess, sys, time

from .adapters import kill_tree
from .db import Db


def supervise(cmd, heartbeat, db_path=None, hb_timeout=180, poll=5, max_restarts=20, base_backoff=2, stop_when_idle=None):
    restarts, proc = 0, None
    while restarts <= max_restarts:
        db = Db(db_path) if db_path else None
        if db and (db.get_ctl("paused") == "1" or db.get_ctl("emergency") == "1"):
            db.close(); time.sleep(poll); continue          # pausa humana prevalece
        if db: db.close()
        proc = subprocess.Popen(cmd)
        start = time.time()
        while proc.poll() is None:
            time.sleep(poll)
            try:
                age = time.time() - os.path.getmtime(heartbeat)
            except OSError:
                age = time.time() - start
            if age > hb_timeout:
                kill_tree(proc); break
        rc = proc.poll()
        if rc == 0:
            return "concluido"
        restarts += 1
        time.sleep(min(base_backoff * 2 ** min(restarts, 5), 60))
    return "max-reinicios"


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    hb = os.environ.get("MOTOR_HEARTBEAT", "state/heartbeat")
    print(supervise(args, hb, os.environ.get("MOTOR_DB", "state/motor.db")))
