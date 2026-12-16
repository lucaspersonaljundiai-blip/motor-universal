"""Release congelada: cópia do commit (HEAD) em state/releases/<sha12>. O daemon em produção roda DESSA cópia, não da
árvore de trabalho: edições de desenvolvimento deixam de disparar a guarda de integridade (que protege contra adulteração),
e atualizar o motor passa a ser um ato explícito e rastreável (commit -> release -> guarda reinicia o daemon).
Só conteúdo COMMITADO (e portanto já varrido contra segredos) entra na release."""
from __future__ import annotations
import hashlib, io, json, os, shutil, subprocess, tempfile, time, zipfile


class ReleaseError(Exception):
    pass


def current_path(state_dir):
    return os.path.join(state_dir, "releases", "CURRENT")


def current(state_dir):
    """(sha12, caminho) da release atual, ou (None, None)."""
    try:
        with open(current_path(state_dir), encoding="utf-8") as fh:
            short = fh.read().strip()
    except (OSError, ValueError):                  # ValueError cobre bytes não UTF-8
        return None, None
    if not short or short in (".", "..") or any(c in short for c in "/\\:\x00") or os.sep in short:
        return None, None                          # nome inválido (vazio/traversal): CURRENT não aponta p/ release
    path = os.path.join(state_dir, "releases", short)
    return (short, path) if os.path.isdir(path) else (None, None)


def had_release(state_dir):
    """True se alguma release já foi promovida aqui: sem CURRENT, isso é perda do controle, não modo árvore (OC38)."""
    base = os.path.join(state_dir, "releases")
    return any(os.path.lexists(os.path.join(base, n)) for n in ("PROMOVIDA", "PREVIOUS", "BAD"))


def _files(root):
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d != "__pycache__"]
        for f in fn:
            if f != "MANIFEST.json" and not f.endswith(".pyc"):
                yield os.path.relpath(os.path.join(dp, f), root).replace(os.sep, "/")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def build_manifest(root):
    return {f: _sha(os.path.join(root, f)) for f in sorted(_files(root))}


def _seal_path(state_dir, short):
    return os.path.join(state_dir, "releases", short + ".seal")


def verify(state_dir, short):
    """Violações (lista) da release: arquivo alterado/ausente/extra ou manifesto trocado. Vazia = íntegra.
    O selo (hash do manifesto) fica FORA da pasta da release, então reescrever só a pasta é detectado."""
    root = os.path.join(state_dir, "releases", short)
    try:
        man = json.load(open(os.path.join(root, "MANIFEST.json"), encoding="utf-8"))
        seal = open(_seal_path(state_dir, short), encoding="utf-8").read().strip()
    except (OSError, ValueError):
        return ["manifesto_ausente"]
    if not isinstance(man, dict):
        return ["manifesto_adulterado"]        # JSON válido mas com formato errado: reprova sem derrubar a guarda
    bad = []
    if hashlib.sha256(json.dumps(man, sort_keys=True).encode()).hexdigest() != seal:
        bad.append("manifesto_adulterado")
    now = set(_files(root))
    for f, h in man.items():
        if f not in now:
            bad.append("ausente:" + f)
        elif _sha(os.path.join(root, f)) != h:
            bad.append("alterado:" + f)
    bad += ["extra:" + f for f in sorted(now - set(man))]
    return bad


def _read(state_dir, name):
    try:
        with open(os.path.join(state_dir, "releases", name), encoding="utf-8") as fh:
            return fh.read().strip() or None
    except (OSError, ValueError):
        return None


def _write(state_dir, name, val):
    """Gravação atômica: escreve num temporário na mesma pasta e troca com os.replace. Se algo falhar, o
    arquivo anterior fica intacto, o temporário é removido e o erro é propagado."""
    base = os.path.join(state_dir, "releases")
    os.makedirs(base, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + name + ".", suffix=".tmp", dir=base)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(val)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, os.path.join(base, name))
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def is_bad(state_dir, short):
    """BAD ausente = nada marcado; BAD ilegível = falha fechada (qualquer release é considerada ruim)."""
    try:
        with open(os.path.join(state_dir, "releases", "BAD"), encoding="utf-8") as fh:
            marked = fh.read().strip()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return short in marked.split(",")


def rollback(state_dir, why=""):
    """Volta CURRENT para a release anterior ÍNTEGRA e marca a atual como ruim. Devolve (short, path) ou (None, None)."""
    cur = _read(state_dir, "CURRENT"); prev = _read(state_dir, "PREVIOUS")
    try:
        with open(os.path.join(state_dir, "releases", "BAD"), encoding="utf-8") as fh:
            bad_list = fh.read().strip() or None
    except FileNotFoundError:
        bad_list = None
    except (OSError, ValueError):                  # BAD existe mas é ilegível: preserva o histórico, sem rollback
        return None, None
    try:
        if cur:                                    # marca a release atual como ruim, mantendo as já marcadas
            _write(state_dir, "BAD", ",".join(filter(None, [bad_list, cur])))
        if not prev or verify(state_dir, prev):
            return None, None
        _write(state_dir, "CURRENT", prev); _write(state_dir, "PREVIOUS", "")
    except OSError:                                # arquivo de controle não gravável: sem rollback, sem exceção
        return None, None
    return current(state_dir)


def list_releases(state_dir):
    """Releases em <state_dir>/releases (só pastas de sha12), ordenadas por sha, com flags current/previous/bad/ok."""
    base = os.path.join(state_dir, "releases")
    try:
        names = os.listdir(base)
    except OSError:
        return []
    cur, prev = _read(state_dir, "CURRENT"), _read(state_dir, "PREVIOUS")
    out = []
    for n in sorted(names):
        if len(n) != 12 or any(c not in "0123456789abcdef" for c in n) or not os.path.isdir(os.path.join(base, n)):
            continue
        out.append({"sha": n, "current": n == cur, "previous": n == prev,
                    "bad": is_bad(state_dir, n), "ok": not verify(state_dir, n)})
    return out


def create(repo, state_dir):
    r = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    if r.returncode != 0:
        raise ReleaseError("repositório sem commits")
    short = r.stdout.strip()[:12]
    dest = os.path.join(state_dir, "releases", short)
    if os.path.isdir(dest) and not os.path.lexists(_seal_path(state_dir, short)):
        # OC38: pasta sem selo (queda no meio da criação) não é confiável: sai do caminho e é refeita do commit
        try:
            os.replace(dest, f"{dest}.semselo-{time.time_ns()}")
        except OSError as e:
            raise ReleaseError(f"release {short} sem selo e em uso: {e}")
    if not os.path.isdir(dest):
        z = subprocess.run(["git", "-C", repo, "archive", "--format=zip", "HEAD"], capture_output=True)
        if z.returncode != 0:
            raise ReleaseError("git archive falhou")
        tmp = dest + ".tmp"
        if os.path.lexists(tmp):
            shutil.rmtree(tmp)                        # sobra de uma criação interrompida: não entra no manifesto
        os.makedirs(tmp)
        with zipfile.ZipFile(io.BytesIO(z.stdout)) as zf:
            for name in zf.namelist():
                target = os.path.abspath(os.path.join(tmp, name))
                if not (target + os.sep).startswith(os.path.abspath(tmp) + os.sep) and target != os.path.abspath(tmp):
                    raise ReleaseError(f"caminho inseguro no arquivo: {name}")      # zip-slip
            zf.extractall(tmp)
        man = build_manifest(tmp)
        with open(os.path.join(tmp, "MANIFEST.json"), "w", encoding="utf-8") as fh:
            json.dump(man, fh, sort_keys=True)
        # OC38: selo ANTES de mover a pasta; uma queda entre os dois deixa só um selo sem pasta, que é refeito
        _write(state_dir, short + ".seal", hashlib.sha256(json.dumps(man, sort_keys=True).encode()).hexdigest())
        os.replace(tmp, dest)
    bad = verify(state_dir, short)
    if bad:                                           # nunca promove release que não passa na validação
        raise ReleaseError(f"release {short} reprovada na validacao: {bad[:3]}")
    old = _read(state_dir, "CURRENT")
    if old and old != short:
        _write(state_dir, "PREVIOUS", old)
    _write(state_dir, "CURRENT", short)
    _write(state_dir, "PROMOVIDA", "1")
    return short, dest
