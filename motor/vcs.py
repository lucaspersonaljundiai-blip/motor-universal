"""Controlador de versões (git). Nunca reescreve histórico; nunca commita na branch principal;
varre segredos antes de commitar; só considera 'publicado' após conferir o hash remoto."""
from __future__ import annotations
import subprocess
from . import security

PROTECTED = ("main", "master")


class VcsError(Exception):
    pass


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    if check and r.returncode != 0:
        raise VcsError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def branch(repo):
    return git(repo, "symbolic-ref", "--short", "HEAD")   # funciona também sem commits


def ensure_work_branch(repo, name):
    if branch(repo) == name:
        return
    exists = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", name], capture_output=True).returncode == 0
    git(repo, "checkout", name) if exists else git(repo, "checkout", "-b", name)


def commit(repo, message, paths=None):
    if branch(repo) in PROTECTED:
        raise VcsError("commit direto na branch principal é proibido")
    if paths is None:
        git(repo, "add", "-A")
        staged = git(repo, "diff", "--cached", "--name-only").splitlines()
    elif paths:                     # lista vazia: a tarefa não mudou nada, não arrasta arquivo alheio
        git(repo, "add", "--", *paths)
        # só os arquivos da tarefa: o que mais estiver no índice fica lá, intocado e fora do commit
        staged = git(repo, "diff", "--cached", "--name-only", "--", *paths).splitlines()
    else:
        staged = []
    if not staged:
        return git(repo, "rev-parse", "HEAD") if has_commits(repo) else None
    import os
    hits = security.scan_tree(repo, only=[os.path.join(repo, p) for p in staged if os.path.isfile(os.path.join(repo, p))])
    if hits:
        git(repo, "reset", "-q", "--", *(staged if paths is not None else []), check=False)
        raise VcsError(f"segredo detectado em {sorted({h[0] for h in hits})}; commit abortado")
    only = ["--only", "--", *staged] if paths is not None else []
    git(repo, "-c", "user.name=motor-universal", "-c", "user.email=motor@localhost", "commit", "-q", "-m", message, *only)
    return git(repo, "rev-parse", "HEAD")


def has_commits(repo):
    return subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True).returncode == 0


def _git_env(repo, args, env=None, data=None):
    import os
    r = subprocess.run(["git", "-C", repo, *args], input=data, capture_output=True, timeout=120,
                       env={**os.environ, **(env or {})})
    if r.returncode != 0:
        raise VcsError(f"git {' '.join(args)}: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return r.stdout.decode("utf-8", "replace").strip()


def _blob_at(repo, rev, rel):
    r = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", f"{rev}:{rel}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def _rev(repo, rev):
    r = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _is_ancestor(repo, a, b):
    return subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", a, b], capture_output=True).returncode == 0


def remote_tip(repo, remote, b):
    """SHA publicado de refs/heads/<b> no remoto (traz o objeto localmente) ou None se a branch não existe lá."""
    if not remote or not git(repo, "remote", check=False):
        return None
    line = git(repo, "ls-remote", remote, f"refs/heads/{b}", check=False)
    if not line:
        return None
    tip = line.split()[0]
    git(repo, "fetch", "-q", remote, f"+refs/heads/{b}:refs/remotes/{remote}/{b}", check=False)
    if not _rev(repo, tip):
        raise VcsError(f"não foi possível obter o commit publicado {tip[:10]} de {remote}/{b}")
    return tip


def publish_parent(repo, remote, b, base=None):
    """Pai do commit aprovado: NUNCA o HEAD local arbitrário (pode conter commits alheios não publicados).
    - `base` = último commit aprovado pelo próprio motor nesta branch (cadeia só de commits do motor);
    - remoto = o que já está publicado (publicar por cima não leva nada novo além do commit da tarefa).
    Usa `base` se ele contém o publicado (só acrescenta commits do motor); senão o publicado; sem nenhum dos dois
    (primeira publicação da branch) a linha de base é a ponta atual da branch de trabalho."""
    tip = remote_tip(repo, remote, b)
    base = _rev(repo, base) if base else None
    if base and (tip is None or _is_ancestor(repo, tip, base)):
        return base
    if tip:
        return tip
    return _rev(repo, f"refs/heads/{b}")


def commit_approved(repo, message, expected, prior=None, remote=None, work_branch=None, base=None):
    """Commit do conteúdo APROVADO, conferido no que de fato vai para a árvore do commit.
    expected = {caminho: sha256 aprovado | None (arquivo removido)}. Cada arquivo é lido UMA vez; os bytes lidos são
    conferidos contra o aprovado e são exatamente esses bytes que viram blob. O commit é montado num índice temporário
    (a cópia de trabalho não é relida depois da conferência; o índice do usuário e outros arquivos staged ficam fora).
    O pai é escolhido por `publish_parent` (publicado no remoto / cadeia do motor), nunca o HEAD local: commits alheios
    feitos na branch local não entram na ancestralidade e portanto não são levados pelo push do SHA.
    Retorna (sha, divergentes): divergentes não vazio => nada foi commitado."""
    import hashlib, os, shutil, tempfile
    b = work_branch or branch(repo)
    if b in PROTECTED:
        raise VcsError("commit direto na branch principal é proibido")
    if branch(repo) != b:
        raise VcsError(f"branch atual ({branch(repo)}) difere da branch de trabalho {b}; commit abortado")
    entries, bad = [], []
    for rel in sorted(expected):
        rel_git = rel.replace("\\", "/")
        p = os.path.join(repo, rel)
        try:
            with open(p, "rb") as fh:
                data = fh.read()
        except FileNotFoundError:
            data = None
        except OSError as e:
            raise VcsError(f"leitura de {rel} falhou: {e}")
        got = hashlib.sha256(data).hexdigest() if data is not None else None
        if got != expected[rel]:
            bad.append(rel)
        else:
            entries.append((rel_git, data))
    if bad:
        return None, bad
    hits = sorted({rel for rel, data in entries if data is not None and security.scan_text(data.decode("utf-8", "replace"))})
    if hits:
        raise VcsError(f"segredo detectado em {hits}; commit abortado")
    head = _rev(repo, f"refs/heads/{b}")        # ponta local lida ANTES (para avanço atômico, se possível)
    parent = publish_parent(repo, remote, b, base)
    blobs = {rel: (_git_env(repo, ["hash-object", "-w", "--stdin"], data=data) if data is not None else None)
             for rel, data in entries}
    tmp = tempfile.mkdtemp(prefix="motor-idx-")
    env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
    try:
        _git_env(repo, ["read-tree", parent] if parent else ["read-tree", "--empty"], env)
        for rel, blob in blobs.items():
            if blob is None:
                _git_env(repo, ["update-index", "--force-remove", "--", rel], env)
                continue
            mode = "100644"
            if parent:
                ls = git(repo, "ls-tree", parent, "--", rel)
                if ls and ls.split()[0] in ("100644", "100755"):
                    mode = ls.split()[0]
            _git_env(repo, ["update-index", "--add", "--cacheinfo", f"{mode},{blob},{rel}"], env)
        tree = _git_env(repo, ["write-tree"], env)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if parent and tree == git(repo, "rev-parse", f"{parent}^{{tree}}"):
        sha = parent                        # nada a acrescentar ao publicado/aprovado (pai nunca é commit alheio)
    elif prior and _rev(repo, prior) and _rev(repo, f"{prior}^") == parent \
            and git(repo, "rev-parse", f"{prior}^{{tree}}") == tree:
        sha = _rev(repo, prior)             # já commitado antes (ex.: pausa entre commit e push): mesmo SHA
    else:
        ident = ["-c", "user.name=motor-universal", "-c", "user.email=motor@localhost"]
        sha = _git_env(repo, [*ident, "commit-tree", tree, *(["-p", parent] if parent else []), "-m", message])
    # o commit aprovado fica sempre referenciado (não é coletado pelo gc mesmo se a branch local divergir)
    git(repo, "update-ref", "-m", "motor: commit aprovado", f"refs/motor/approved/{b}", sha)
    # branch local: avança só se aponta para o pai (fast-forward, sem corrida); se recebeu commits alheios,
    # fica intocada (não se reescreve histórico) e o motor publica o SHA aprovado sem eles
    if sha != head and head == parent:
        git(repo, "update-ref", "-m", "motor: commit aprovado", f"refs/heads/{b}", sha, head or "")
        for rel, blob in blobs.items():    # índice real acompanha o commit só nos arquivos da tarefa
            if blob is None:
                git(repo, "update-index", "--force-remove", "--", rel, check=False)
            else:
                git(repo, "update-index", "--add", "--cacheinfo", f"{_mode_at(repo, sha, rel)},{blob},{rel}", check=False)
    return sha, []


def _mode_at(repo, rev, rel):
    ls = git(repo, "ls-tree", rev, "--", rel, check=False)
    return ls.split()[0] if ls else "100644"


import re as _re
# Nomes de arquivos de DADOS sensíveis (código como credentials.py não entra: o conteúdo dele já é varrido por padrões)
SENSITIVE_NAME = _re.compile(r"^(\.env(\..*)?|id_(rsa|dsa|ecdsa|ed25519).*|.*\.(pem|pfx|p12|key|jks|keystore)|\.(netrc|npmrc|pypirc)|credentials(\.(json|txt|ya?ml|xml|ini|toml|csv|cfg))?)$", _re.I)


def scan_pending(repo, remote="origin", rev="HEAD", work_branch=None):
    """Varre TUDO o que seria publicado (linhas adicionadas desde a ref remota até `rev`; branch nova = tudo).
    Retorna [(arquivo, tipo)] — nunca o valor."""
    b = work_branch or branch(repo)
    ref = f"{remote}/{b}"
    if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", ref], capture_output=True).returncode == 0:
        base = ref
    else:                                   # branch nova: tudo é "pendente"; árvore vazia calculada pelo próprio git
        base = subprocess.run(["git", "-C", repo, "hash-object", "-t", "tree", "--stdin"], input="", capture_output=True,
                              text=True).stdout.strip()
    # FALHA FECHADA: qualquer erro na varredura levanta VcsError e aborta a publicação (nunca "limpo por engano")
    diff = git(repo, "diff", base, rev, "--unified=0", "--no-color", "--no-ext-diff")
    hits, cur = [], "?"
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
            if SENSITIVE_NAME.match(cur.split("/")[-1]):
                hits.append((cur, "arquivo_sensivel"))
        elif line.startswith("+") and not line.startswith("+++"):
            for kind in security.scan_text(line[1:]):
                hits.append((cur, kind))
    return sorted(set(hits))


def install_hooks(repo, motor_root, py):
    """pre-commit e pre-push locais (não versionados) que chamam o scanner do motor: protegem também pushes manuais."""
    import os
    hd = os.path.join(repo, ".git", "hooks")
    os.makedirs(hd, exist_ok=True)
    root, exe = motor_root.replace(chr(92), "/"), py.replace(chr(92), "/")
    for name, flag in (("pre-commit", "--staged"), ("pre-push", "--pending")):
        with open(os.path.join(hd, name), "w", newline="\n") as fh:
            fh.write(f"#!/bin/sh\nPYTHONPATH='{root}' '{exe}' -m motor.cli scan {flag} || exit 1\n")
    return ["pre-commit", "pre-push"]


def push_and_confirm(repo, remote="origin", sha=None, work_branch=None):
    """Retorna (ok, detalhe). Publica exatamente `sha` (padrão: HEAD) em refs/heads/<work_branch> (padrão: branch
    atual, lida UMA vez) e só dá ok se o hash remoto for esse mesmo SHA. Commits posteriores na branch local (alheios)
    não são levados. Varre segredos antes de publicar."""
    if not git(repo, "remote", check=False):
        return False, "sem remoto configurado"
    try:
        b = work_branch or branch(repo)
        if b in PROTECTED:
            return False, "publicação direta na branch principal é proibida"
        local = git(repo, "rev-parse", "--verify", f"{sha or 'HEAD'}^{{commit}}")
        hits = scan_pending(repo, remote, local, work_branch=b)
    except (VcsError, subprocess.TimeoutExpired) as e:
        return False, f"varredura de segredos falhou ({e}); push abortado por segurança"
    if hits:
        return False, f"segredo detectado no que seria publicado: {[h[0] + ':' + h[1] for h in hits]}; push abortado"
    try:
        git(repo, "push", remote, f"{local}:refs/heads/{b}")
        git(repo, "fetch", "-q", remote, f"+refs/heads/{b}:refs/remotes/{remote}/{b}", check=False)
        git(repo, "branch", f"--set-upstream-to={remote}/{b}", b, check=False)
        remote_line = git(repo, "ls-remote", remote, f"refs/heads/{b}")
        rh = remote_line.split()[0] if remote_line else ""
    except (VcsError, subprocess.TimeoutExpired) as e:
        return False, f"falha de publicação: {e}"
    return (rh == local), f"local={local[:10]} remoto={rh[:10]}"


def tag_stable(repo, name, message):
    git(repo, "-c", "user.name=motor-universal", "-c", "user.email=motor@localhost", "tag", "-a", name, "-m", message)


def recover_version(repo, ref, new_branch):
    """Recuperação não destrutiva: cria branch a partir de uma tag/commit anterior."""
    git(repo, "checkout", "-b", new_branch, ref)
    return new_branch
