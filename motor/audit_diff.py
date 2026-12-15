"""Diff da tarefa para auditor so-texto (sem acesso a arquivos, ex.: DeepSeek).
Falha FECHADA: sem o diff completo e limpo, devolve (None, motivo) e o auditor nao e chamado (auditoria inconclusiva)."""
from __future__ import annotations
import difflib, os, subprocess

from . import security


def _head_text(workdir, rel):
    """Conteudo gravado (HEAD) do arquivo; '' se o arquivo e novo. None = nao foi possivel ler."""
    try:
        r = subprocess.run(["git", "-C", workdir, "show", f"HEAD:./{rel}"], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        ls = subprocess.run(["git", "-C", workdir, "ls-tree", "HEAD", "--", rel], capture_output=True, text=True,
                            timeout=60, stdin=subprocess.DEVNULL)
        return "" if ls.returncode == 0 and not ls.stdout.strip() else None
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def build(workdir, view, files, limit):
    """Diff unificado HEAD -> copia de auditoria (`view`) dos arquivos desta tarefa."""
    if not files:
        return None, "tarefa sem arquivos registrados"
    parts = []
    for rel in sorted(files):
        old = _head_text(workdir, rel)
        if old is None:
            return None, f"nao foi possivel ler a versao gravada de {rel}"
        p = os.path.join(view, rel)
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", newline="") as fh:
                    new = fh.read()
            except (OSError, UnicodeDecodeError):
                return None, f"arquivo {rel} ilegivel como texto"
        else:
            new = ""
        old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
        if old == new:
            continue
        parts.append("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                                  f"a/{rel}", f"b/{rel}" if new or os.path.isfile(p) else "/dev/null")))
    diff = "\n".join(parts)
    if not diff.strip():
        return None, "diff vazio"
    if len(diff) > limit:
        return None, f"diff de {len(diff)} caracteres passa do limite {limit}"
    if security.scan_text(diff):
        return None, "diff contem padrao de segredo; nao enviado a servico externo"
    return diff, ""
