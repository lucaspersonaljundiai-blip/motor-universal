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
    git(repo, "add", *(paths or ["-A"]))
    staged = git(repo, "diff", "--cached", "--name-only").splitlines()
    if not staged:
        return git(repo, "rev-parse", "HEAD") if has_commits(repo) else None
    import os
    hits = security.scan_tree(repo, only=[os.path.join(repo, p) for p in staged if os.path.isfile(os.path.join(repo, p))])
    if hits:
        git(repo, "reset", "-q", check=False)
        raise VcsError(f"segredo detectado em {sorted({h[0] for h in hits})}; commit abortado")
    git(repo, "-c", "user.name=motor-universal", "-c", "user.email=motor@localhost", "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def has_commits(repo):
    return subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True).returncode == 0


def push_and_confirm(repo, remote="origin"):
    """Retorna (ok, detalhe). ok só se o hash remoto da branch == HEAD local."""
    if not git(repo, "remote", check=False):
        return False, "sem remoto configurado"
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
