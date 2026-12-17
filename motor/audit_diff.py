"""Diff da tarefa para auditor so-texto (sem acesso a arquivos, ex.: DeepSeek).
Falha FECHADA: sem o diff completo e limpo, devolve (None, motivo) e o auditor nao e chamado (auditoria inconclusiva)."""
from __future__ import annotations
import difflib, os, re, subprocess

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


SEM_MUDANCA = re.compile(r"^[\W_]*SEM MUDAN[CÇ]A NECESS[AÁ]RIA\b", re.I | re.M)
_CITADO = re.compile(r"(?<![\w/.\\-])([\w-]+(?:/[\w.-]+)*\.\w+)(?::(\d+)(?:-(\d+))?)?")
FOLGA = 15      # linhas a mais em volta do trecho citado


def sem_mudanca(view, resposta, limit):
    """Codigo atual que o executor aponta como prova de que nao ha nada a mudar, lido da copia de auditoria.
    Falha FECHADA: sem a declaracao explicita, sem arquivo citado legivel, grande demais ou com segredo -> (None, motivo)."""
    if not SEM_MUDANCA.search(resposta or ""):
        return None, "tarefa sem arquivos alterados e sem declaracao de que nada precisa mudar"
    raiz, trechos = os.path.realpath(view), {}
    for m in _CITADO.finditer(resposta):
        rel = m[1]
        p = os.path.realpath(os.path.join(raiz, rel))
        if not p.startswith(raiz + os.sep) or not os.path.isfile(p):
            continue
        a = int(m[2]) if m[2] else None
        trechos.setdefault(rel, []).append((a, int(m[3] or a)) if a else None)
    if not trechos:
        return None, "declaracao de que nada precisa mudar sem citar arquivo do projeto"
    parts = []
    for rel, faixas in sorted(trechos.items()):
        try:
            with open(os.path.join(raiz, rel), encoding="utf-8") as fh:
                linhas = fh.read().splitlines()
        except (OSError, UnicodeDecodeError):
            return None, f"arquivo citado {rel} ilegivel como texto"
        quais = range(1, len(linhas) + 1)
        if None not in faixas:
            quais = sorted({n for a, b in faixas for n in range(max(1, a - FOLGA), min(len(linhas), b + FOLGA) + 1)})
        if not quais:
            return None, f"linhas citadas de {rel} nao existem"
        parts.append(f"--- {rel} ({len(quais)} de {len(linhas)} linhas)\n" + "\n".join(f"{n}: {linhas[n - 1]}" for n in quais))
    texto = "\n\n".join(parts)
    if len(texto) > limit:
        return None, f"codigo citado de {len(texto)} caracteres passa do limite {limit}: cite so as linhas"
    if security.scan_text(texto) or security.scan_text(resposta):
        return None, "codigo citado contem padrao de segredo; nao enviado a servico externo"
    return texto, ""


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
