"""Publicação automática com travas (ordem do Lucas, 16/12/2026). Uma versão sai sozinha só quando TUDO vale: cada commit veio
de uma tarefa testada e aprovada na auditoria, nada sensível mudou e a suíte e o aceite passam no commit exato que será publicado.
Coisa sensível (lista em config/publicacao.json, que nenhum executor altera) vira um pedido ao Lucas. A versão anterior fica
guardada; o guarda confere a nova antes de ligar o motor nela e volta sozinho se a conferência falhar.
A política usada é sempre a da versão EM USO: a versão candidata nunca afrouxa a própria trava. Na dúvida, não publica."""
from __future__ import annotations
import ast, fnmatch, hashlib, json, os, re, subprocess, sys, time

from . import issues, release, sandbox, security, temporarios
from .adapters import run_monitored

MARCA = "PUBLICACAO.json"        # em state/releases: a publicação que o guarda ainda precisa conferir
TOPO = "(fora de função)"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class Erro(Exception):
    pass


def _git(repo, *a, ok=(0,)):
    r = subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=120, creationflags=NO_WINDOW)
    if r.returncode not in ok:
        raise Erro(f"git {a[0]} falhou")
    return r.stdout


def politica(caminho):
    """A política, ou None se ela não dá para ler inteira (sem política não há publicação automática)."""
    try:
        with open(caminho, encoding="utf-8") as fh:
            p = json.load(fh)
        listas = all(isinstance(p[k], list) and p[k] and all(isinstance(x, str) for x in p[k])
                     for k in ("sensiveis", "palavras", "testes", "fumaca"))
        if not listas or not isinstance(p["funcoes"], dict):
            return None
        for x in p["palavras"]:
            re.compile(x)
        float(p.get("intervalo_horas", 6))
        return p
    except (OSError, ValueError, KeyError, TypeError, re.error):
        return None


def palavra_sensivel(texto, pol):
    """A palavra protegida que aparece no texto, ou ''."""
    for p in pol["palavras"]:
        m = re.search(p, texto, re.I)
        if m:
            return m.group(0)
    return ""


def _funcoes(texto):
    """[(primeira linha, última linha, nome)] das funções do arquivo."""
    return [(min([n.lineno] + [d.lineno for d in n.decorator_list]), n.end_lineno, n.name) for n in ast.walk(ast.parse(texto))
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _tocadas(texto, linhas):
    """Funções (todas as que contêm a linha) e TOPO para linha com conteúdo fora de qualquer função."""
    fs, out, todas = _funcoes(texto), set(), texto.splitlines()
    for n in linhas:
        dentro = {nome for a, b, nome in fs if a <= n <= b}
        if dentro:
            out |= dentro
        elif n <= len(todas) and todas[n - 1].strip():
            out.add(TOPO)
    return out


def sensiveis(repo, de, para, pol):
    """Motivos (frases) para a mudança entre dois commits precisar do Lucas; [] = nada sensível."""
    motivos = []
    partes = _git(repo, "diff", "--no-renames", "--name-only", "-z", de, para).split("\0")
    for rel in (p for p in partes if p):
        if sandbox._match(rel, pol["sensiveis"]):
            motivos.append(rel)
            continue
        diff = _git(repo, "diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--text", "-U0", de, para, "--", rel)
        linhas = [x[1:] for x in diff.splitlines() if x[:1] in "+-" and not x.startswith(("+++", "---"))]
        achada = palavra_sensivel(rel + "\n" + "\n".join(linhas), pol)
        if achada:
            motivos.append(f"{rel} (cita {achada})")
            continue
        nomes = pol["funcoes"].get(rel)
        if not nomes:
            continue
        tocadas = set()
        try:
            for commit, grupo in ((de, 1), (para, 3)):
                alvo = []
                for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", diff, re.M):
                    ini, n = int(m[grupo]), int(m[grupo + 1] if m[grupo + 1] is not None else 1)
                    alvo += range(ini, ini + n)
                if alvo:
                    tocadas |= _tocadas(_git(repo, "show", f"{commit}:{rel}"), alvo)
        except (SyntaxError, ValueError, Erro):
            motivos.append(f"{rel} (não deu para ler com segurança)")
            continue
        ruins = sorted(t for t in tocadas if any(fnmatch.fnmatch(t, g) for g in nomes))
        if ruins:
            motivos.append(f"{rel} ({', '.join(ruins)})")
    return motivos


def origem(db, repo, de, para):
    """(chaves das tarefas que geraram os commits, commits sem tarefa testada e aprovada na auditoria)."""
    chaves, sem = [], []
    for sha in _git(repo, "rev-list", "--reverse", f"{de}..{para}").split():
        t = db.one("SELECT t.id, t.key FROM evidence e JOIN tasks t ON t.id=e.task_id WHERE e.kind='commit' AND t.state='done' "
                   "AND e.content LIKE ? ORDER BY e.id DESC LIMIT 1", (f"sha={sha} publicação=True%",))
        ok = t and (db.one("SELECT verdict FROM audits WHERE task_id=? ORDER BY id DESC LIMIT 1", (t["id"],)) or {}).get("verdict") == "aprovado" \
            and db.one("SELECT id FROM evidence WHERE task_id=? AND kind='testes' LIMIT 1", (t["id"],))
        if ok:
            chaves.append(t["key"])
        else:
            sem.append(sha)
    return list(dict.fromkeys(chaves)), sem


def anotar(estado, texto, tipo="feito"):
    """Uma linha no diário do motor (state/diario.jsonl). Diário com problema não desfaz publicação."""
    try:
        with open(os.path.join(estado, "diario.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": int(time.time()), "tipo": tipo, "origem": "motor", "texto": security.redact(texto)[:1500]},
                                ensure_ascii=False) + "\n")
    except OSError:
        pass


def _comando(modelo, **kw):
    for k, v in {"py": sys.executable, **kw}.items():
        modelo = modelo.replace("{" + k + "}", v)
    return modelo


class _Clone:
    """Cópia presa no commit exato: um commit novo do motor no meio do caminho não muda o que é testado nem o que sai."""
    def __init__(self, repo, sha):
        self.path = temporarios.nova("publicar-")
        try:
            _git(repo, "clone", "-q", "--shared", "--no-checkout", os.path.abspath(repo), self.path)
            _git(self.path, "checkout", "-q", "--detach", sha)
        except BaseException:
            self.apagar()
            raise

    def apagar(self):
        temporarios.apagar(self.path)


def passo(eng):
    """Chamado pelo motor entre tarefas. 'publicada' | None (nada a fazer agora)."""
    cfg = eng.cfg.get("publicacao")
    if not cfg or time.time() < getattr(eng, "_publica_depois", 0):
        return None
    try:
        r = _passo(eng, cfg)
    except (Erro, release.ReleaseError, OSError, subprocess.SubprocessError) as e:
        eng.db.event("publicacao_erro", None, motivo=f"{type(e).__name__}: {str(e)[:200]}")
        eng._publica_depois = time.time() + 600
        return None
    if r is None:
        eng._publica_depois = time.time() + cfg.get("cada", 0)      # parado, o motor passa aqui a cada 5 s
    return r


def _passo(eng, cfg):
    db, repo, estado = eng.db, eng.workdir, cfg["estado"]
    curto = release.current(estado)[0]
    pol = politica(cfg["politica"])
    if not curto or not pol or pol.get("ligado") is not True:
        return None
    if not _git(repo, "rev-parse", "--verify", "-q", "refs/heads/" + eng.cfg["branch"], ok=(0, 1)).strip():
        return None
    topo = _git(repo, "rev-parse", "refs/heads/" + eng.cfg["branch"]).strip()
    atual = _git(repo, "rev-parse", "--verify", curto + "^{commit}").strip()
    pedido = json.loads(db.get_ctl("pub:pedido") or "{}")
    sha, liberado = topo, False
    if pedido:
        ap = db.one("SELECT state FROM approvals WHERE id=?", (pedido["id"],))
        estado_ap = (ap or {}).get("state", "")
        if estado_ap == "pending":
            if _git(repo, "rev-list", "-n1", f"{atual}..{pedido['sha']}").strip():
                return None                                  # um pedido por vez; o motor segue com as outras tarefas
            _encerrar(db, pedido["id"])                  # ele já publicou pelo painel: a pergunta perdeu o sentido
            pedido = {}
        if estado_ap.startswith("approved:") and "automatico" not in estado_ap:
            sha, liberado = pedido["sha"], True          # exatamente o que o Lucas viu, não o que entrou depois
    if sha == atual or _git(repo, "rev-list", "-n1", f"{sha}..{atual}").strip():      # já em uso, ou a versão em uso tem coisa a mais
        if liberado:
            db.set_ctl("pub:pedido", "{}")
        if _git(repo, "rev-list", "-n1", f"{atual}..{sha}").strip():      # histórias diferentes: ninguém sabe o que se perderia
            issues.open_issue(db, "PENDENCIA", f"Publicação automática parada: a versão em uso ({curto[:7]}) não faz parte da história de "
                              f"{eng.cfg['branch']} ({sha[:7]})", "alta", owner="lucas", fingerprint=f"publicacao-historia-{sha[:12]}")
        return None
    if release.is_bad(estado, sha[:12]) or db.get_ctl("pub:falhou") == sha:
        return None
    chaves, sem = origem(db, repo, atual, sha)
    motivos = sensiveis(repo, atual, sha, pol) + ([f"{len(sem)} mudança(s) feita(s) fora do motor ({sem[0][:7]})"] if sem else [])
    if motivos and not liberado:
        # Ordem do Lucas (17/12): o motor nunca espera por ele. Sai sozinho só o que vem ANTES do primeiro commit sensível; o
        # sensível e o que veio depois ficam de fora, anotados no relatório (diário), sem pedido no painel. Ele ainda pode
        # publicar tudo com o botão do painel.
        sha, chaves, fora = _ate_onde_da(db, repo, atual, sha, pol)
        marca = hashlib.sha256(json.dumps(fora).encode()).hexdigest()
        if fora and db.get_ctl("pub:fora") != marca:
            db.set_ctl("pub:fora", marca)
            anotar(estado, "Ficou de fora da publicação automática (mexe em coisa sensível ou foi feito fora do motor), sem pedir nada: "
                           f"{'; '.join(fora)[:600]}. Quem quiser publicar tudo usa o botão do painel.", "feito")
        if not sha:
            return None
    if not liberado and not _hora_do_lote(db, pol):
        return None
    if db.get_ctl("pub:testada") != sha:
        r = _testar(eng, repo, sha, pol)
        if r is None:
            return None                                  # pausa/emergência no meio: recomeça depois da liberação
        if r:
            db.set_ctl("pub:falhou", sha)
            issues.open_issue(db, "ERRO", f"A versão {sha[:7]} não foi publicada: os testes falharam no conjunto. Final: {r[-400:]}", "alta",
                              owner="motor", fingerprint=f"publicacao-testes-{sha[:12]}")
            anotar(estado, f"Versão {sha[:7]} não publicada: os testes falharam no conjunto.", "falta")
            return None
        db.set_ctl("pub:testada", sha)
    if eng.halted() or release.current(estado)[0] != curto:
        return None
    arquivos = [a for a in _git(repo, "diff", "--no-renames", "--name-only", atual, sha).splitlines() if a]
    dados = {"sha": sha[:12], "de": curto, "tarefas": chaves, "arquivos": arquivos[:40], "aprovado_por_lucas": liberado,
             "fumaca": pol["fumaca"], "tempo": pol.get("tempo_fumaca", 150)}
    copia = _Clone(repo, sha)
    try:
        # a marca vem ANTES da troca: o guarda nunca vê a versão nova sem saber que precisa conferi-la
        release._write(estado, MARCA, json.dumps(dados, ensure_ascii=False))
        try:
            release.create(copia.path, estado)
        except BaseException:
            release._write(estado, MARCA, "{}")
            raise
    finally:
        copia.apagar()
    db.set_ctl("pub:ultima", str(time.time())); db.set_ctl("pub:pedido", "{}")
    db.event("publicacao", None, **{k: dados[k] for k in ("sha", "de", "tarefas", "arquivos", "aprovado_por_lucas")})
    anotar(estado, f"Publiquei a versão {sha[:7]} ({'com o sim do Lucas' if liberado else 'sozinho'}). Tarefas: {', '.join(chaves) or 'nenhuma'}. "
                   f"Arquivos: {', '.join(arquivos[:10])}. Falta a conferência do guarda.")
    return "publicada"


def _ate_onde_da(db, repo, atual, topo, pol):
    """(maior commit que sai sozinho, tarefas dele, motivos de ter ficado de fora). Commit '' = nenhum.
    Só vale o que vem antes do primeiro sensível: a versão publicada é sempre uma história inteira, nunca com buraco."""
    commits = _git(repo, "rev-list", "--reverse", "--first-parent", f"{atual}..{topo}").split()

    def limpo(c):
        chaves, sem = origem(db, repo, atual, c)
        m = sensiveis(repo, atual, c, pol) + ([f"{len(sem)} mudança(s) feita(s) fora do motor ({sem[0][:7]})"] if sem else [])
        return chaves, m

    ate, lo, hi = 0, 1, len(commits)
    while lo <= hi:                                       # os motivos só crescem com a história: busca binária
        meio = (lo + hi) // 2
        if limpo(commits[meio - 1])[1]:
            hi = meio - 1
        else:
            ate, lo = meio, meio + 1
    fora = limpo(topo)[1] if ate < len(commits) else []
    if ate < len(commits):
        fora = fora or limpo(commits[ate])[1]
    if not ate:
        return "", [], fora
    return commits[ate - 1], limpo(commits[ate - 1])[0], fora


def _encerrar(db, aid):
    """Fecha um pedido que perdeu o sentido. Não é aprovação: não libera nada."""
    if not db.cas("UPDATE approvals SET state='encerrado:versao-ja-em-uso' WHERE id=? AND state='pending'", (aid,)):
        return
    db.set_ctl("pub:pedido", "{}")
    ap = db.one("SELECT kind,descr FROM approvals WHERE id=?", (aid,))
    ev = issues.add_evidence(db, "pedido_encerrado", f"pedido#{aid}: a versão já está em uso")
    for i in db.rows("SELECT id FROM issues WHERE fingerprint=? AND state<>'resolved'", (f"human-{ap['kind']}-{ap['descr']}"[:200],)):
        issues.resolve(db, i["id"], ev)


def _hora_do_lote(db, pol):
    """A suíte inteira demora: publica quando não há tarefa para fazer, ou a cada `intervalo_horas` com a fila cheia."""
    trabalho = db.one("SELECT t.id FROM tasks t JOIN missions m ON m.id=t.mission_id WHERE m.state='active' "
                      "AND t.state IN ('ready','running') LIMIT 1")
    return not trabalho or time.time() - float(db.get_ctl("pub:ultima") or 0) >= float(pol.get("intervalo_horas", 6)) * 3600


def _testar(eng, repo, sha, pol):
    """'' = tudo passou; texto = final da falha; None = interrompido por pausa/emergência."""
    copia, tmp = _Clone(repo, sha), temporarios.nova("motor-tmp-")
    try:
        with eng._alive():
            for modelo in pol["testes"]:
                r = run_monitored(_comando(modelo), copia.path, security.clean_env({"TEMP": tmp, "TMP": tmp}), None, pol.get("tempo_testes", 2700), None,
                                  eng._halt_signal, shell=True, log=eng.cfg.get("test_log"))
                if not r.ok:
                    return None if eng.halted() else (security.redact(r.output).strip() or r.killed or "sem saída")
    finally:
        copia.apagar(); temporarios.apagar(tmp)
    return ""


# ---------------------------------------------------------------- lado do guarda (motor desligado, entre uma versão e outra)
def pendente(estado, curto):
    """Os dados da publicação que ainda falta conferir para esta versão, ou None."""
    try:
        with open(os.path.join(estado, "releases", MARCA), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if d.get("sha") == curto and not d.get("conferida") else None
    except (OSError, ValueError, AttributeError):
        return None


def conferir(estado, caminho, dados, db_path, workdir):
    """Conferência rápida rodando o código da versão nova. '' = passou; texto = motivo da falha."""
    env = {**os.environ, "PYTHONPATH": caminho, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "MOTOR_DB": db_path}
    fim = time.time() + float(dados.get("tempo") or 150)
    for modelo in dados.get("fumaca") or ["exit 1"]:     # sem conferência definida não há como aprovar
        try:
            r = subprocess.run(_comando(modelo, db=db_path, workdir=workdir), cwd=caminho, env=env, shell=True, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=max(1, fim - time.time()),
                               creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return "a conferência demorou demais"
        except OSError as e:
            return f"a conferência não rodou ({type(e).__name__})"
        if r.returncode != 0:
            return security.redact((r.stdout + r.stderr).strip())[-300:] or f"código {r.returncode}"
    return ""


def registrar(estado, dados, motivo, db):
    """Grava o resultado da conferência: marca, evento, diário e, se voltou, o aviso ao Lucas."""
    try:
        release._write(estado, MARCA, json.dumps({**dados, "conferida": time.time(), "ok": not motivo}, ensure_ascii=False))
    except OSError:
        pass
    v, de = str(dados["sha"])[:7], str(dados.get("de"))[:7]
    anotar(estado, f"A versão {v} passou na conferência e está em uso." if not motivo else
           f"A versão {v} falhou na conferência e o motor voltou sozinho para a {de}. Motivo: {motivo}", "feito" if not motivo else "falta")
    if db is None:
        return
    db.event("publicacao_conferida", None, sha=dados["sha"], de=dados.get("de"), ok=not motivo, motivo=motivo)
    if motivo:
        issues.open_issue(db, "ERRO", f"A versão {v} (tarefas: {', '.join(dados.get('tarefas') or []) or 'nenhuma'}) falhou na conferência; "
                          f"o motor voltou sozinho para a {de}. Motivo: {motivo}", "alta", owner="lucas", fingerprint=f"publicacao-volta-{dados['sha']}")
