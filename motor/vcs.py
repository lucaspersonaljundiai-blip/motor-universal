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


import re as _re
# Nomes de arquivos de DADOS sensíveis (código como credentials.py não entra: o conteúdo dele já é varrido por padrões)
SENSITIVE_NAME = _re.compile(r"^(\.env(\..*)?|id_(rsa|dsa|ecdsa|ed25519).*|.*\.(pem|pfx|p12|key|jks|keystore)|\.(netrc|npmrc|pypirc)|credentials(\.(json|txt|ya?ml|xml|ini|toml|csv|cfg))?)$", _re.I)


def scan_pending(repo, remote="origin"):
    """Varre TUDO o que seria publicado (linhas adicionadas desde a ref remota; branch nova = tudo).
    Retorna [(arquivo, tipo)] — nunca o valor."""
    b = branch(repo)
    ref = f"{remote}/{b}"
    if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", ref], capture_output=True).returncode == 0:
        base = ref
    else:                                   # branch nova: tudo é "pendente"; árvore vazia calculada pelo próprio git
        base = subprocess.run(["git", "-C", repo, "hash-object", "-t", "tree", "--stdin"], input="", capture_output=True,
                              text=True).stdout.strip()
    # FALHA FECHADA: qualquer erro na varredura levanta VcsError e aborta a publicação (nunca "limpo por engano")
    diff = git(repo, "diff", base, "HEAD", "--unified=0", "--no-color", "--no-ext-diff")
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


def push_and_confirm(repo, remote="origin"):
    """Retorna (ok, detalhe). ok só se o hash remoto da branch == HEAD local. Varre segredos antes de publicar."""
    if not git(repo, "remote", check=False):
        return False, "sem remoto configurado"
    try:
        hits = scan_pending(repo, remote)
    except (VcsError, subprocess.TimeoutExpired) as e:
        return False, f"varredura de segredos falhou ({e}); push abortado por segurança"
    if hits:
        return False, f"segredo detectado no que seria publicado: {[h[0] + ':' + h[1] for h in hits]}; push abortado"
    b = branch(repo)
    try:
        git(repo, "push", "-u", remote, b)
        local = git(repo, "rev-parse", "HEAD")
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
