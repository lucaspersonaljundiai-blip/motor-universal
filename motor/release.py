"""Release congelada: cópia do commit (HEAD) em state/releases/<sha12>. O daemon em produção roda DESSA cópia, não da
árvore de trabalho: edições de desenvolvimento deixam de disparar a guarda de integridade (que protege contra adulteração),
e atualizar o motor passa a ser um ato explícito e rastreável (commit -> release -> guarda reinicia o daemon).
Só conteúdo COMMITADO (e portanto já varrido contra segredos) entra na release."""
from __future__ import annotations
import io, os, subprocess, zipfile


class ReleaseError(Exception):
    pass


def current_path(state_dir):
    return os.path.join(state_dir, "releases", "CURRENT")


def current(state_dir):
    """(sha12, caminho) da release atual, ou (None, None)."""
    try:
        short = open(current_path(state_dir), encoding="utf-8").read().strip()
    except OSError:
        return None, None
    path = os.path.join(state_dir, "releases", short)
    return (short, path) if short and os.path.isdir(path) else (None, None)


def create(repo, state_dir):
    r = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    if r.returncode != 0:
        raise ReleaseError("repositório sem commits")
    short = r.stdout.strip()[:12]
    dest = os.path.join(state_dir, "releases", short)
    if not os.path.isdir(dest):
        z = subprocess.run(["git", "-C", repo, "archive", "--format=zip", "HEAD"], capture_output=True)
        if z.returncode != 0:
            raise ReleaseError("git archive falhou")
        tmp = dest + ".tmp"
        os.makedirs(tmp, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(z.stdout)) as zf:
            for name in zf.namelist():
                target = os.path.abspath(os.path.join(tmp, name))
                if not (target + os.sep).startswith(os.path.abspath(tmp) + os.sep) and target != os.path.abspath(tmp):
                    raise ReleaseError(f"caminho inseguro no arquivo: {name}")      # zip-slip
            zf.extractall(tmp)
        os.replace(tmp, dest)
    os.makedirs(os.path.dirname(current_path(state_dir)), exist_ok=True)
    with open(current_path(state_dir), "w", encoding="utf-8") as fh:
        fh.write(short)
    return short, dest
