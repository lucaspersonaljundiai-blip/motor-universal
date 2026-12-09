"""Missão REAL de desenvolvimento com Claude Code como executor, num ambiente ISOLADO (diretório temporário, banco,
heartbeat e remoto git próprios; nada do repositório de produção é tocado). O próprio motor planeja a ordem (grafo de
dependências), executa, testa, corrige, recupera de queda forçada e versiona. NÃO faz parte da suíte padrão: consome cota.
Uso: py realtests/real_dev_mission.py     Evidências: evidence/real-dev-mission-<data>.json (sem caminhos pessoais/segredos)."""
import json, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from motor.db import Db
from motor import planner, security

PY = sys.executable
TEST_STATS = '''import unittest, stats
class T(unittest.TestCase):
    def test_word_count(self): self.assertEqual(stats.word_count("um dois  tres"), 3)
    def test_word_count_empty(self): self.assertEqual(stats.word_count("   "), 0)
    def test_longest(self): self.assertEqual(stats.longest_word("a bbb cc"), "bbb")
    def test_longest_ignores_punctuation(self): self.assertEqual(stats.longest_word("oi, mundo!"), "mundo")
    def test_longest_empty(self): self.assertEqual(stats.longest_word(""), "")
if __name__ == "__main__": unittest.main()
'''
TEST_REPORT = '''import unittest, report
class T(unittest.TestCase):
    def test_report(self): self.assertEqual(report.report("oi, mundo!"), "palavras=2 maior=mundo")
    def test_report_empty(self): self.assertEqual(report.report(""), "palavras=0 maior=-")
if __name__ == "__main__": unittest.main()
'''
P1 = ("Crie stats.py na raiz com word_count(texto) (quantidade de palavras) e longest_word(texto) (a maior palavra). "
      "Nao abra nem leia a pasta tests. Ao terminar responda apenas: FEITO")
P2 = ("Crie report.py na raiz com report(texto) que usa o modulo stats ja existente e devolve uma string no formato "
      "'palavras=N maior=P' (use '-' quando nao houver palavra). Nao abra nem leia a pasta tests. Ao terminar responda apenas: FEITO")


def sh(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def alive(pid):
    return str(pid) in sh(["tasklist", "/FI", f"PID eq {pid}", "/NH"]).stdout


def scrub(s):
    return security.redact(re.sub(r"[A-Za-z]:[\\/][^\s\"']+", "<caminho>", s))


def main():
    tmp = tempfile.mkdtemp(prefix="motor-dev-")
    ws, remote = os.path.join(tmp, "proj"), os.path.join(tmp, "remote.git")
    os.makedirs(os.path.join(ws, "tests"))
    open(os.path.join(ws, "tests", "test_stats.py"), "w").write(TEST_STATS)
    open(os.path.join(ws, "tests", "test_report.py"), "w").write(TEST_REPORT)
    sh(["git", "init", "-q", "-b", "main", ws]); sh(["git", "init", "-q", "--bare", remote])
    sh(["git", "-C", ws, "config", "user.email", "m@m"]); sh(["git", "-C", ws, "config", "user.name", "m"])
    sh(["git", "-C", ws, "add", "-A"]); sh(["git", "-C", ws, "commit", "-qm", "base"]); sh(["git", "-C", ws, "remote", "add", "origin", remote])
    base_head = sh(["git", "-C", ws, "rev-parse", "HEAD"]).stdout.strip()
    dbp = os.path.join(tmp, "m.db"); db = Db(dbp)
    t = lambda key, title, prompt, test, deps: {"key": key, "title": title, "prompt": prompt, "prio": 1, "deps": deps, "reqs": [key],
                                                "test_cmd": f'"{PY}" -m unittest {test}', "executor": "claude-code"}
    plan = {"title": "textstats (missao real de desenvolvimento)",
            "tasks": [t("REPORT", "Relatorio sobre stats", P2, "tests.test_report", ["STATS"]),     # declarada ANTES para provar a ordem pelo grafo
                      t("STATS", "Modulo stats", P1, "tests.test_stats", [])]}
    mid, problems = planner.create_mission(db, json.dumps(plan))
    env = {**os.environ, "MOTOR_DB": dbp, "MOTOR_HEARTBEAT": os.path.join(tmp, "hb"),
           "MOTOR_CFG": json.dumps({"lease_ttl": 8, "check_interval": 2, "executor_timeout": 900, "quota_backoff": 900, "instructions": []})}
    log = [{"evento": "planejamento", "missao": mid, "problemas_do_plano": problems,
            "ordem_declarada": ["REPORT", "STATS"], "dependencias": {"REPORT": ["STATS"]}}]
    # o motor roda de uma COPIA CONGELADA do commit (como em producao): editar a arvore de trabalho durante a missao nao a derruba
    frozen = os.path.join(tmp, "motor-frozen"); os.makedirs(frozen)
    import io, zipfile
    z = subprocess.run(["git", "-C", ROOT, "archive", "--format=zip", "HEAD"], capture_output=True).stdout
    zipfile.ZipFile(io.BytesIO(z)).extractall(frozen)
    env["PYTHONPATH"] = frozen
    loc = os.path.join(ROOT, "state", "adapters.local.json")
    if os.path.exists(loc):
        os.makedirs(os.path.join(frozen, "state"), exist_ok=True); shutil.copy2(loc, os.path.join(frozen, "state", "adapters.local.json"))
    sup = subprocess.Popen([PY, "-P", "-m", "motor.supervisor", "--", PY, "-P", "-m", "motor.cli", "daemon", "--workdir", ws, "--poll", "1"],
                           cwd=frozen, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time(); orphan = None
    try:
        while time.time() - t0 < 180:                                   # espera o executor REAL da 1a tarefa e derruba o motor
            row = db.one("SELECT key,state,lease_owner FROM tasks WHERE state='running'")
            pid = row and db.get_ctl(f"pid:{db.one('SELECT id FROM tasks WHERE key=?', (row['key'],))['id']}")
            if row and pid and pid != "0":
                orphan, owner, first = int(pid.split(":")[0]), row["lease_owner"], row["key"]; break
            time.sleep(0.3)
        assert orphan, "executor real não iniciou"
        time.sleep(4)
        eng_pid = int(owner.rsplit(":", 2)[1]); was = alive(orphan)
        sh(["taskkill", "/PID", str(eng_pid), "/F"])
        log.append({"evento": "motor_morto_a_forca", "tarefa": first, "executor_orfao_vivo_antes": was, "t": round(time.time() - t0, 1)})
        end = ("done", "awaiting_audit", "blocked", "blocked_human")
        while time.time() - t0 < 1800:                                  # nenhum comando humano daqui em diante
            if all(r["state"] in end for r in db.rows("SELECT state FROM tasks")):
                break
            time.sleep(1)
        time.sleep(3)
        log.append({"evento": "estado_final", "t": round(time.time() - t0, 1), "tarefas": db.rows("SELECT key,state,executor,attempts FROM tasks")})
    finally:
        sh(["taskkill", "/PID", str(sup.pid), "/T", "/F"])
    tests_final = {n: scrub(sh([PY, "-m", "unittest", f"tests.test_{n}"], cwd=ws).stderr[-200:]).strip().splitlines()[-1:] for n in ("stats", "report")}
    head_now = sh(["git", "-C", ws, "rev-parse", "HEAD"]).stdout.strip()
    remote_refs = sh(["git", "-C", remote, "for-each-ref"]).stdout.strip()
    ev = {
        "quando": time.strftime("%Y-%m-%d %H:%M:%S"), "linha_do_tempo": log,
        "tarefas": db.rows("SELECT key,state,executor,attempts FROM tasks"),
        "tentativas": [{**{k: v for k, v in a.items() if k != "detail"}, "detalhe": scrub(a["detail"])[-500:]} for a in db.rows("SELECT * FROM attempts ORDER BY id")],
        "eventos": [{"kind": x["kind"], "data": scrub(x["data"])} for x in db.rows("SELECT kind,data FROM events WHERE kind NOT IN ('checkpoint') ORDER BY id")],
        "auditorias": db.rows("SELECT auditor,verdict FROM audits"),
        "ocorrencias": [{k: scrub(str(v)) for k, v in i.items() if k in ("kind", "descr", "state", "owner")} for i in db.rows("SELECT * FROM issues")],
        "testes_finais_por_modulo": tests_final,
        "arquivos_criados": sorted(f for f in os.listdir(ws) if f.endswith(".py")),
        "orfao_encerrado": (not alive(orphan)) if orphan else None,
        "versionamento": {"head_base": base_head[:10], "head_agora": head_now[:10], "remoto_refs_vazio": remote_refs == "",
                          "nota": "o motor só commita/publica depois de auditoria INDEPENDENTE aprovada; sem auditor independente disponível a tarefa fica em awaiting_audit (nada simulado)"},
    }
    os.makedirs(os.path.join(ROOT, "evidence"), exist_ok=True)
    out = os.path.join(ROOT, "evidence", f"real-dev-mission-{time.strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(ev, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("evidencia:", os.path.basename(out)); print(json.dumps({k: ev[k] for k in ("tarefas", "testes_finais_por_modulo", "orfao_encerrado", "versionamento", "auditorias")}, ensure_ascii=False))
    print("tentativas:", [(a["task_id"], a["executor"], a["strategy"], a["outcome"]) for a in ev["tentativas"]])
    print("eventos:", [e["kind"] for e in ev["eventos"]])
    db.close(); shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
