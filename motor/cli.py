"""CLI: py -m motor.cli {init,mission,run,status,audit,pause,resume,adapters,serve}"""
from __future__ import annotations
import argparse, json, os, sys

from . import dashboard, planner
from .db import Db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build(args):
    from . import adapters
    from .engine import Engine

    db = Db(args.db)
    reg = adapters.load_registry(os.environ.get("MOTOR_ADAPTERS") or os.path.join(ROOT, "config", "adapters.json"))
    cfg = {"instructions": [os.path.join(ROOT, f) for f in ("AGENTS.md", "MISSION.md")], "heartbeat": os.environ.get("MOTOR_HEARTBEAT") or os.path.join(ROOT, "state", "heartbeat"),
           **json.loads(os.environ.get("MOTOR_CFG", "{}"))}
    work = os.path.realpath(args.workdir)
    # próxima missão: *.json, ordem de nome, uma vez cada. Fila do PROJETO (workdir), nunca de ROOT: em produção ROOT é
    # a cópia da release e a fila lá seria descartada/ignorada a cada nova versão
    cfg.setdefault("queue_dir", os.path.join(work, "state", "fila"))
    # em produção o código roda de uma release (ROOT é a cópia): o repositório do motor é o dono do banco em <repo>/state/
    owns_db = os.path.realpath(args.db) == os.path.join(work, "state", "motor.db")
    # a porta não depende de onde está o banco: com --db/MOTOR_DB em caminho alternativo, um repositório git (com ou
    # sem remoto) continua passando pelo registro de autorizações para commit/push
    # MOTOR_CFG vem do ambiente (qualquer processo/agente o define): não pode desligar a porta (authz_repo null/""/false)
    # nem redirecioná-la para outro repositório já autorizado. A decisão é só daqui; o pedido externo só pode ENDURECER
    # (ativar a porta onde ela estaria desligada), nunca afrouxar.
    requested = cfg.pop("authz_repo", None)
    if work == os.path.realpath(ROOT) or owns_db or _may_publish(work):
        cfg["authz_repo"] = os.path.basename(work)     # commit/push passam pelo registro de autorizações
    elif isinstance(requested, str) and requested.strip():
        cfg["authz_repo"] = requested
    if owns_db:
        cfg.setdefault("test_log", os.path.join(work, "state", "testes-ao-vivo.log"))
        cfg["diario"], cfg["temporarias"] = os.path.join(work, "state"), os.path.join(work, "state", "temporarias")
    cfg.pop("publicacao", None)                        # o ambiente não liga nem aponta a publicação automática para outro lugar
    if owns_db and os.path.dirname(os.path.realpath(ROOT)) == os.path.realpath(os.path.join(work, "state", "releases")):
        # só o motor que roda de uma release do próprio repositório publica; a política é a da versão em uso
        cfg["publicacao"] = {"estado": os.path.join(work, "state"), "politica": os.path.join(ROOT, "config", "publicacao.json"), "cada": 60}
    return db, reg, Engine(db, reg, args.workdir, ROOT, cfg)


def _may_publish(work):
    """True se o projeto pode receber commit/push (é repositório git, com ou sem remoto) OU se não dá para afirmar
    com segurança que não é (falha fechada). Só é False quando o diretório comprovadamente não é repositório git.
    Repositório sem remoto também recebe commit: a ausência de remoto não desliga a porta de autorização."""
    if any(os.environ.get(v) for v in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return True                                     # git apontado por ambiente: há repositório
    d = work
    while True:
        try:                                            # os.path.lexists engoliria OSError e falharia aberta
            os.lstat(os.path.join(d, ".git"))
            return True
        except (FileNotFoundError, NotADirectoryError):
            pass                                        # comprovadamente ausente neste nível
        except Exception:
            return True                                 # acesso negado/erro de E/S: indeterminado => porta ativa
        parent = os.path.dirname(d)
        if parent == d:
            return False                                # ambiente isolado sem git: nada a publicar
        d = parent


def _human_order(action):
    """Ordem direta e atual de Lucas (release de produção nunca é autorização permanente, ver authz.NEVER): exige
    terminal interativo e confirmação digitada na hora. Sem terminal (agente, hook, script, entrada redirecionada)
    a operação é recusada; nada é feito."""
    try:
        interactive = sys.stdin is not None and sys.stdin.isatty() and sys.stdout is not None and sys.stdout.isatty()
    except Exception:
        interactive = False
    if not interactive:
        print(f"erro: {action} de produção exige ordem direta de Lucas em terminal interativo; nada foi feito",
              file=sys.stderr)
        return False
    word = action.upper()
    try:
        ans = input(f"{action} de produção: confirme digitando {word}: ")
    except (EOFError, KeyboardInterrupt):
        ans = ""
    if ans.strip() != word:
        print(f"erro: confirmação não recebida; {action} cancelado", file=sys.stderr)
        return False
    return True


class _Parser(argparse.ArgumentParser):
    """Erros de interpretação citam os argumentos recebidos; o hook pre-push passa a URL do remoto como argumento,
    então toda mensagem de erro passa pela mesma limpeza de credenciais de `motor/vcs.py`."""

    def error(self, message):
        from .vcs import redact_url
        super().error(redact_url(message))


def main(argv=None):
    ap = _Parser("motor")
    ap.add_argument("cmd", choices=["mission", "run", "status", "audit", "pause", "resume", "adapters", "serve", "doctor", "daemon", "detect", "scan", "hooks", "deps", "guard-xml", "activity", "release", "authz"])
    ap.add_argument("arg", nargs="?"); ap.add_argument("rest", nargs="?")
    ap.add_argument("--db", default=os.environ.get("MOTOR_DB", os.path.join(ROOT, "state", "motor.db")))
    ap.add_argument("--workdir", default=os.getcwd())
    ap.add_argument("--exit-when-idle", action="store_true")
    ap.add_argument("--staged", action="store_true"); ap.add_argument("--pending", action="store_true")
    ap.add_argument("--poll", type=float, default=5.0)
    a, extras = ap.parse_known_args(argv)
    revoking = a.cmd == "authz" and a.arg == "revoke"
    if extras and not (revoking and a.rest is None and len(extras) == 1):
        from .vcs import redact_url
        ap.error(redact_url("unrecognized arguments: " + " ".join(extras)))
    if revoking:
        try:
            rid = int(a.rest or "")
        except ValueError:
            rid = 0
        if rid <= 0:
            print("erro: o id da autorização deve ser um número inteiro positivo; nada foi revogado", file=sys.stderr)
            return 2
    if a.cmd == "scan":          # usado pelos hooks do git: rápido, sem abrir banco nem adaptadores
        import subprocess
        from . import security, vcs
        repo = os.getcwd()
        if a.pending:
            # pre-push: o git informa na entrada padrão as refs/SHAs que serão enviados; varre esses commits
            lines = [] if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read().splitlines()
            try:
                if any(ln.strip() for ln in lines):
                    hits = vcs.scan_push_refs(repo, lines, a.arg or None)
                else:
                    hits = vcs.scan_pending(repo)
            except (vcs.VcsError, subprocess.TimeoutExpired) as e:
                print(f"varredura de segredos falhou ({type(e).__name__}: {vcs.redact_url(e)}); push abortado por segurança",
                      file=sys.stderr)
                return 1
        else:                    # conteúdo staged (índice), que é o que o commit grava — não a cópia de trabalho
            try:
                hits = vcs.scan_index(repo)
            except (vcs.VcsError, subprocess.TimeoutExpired) as e:
                print(f"varredura de segredos falhou ({type(e).__name__}: {vcs.redact_url(e)}); commit abortado por segurança",
                      file=sys.stderr)
                return 1
        for f, k in hits:
            print(f"SEGREDO DETECTADO: {f} ({k})", file=sys.stderr)
        return 1 if hits else 0
    if a.cmd == "guard-xml":      # SOMENTE gera o arquivo e mostra os comandos; não instala nada
        from . import guard
        out, cmds = guard.write_task_xml(a.workdir)
        print("arquivo:", out)
        for k, v in cmds.items():
            print(f"{k}: {v}")
        return 0
    if a.cmd == "release":        # congela o commit atual; a guarda troca o daemon para esta versão
        from . import release
        st = os.path.join(ROOT, "state")
        if a.arg == "verify":
            cur = release.current(st)[0]
            bad = release.verify(st, cur) if cur else ["sem_release"]
            print(json.dumps({"release": cur, "violacoes": bad}, ensure_ascii=False)); return 0 if not bad else 1
        if a.arg == "list":
            print(json.dumps(release.list_releases(st), ensure_ascii=False)); return 0
        if a.arg not in (None, "rollback"):
            print(f"erro: subcomando de release desconhecido: {a.arg}; nada foi feito", file=sys.stderr); return 2
        if not _human_order("rollback" if a.arg == "rollback" else "release"):
            return 1
        if a.arg == "rollback":
            rb = release.rollback(st); print(f"rollback para {rb[0]}" if rb[0] else "rollback indisponível"); return 0 if rb[0] else 1
        short, path = release.create(ROOT, st)
        print(f"release {short} criada, validada e promovida (anterior guardada para rollback)"); return 0
    if a.cmd == "activity":       # somente leitura: usado por supervisão externa
        from . import activity
        d = Db(a.db)
        print(json.dumps(activity.snapshot(a.workdir, d), ensure_ascii=False, indent=1)); return 0
    if a.cmd == "hooks":
        from . import vcs
        print(vcs.install_hooks(a.workdir, ROOT, sys.executable)); return 0
    if a.cmd == "deps":          # único caminho permitido para instalar dependências
        from . import deps
        req = a.arg or os.path.join(ROOT, "requirements.txt")
        allow = os.path.join(ROOT, "config", "deps.allow.json")
        problems, entries = deps.validate(req, allow) if os.path.exists(req) else (["requirements.txt inexistente"], [])
        if problems:
            print("DEPENDÊNCIAS RECUSADAS: " + "; ".join(problems), file=sys.stderr); return 1
        return deps.install(req, allow)
    if a.cmd == "authz":        # authz list | authz revoke <id>  (conceder: pelo painel/aprovação de pedido, por humano)
        from . import authz
        db = Db(a.db)
        try:
            if revoking:
                authz.revoke(db, rid)
            print(json.dumps(authz.listing(db), ensure_ascii=False, indent=1, default=str))
        finally:
            db.close()
        return 0
    db, reg, eng = build(a)
    if a.cmd == "mission":
        src = open(a.arg, encoding="utf-8").read()
        mid, problems = planner.create_mission(db, src)
        print(json.dumps({"mission": mid, "problemas_do_plano": problems}, ensure_ascii=False))
    elif a.cmd == "run":
        print(eng.run())
    elif a.cmd == "daemon":
        # Autonomia: não encerra sozinho (salvo --exit-when-idle). Retoma sem comando humano;
        # pausa/emergência de Lucas continuam prevalecendo (o daemon apenas aguarda).
        import time
        while True:
            r = eng.step()
            if r == "ocioso" and a.exit_when_idle:
                return 0
            if r in ("ocioso", "sem-missão", "pausado", "emergência", "limite", "aguardando", "sem-executor", "auditoria-pendente", "aguardando-humano", "pendente-externo", "executor-indisponivel", "troca-pendente",
                     "auditoria-inconclusiva", "publicacao-pendente", "commit-falhou"):
                time.sleep(a.poll)
    elif a.cmd == "detect":
        from . import adapters
        found = adapters.detect_installed()
        p = os.path.join(ROOT, "state", "adapters.local.json")      # state/ é ignorado pelo git: caminhos locais não vão ao GitHub
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(found, fh, indent=1)
        print(f"detectados: {[f['name'] for f in found]} -> state/adapters.local.json (não versionado)")
    elif a.cmd == "status":
        print(json.dumps(dashboard.snapshot(db, reg), ensure_ascii=False, indent=1, default=str))
    elif a.cmd == "audit":
        m = db.one("SELECT id FROM missions ORDER BY id DESC LIMIT 1")
        rep = eng.coverage_audit(m["id"]); print(json.dumps(rep, ensure_ascii=False, indent=1)); return 0 if rep["complete"] else 2
    elif a.cmd == "pause":
        db.set_ctl("paused", "1")
    elif a.cmd == "resume":
        db.set_ctl("paused", "0")
    elif a.cmd == "adapters":
        print(json.dumps([x.describe() for x in reg.values()], ensure_ascii=False, indent=1))
    elif a.cmd == "doctor":
        need = {"claude-code": "instalar o CLI 'claude' e fazer login (claude /login)",
                "codex": "instalar o CLI 'codex' e fazer login",
                "deepseek": "definir DEEPSEEK_API_KEY (variável de ambiente ou ~/.motor-universal/credentials.json)"}
        ok = [n for n, x in reg.items() if x.available()]
        for n, x in reg.items():
            print(("OK      " if x.available() else "FALTA   ") + n + ("" if x.available() else " -> " + need.get(n, "ver config/adapters.json")))
        coders = [n for n in ok if reg[n].can("code")]; auds = [n for n in ok if reg[n].can("audit")]
        print(f"executores de código: {coders or 'NENHUM'} | auditores: {auds or 'NENHUM'}")
        independent = any(reg[a].independent_of(reg[c]) for c in coders for a in auds)
        print("independência: " + ("ok" if independent else "INSUFICIENTE (precisa de >= 2 agentes distintos)"))
        return 0 if independent else 3
    elif a.cmd == "serve":
        srv = dashboard.make_server(db, reg); print(f"http://127.0.0.1:8765/?token={srv.token}"); print("token de admin (ações; informe quando o painel pedir):", srv.admin_token); srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
