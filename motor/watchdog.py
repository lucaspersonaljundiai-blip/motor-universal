"""Watchdog independente do executor.
- verifica a cada CHECK_INTERVAL (60s); investiga após STALL_AFTER (300s) sem sinal;
- sinais de ATIVIDADE (saída, mudança no workspace) provam vida, não progresso;
- PROGRESSO real = hash do workspace mudou entre tentativas (ver engine.stagnation);
- leases com expiração + compare-and-set evitam execução duplicada;
- recover() devolve à fila tarefas órfãs após reinício."""
from __future__ import annotations
import json, os, threading, time

from . import security

CHECK_INTERVAL = 60
STALL_AFTER = 300
LEASE_TTL = 120


def acquire(db, task_id, owner, ttl=LEASE_TTL):
    now = time.time()
    return db.cas("UPDATE tasks SET state='running', lease_owner=?, lease_expires=?, last_activity=?, updated=? "
                  "WHERE id=? AND (state='ready' OR (state='running' AND lease_expires<?))",
                  (owner, now + ttl, now, now, task_id, now))


def renew(db, task_id, owner, ttl=LEASE_TTL):
    now = time.time()
    return db.cas("UPDATE tasks SET lease_expires=?, updated=? WHERE id=? AND lease_owner=? AND state='running'",
                  (now + ttl, now, task_id, owner))


def release(db, task_id, owner, state):
    return db.cas("UPDATE tasks SET state=?, lease_owner=NULL, lease_expires=0, updated=? WHERE id=? AND lease_owner=?",
                  (state, time.time(), task_id, owner))


def checkpoint(db, task_id, **data):
    db.update("tasks", task_id, checkpoint=data, updated=time.time())
    db.event("checkpoint", task_id, **{k: v for k, v in data.items() if k != "output"})


def recover(db):
    """Após reinício: tarefas 'running' com lease expirada voltam a 'ready' (checkpoint preservado)."""
    now = time.time()
    orphans = db.rows("SELECT id FROM tasks WHERE state='running' AND lease_expires<?", (now,))
    for o in orphans:
        pid = db.get_ctl(f"pid:{o['id']}")
        if pid and pid != "0":
            from .adapters import kill_pid_tree
            kill_pid_tree(int(pid))                 # executor órfão do motor morto: encerra antes de re-executar
            db.set_ctl(f"pid:{o['id']}", "0"); db.event("orphan_killed", o["id"], pid=int(pid))
        db.cas("UPDATE tasks SET state='ready', lease_owner=NULL, lease_expires=0 WHERE id=? AND state='running'", (o["id"],))
        db.event("recovered", o["id"], reason="lease expirada")
    return [o["id"] for o in orphans]


class Monitor:
    """Instância por execução. on_activity() é chamado pelo adaptador; should_stop() consultado pelo executor."""
    def __init__(self, db, task_id, owner, workdir, quiet_allowance=0, stall_after=STALL_AFTER,
                 check_interval=CHECK_INTERVAL, clock=time.time, lease_ttl=LEASE_TTL, heartbeat=None):
        self.db, self.task_id, self.owner, self.workdir = db, task_id, owner, workdir
        self.quiet_allowance = quiet_allowance   # janela declarada de operação silenciosa legítima
        self.stall_after, self.check_interval, self.clock = stall_after, check_interval, clock
        self.lease_ttl, self.heartbeat = lease_ttl, heartbeat
        self.last_signal = clock(); self.last_hash = None
        self.stop_reason = ""; self.investigations = 0
        self._stop = threading.Event(); self._th = None

    def on_activity(self, kind="output"):
        self.last_signal = self.clock()

    def should_stop(self):
        if self.db.get_ctl("paused") == "1" or self.db.get_ctl("emergency") == "1":
            return "cancel"
        return self.stop_reason

    def check_once(self):
        """Uma verificação. Retorna 'ok' | 'investigando' | 'stalled'."""
        renew(self.db, self.task_id, self.owner, self.lease_ttl)
        if self.heartbeat:
            heartbeat_file(self.heartbeat)        # motor vivo mesmo com executor longo: o supervisor externo não o mata
        try:
            h = security.tree_hash(self.workdir)
        except OSError:
            h = self.last_hash
        if h != self.last_hash:
            if self.last_hash is not None:
                self.last_signal = self.clock()    # mudança real no workspace = sinal
            self.last_hash = h
        idle = self.clock() - self.last_signal
        limit = self.stall_after + self.quiet_allowance
        if idle < self.stall_after:
            return "ok"
        if idle < limit:
            self.investigations += 1
            self.db.event("watchdog_investigate", self.task_id, idle=round(idle))
            return "investigando"       # operação demorada declarada: tolerada até o limite
        self.stop_reason = "stall"
        self.db.event("watchdog_stall", self.task_id, idle=round(idle))
        return "stalled"

    def start(self):
        def loop():
            while not self._stop.wait(self.check_interval):
                self.check_once()
        self._th = threading.Thread(target=loop, daemon=True); self._th.start()

    def stop(self):
        self._stop.set()


def heartbeat_file(path):
    """Usado pelo supervisor externo: o motor toca este arquivo a cada ciclo."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(str(time.time()))
