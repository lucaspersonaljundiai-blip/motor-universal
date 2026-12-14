"""Controlador de versões (git). Nunca reescreve histórico; nunca commita na branch principal;
varre segredos antes de commitar; só considera 'publicado' após conferir o hash remoto."""
from __future__ import annotations
import subprocess
from . import security

PROTECTED = ("main", "master")

import re as _re_url
# userinfo = tudo entre "esquema://" e o ÚLTIMO "@" antes da primeira "/" (a senha pode conter "@")
_URL_USERINFO = _re_url.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s]*@")


def redact_url(text):
    """Remove usuário/senha de qualquer URL no texto (mensagens de erro do git citam o endereço do remoto)."""
    return _URL_USERINFO.sub(r"\1***@", str(text or ""))


class VcsError(Exception):
    """Erro do controlador de versões. Sai SEMPRE limpo: os argumentos passam por `redact_url` na construção, então
    nenhuma mensagem (gravada em ocorrências, eventos ou impressa pelos hooks) carrega credenciais de URL do remoto."""

    def __init__(self, *args):
        super().__init__(*(redact_url(a) if isinstance(a, str) else a for a in args))


# Todo git deste módulo ignora refs/replace (`git replace` faria a varredura conferir um objeto substituto enquanto o
# push publica o original). A opção também é exportada pelo git aos processos filhos (hooks pre-commit/pre-push).
_GIT = ("git", "--no-replace-objects", "-C")


def git(repo, *args, check=True):
    try:
        r = subprocess.run([*_GIT, repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120)
    except subprocess.TimeoutExpired:   # a mensagem do TimeoutExpired cita o comando inteiro (com a URL do remoto)
        raise VcsError(f"{redact_url('git ' + ' '.join(args))}: tempo esgotado") from None
    if check and r.returncode != 0:
        raise VcsError(f"{redact_url('git ' + ' '.join(args))}: {redact_url(r.stderr.strip())[:300]}")
    return r.stdout.strip()


def branch(repo):
    return git(repo, "symbolic-ref", "--short", "HEAD")   # funciona também sem commits


def ensure_work_branch(repo, name):
    if branch(repo) == name:
        return
    exists = subprocess.run([*_GIT, repo,"rev-parse", "--verify", name], capture_output=True).returncode == 0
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
        staged = [n for n in _git_env(repo, ["diff", "--cached", "--name-only", "-z", "--no-renames", "--", *paths],
                                      strip=False).split("\0") if n]
    else:
        staged = []
    if not staged:
        return git(repo, "rev-parse", "HEAD") if has_commits(repo) else None
    # Monta a ÁRVORE exata do commit a partir de um retrato do índice (nunca relê a cópia de trabalho, ao contrário de
    # `git commit --only`), varre essa mesma árvore e grava exatamente ela: o conteúdo varrido é o conteúdo commitado.
    import os, shutil, tempfile
    head = _rev(repo, "HEAD")
    if paths is None:
        tree = _git_env(repo, ["write-tree"])           # retrato atômico do índice inteiro
    else:
        snap = _git_env(repo, ["ls-files", "-s", "-z", "--", *(f":(literal){n}" for n in staged)], strip=False)
        present = {e.partition("\t")[2] for e in snap.split("\0") if "\t" in e}
        tmp = tempfile.mkdtemp(prefix="motor-idx-")
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        try:
            _git_env(repo, ["read-tree", head] if head else ["read-tree", "--empty"], env)
            for n in staged:
                if n not in present:
                    _git_env(repo, ["update-index", "--force-remove", "--", n], env)
            if snap:
                _git_env(repo, ["update-index", "-z", "--index-info"], env,
                         data=(snap if snap.endswith("\0") else snap + "\0").encode("utf-8"))
            tree = _git_env(repo, ["write-tree"], env)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    base = f"{head}^{{tree}}" if head else _empty_tree(repo)
    hits = _scan_tree_change(repo, base, tree)
    if hits:
        git(repo, "reset", "-q", "--", *(staged if paths is not None else []), check=False)
        raise VcsError(f"segredo detectado em {sorted({h[0] for h in hits})}; commit abortado")
    if head and tree == git(repo, "rev-parse", f"{head}^{{tree}}"):
        return head
    ident = ["-c", "user.name=motor-universal", "-c", "user.email=motor@localhost"]
    sha = _git_env(repo, [*ident, "commit-tree", tree, *(["-p", head] if head else []), "-m", message])
    git(repo, "update-ref", "-m", f"commit: {message.splitlines()[0] if message else ''}", "HEAD", sha, head or "")
    return sha


def _empty_tree(repo):
    t = _git_env(repo, ["hash-object", "-t", "tree", "-w", "--stdin"], data=b"")
    if not t:
        raise VcsError("não foi possível calcular a árvore vazia; commit abortado")
    return t


def _scan_tree_change(repo, a, b):
    """Varre o conteúdo INTEIRO de cada blob criado/alterado de `a` para `b` (árvores/commits). FALHA FECHADA."""
    raw = _git_env(repo, ["diff", "--raw", "-z", "--no-abbrev", "--diff-filter=d", *_DIFF_OPTS, a, b], strip=False)
    parts, hits, i = raw.split("\0"), [], 0
    while i < len(parts):
        meta = parts[i]
        if not meta:
            i += 1
            continue
        if not meta.startswith(":") or i + 1 >= len(parts):
            raise VcsError("saída de diff inesperada; varredura abortada")
        name, fields = parts[i + 1], meta[1:].split()
        i += 2
        if len(fields) < 5:
            raise VcsError("saída de diff inesperada; varredura abortada")
        if fields[1] == "160000" or set(fields[3]) <= _ZERO:
            continue
        kinds = []
        for k in security.scan_text(_git_env(repo, ["cat-file", "blob", fields[3]])):
            if k not in kinds:
                kinds.append(k)
        hits += [(name, k) for k in kinds]
    return hits


def has_commits(repo):
    return subprocess.run([*_GIT, repo,"rev-parse", "HEAD"], capture_output=True).returncode == 0


def _git_env(repo, args, env=None, data=None, strip=True):
    """`strip=False` para saídas -z (listas de nomes): nomes de arquivo podem começar/terminar com espaço, e um
    `.strip()` alteraria o primeiro/último nome (o arquivo deixaria de ser encontrado e escaparia da varredura)."""
    import os
    try:
        r = subprocess.run([*_GIT, repo, *args], input=data, capture_output=True, timeout=120,
                           env={**os.environ, **(env or {}), "GIT_NO_REPLACE_OBJECTS": "1"})
    except subprocess.TimeoutExpired:   # a mensagem do TimeoutExpired cita o comando inteiro (com a URL do remoto)
        raise VcsError(f"{redact_url('git ' + ' '.join(args))}: tempo esgotado") from None
    if r.returncode != 0:
        raise VcsError(f"{redact_url('git ' + ' '.join(args))}: "
                       f"{redact_url(r.stderr.decode('utf-8', 'replace').strip())[:300]}")
    out = r.stdout.decode("utf-8", "replace")
    return out.strip() if strip else out


def _blob_at(repo, rev, rel):
    r = subprocess.run([*_GIT, repo,"rev-parse", "--verify", "-q", f"{rev}:{rel}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def _rev(repo, rev):
    r = subprocess.run([*_GIT, repo,"rev-parse", "--verify", "-q", f"{rev}^{{commit}}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _is_ancestor(repo, a, b):
    return subprocess.run([*_GIT, repo,"merge-base", "--is-ancestor", a, b], capture_output=True).returncode == 0


def push_target(repo, remote):
    """URL de DESTINO efetiva do push (pushurl/pushInsteadOf), não a URL de leitura: é para lá que o push vai.
    Nome de remoto -> `git remote get-url --push`; URL/caminho -> ele mesmo. Vários destinos ou indeterminado: None."""
    if not remote or remote.startswith("-"):
        return None
    if not _is_remote(repo, remote):
        return remote
    r = subprocess.run([*_GIT, repo,"remote", "get-url", "--push", "--all", remote], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    urls = [u.strip() for u in r.stdout.splitlines() if u.strip()] if r.returncode == 0 else []
    if len(urls) != 1 or urls[0].startswith("-"):
        return None
    return urls[0]


def remote_tip(repo, remote, b):
    """SHA publicado de refs/heads/<b> no DESTINO do push (traz o objeto localmente) ou None se a branch não existe
    lá. Consulta a URL de push efetiva: com pushurl diferente, a URL de leitura é outro repositório e poderia anunciar
    commits que o destino real ainda não tem (escondendo-os da varredura). Destino indeterminado: None (tudo pendente)."""
    if not remote or not git(repo, "remote", check=False):
        return None
    url = push_target(repo, remote)
    if not url:
        return None
    line = git(repo, "ls-remote", url, f"refs/heads/{b}", check=False)
    if not line:
        return None
    tip = line.split()[0]
    if not _rev(repo, tip):
        git(repo, "fetch", "-q", "--no-write-fetch-head", url, f"refs/heads/{b}", check=False)
        if not _rev(repo, tip):
            git(repo, "fetch", "-q", url, f"refs/heads/{b}", check=False)   # git antigo sem --no-write-fetch-head
    if not _rev(repo, tip):
        raise VcsError(f"não foi possível obter o commit publicado {tip[:10]} de {redact_url(remote)}/{b}")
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


def scan_index(repo, pathspecs=None):
    """Varre o conteúdo STAGED (blobs do índice), não a cópia de trabalho: é isso que o commit grava.
    `pathspecs` limita aos caminhos dados (relativos ao repo). Retorna [(arquivo, tipo)] — nunca o valor.
    FALHA FECHADA: erro do git levanta VcsError."""
    args = ["diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=d"]
    if pathspecs is not None:
        if not pathspecs:
            return []
        args += ["--", *pathspecs]
    names = [n for n in _git_env(repo, args, strip=False).split("\0") if n]
    if not names:
        return []
    listing = _git_env(repo, ["ls-files", "-s", "-z", "--", *(f":(literal){n}" for n in names)], strip=False)
    hits, seen = [], set()
    for entry in listing.split("\0"):
        if not entry:
            continue
        meta, sep, name = entry.partition("\t")
        fields = meta.split()
        if not sep or not name or len(fields) < 3:
            raise VcsError("saída de ls-files inesperada; varredura abortada")
        mode, blob = fields[0], fields[1]
        seen.add(name)
        if mode == "160000":                # submódulo: não há blob a varrer
            continue
        if set(blob) <= _ZERO:
            raise VcsError(f"entrada do índice sem blob ({name}); varredura abortada")
        data = _git_env(repo, ["cat-file", "blob", blob])
        kinds = []
        for k in security.scan_text(data):
            if k not in kinds:
                kinds.append(k)
        hits += [(name, k) for k in kinds]
    # FALHA FECHADA: todo arquivo staged precisa ter sido encontrado no índice e varrido; qualquer divergência entre
    # a lista do diff e a do ls-files (nome não casado, entrada faltando) aborta em vez de aprovar sem examinar
    missing = sorted(set(names) - seen)
    if missing:
        raise VcsError(f"{len(missing)} arquivo(s) staged não encontrado(s) no índice; varredura abortada")
    return hits


_DIFF_OPTS = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-relative", "--no-renames")


def _scan_range(repo, a, b, hits):
    """Varre cada arquivo criado/alterado de `a` para `b` pelo CONTEÚDO INTEIRO do blob em `b` (como scan_index),
    não só pelas linhas adicionadas do diff: um segredo que se completa juntando linhas antigas e novas (ex.: chave
    privada cujo cabeçalho já existia, atribuição partida entre linhas) só aparece no arquivo como um todo.
    Também acusa nomes sensíveis (inclui binários e vazios). Saída --raw -z com SHAs completos e opções fixadas na
    linha de comando: nomes não são citados e a configuração do repositório não altera a saída. FALHA FECHADA."""
    raw = _git_env(repo, ["diff", "--raw", "-z", "--no-abbrev", "--diff-filter=d", *_DIFF_OPTS, a, b], strip=False)
    parts = raw.split("\0")
    i = 0
    while i < len(parts):
        meta = parts[i]
        if not meta:
            i += 1
            continue
        if not meta.startswith(":") or i + 1 >= len(parts):
            raise VcsError("saída de diff inesperada; varredura abortada")
        name = parts[i + 1]
        i += 2
        fields = meta[1:].split()
        if len(fields) < 5:
            raise VcsError("saída de diff inesperada; varredura abortada")
        new_mode, new_blob = fields[1], fields[3]
        if SENSITIVE_NAME.match(name.split("/")[-1]):
            hits.append((name, "arquivo_sensivel"))
        if new_mode == "160000" or set(new_blob) <= _ZERO:   # submódulo / sem blob: nada a varrer
            continue
        for kind in security.scan_text(_git_env(repo, ["cat-file", "blob", new_blob])):
            hits.append((name, kind))


def scan_pending(repo, remote="origin", rev="HEAD", work_branch=None):
    """Varre TUDO o que seria publicado: cada commit ainda não publicado (desde a ref remota até `rev`; branch nova =
    toda a história), não só o diff líquido — segredo adicionado num commit intermediário e removido depois continua
    no histórico publicado. Também varre as mensagens desses commits. Retorna [(arquivo, tipo)] — nunca o valor."""
    b = work_branch or branch(repo)
    empty = subprocess.run([*_GIT, repo,"hash-object", "-t", "tree", "--stdin"], input="", capture_output=True,
                           text=True).stdout.strip()
    # base = o que o remoto TEM AGORA (ls-remote), nunca a ref de rastreamento local (pode estar desatualizada, ex.:
    # remoto reescrito/apagado). Sem resposta do remoto: tudo é tratado como pendente (falha fechada).
    tip = remote_tip(repo, remote, b)
    if tip:
        base = tip
        listing = git(repo, "rev-list", "--parents", rev, "--not", tip)
    else:                                   # branch nova: tudo é "pendente"; árvore vazia calculada pelo próprio git
        base = empty
        listing = git(repo, "rev-list", "--parents", rev)
    if not empty:
        raise VcsError("não foi possível calcular a árvore vazia; varredura abortada")
    # FALHA FECHADA: qualquer erro na varredura levanta VcsError e aborta a publicação (nunca "limpo por engano")
    hits = []
    _scan_range(repo, base, rev, hits)
    for row in listing.splitlines():
        c, *parents = row.split()
        _scan_range(repo, parents[0] if parents else empty, c, hits)
        for kind in security.scan_text(git(repo, "log", "-1", "--format=%B", c)):
            hits.append((f"<mensagem do commit {c[:10]}>", kind))
    return sorted(set(hits))


_ZERO = set("0")


def scan_push_refs(repo, lines, remote=None):
    """Varre o que o `git push` vai de fato enviar, a partir das linhas que o git entrega ao hook pre-push na entrada
    padrão ("<ref local> <sha local> <ref remota> <sha remoto>"), e não o HEAD/branch atual: `git push origin outra`
    ou `git push origin <sha>:refs/heads/x` publicam commits que a cópia de trabalho não mostra. Cada commit novo é
    varrido (conteúdo adicionado, nomes sensíveis e mensagem). Sem base conhecida, varre toda a história alcançável
    que o remoto ainda não tem. FALHA FECHADA: linha malformada ou erro do git levanta VcsError."""
    hits = []
    empty = subprocess.run([*_GIT, repo,"hash-object", "-t", "tree", "--stdin"], input="", capture_output=True,
                           text=True).stdout.strip()
    if not empty:
        raise VcsError("não foi possível calcular a árvore vazia; varredura abortada")
    published = None                                 # calculado sob demanda (só para refs novas no remoto)
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 4:
            raise VcsError("linha de push malformada; varredura abortada")
        _lref, lsha, _rref, rsha = parts
        if set(lsha) <= _ZERO:                       # remoção de ref remota: nada é enviado
            continue
        _scan_tag_chain(repo, lsha, hits)            # tag anotada: a mensagem da própria tag também é publicada
        local = _rev(repo, lsha)
        if not local:
            raise VcsError("commit a publicar não encontrado; varredura abortada")
        base = None if set(rsha) <= _ZERO else _rev(repo, rsha)
        if base:
            _scan_range(repo, base, local, hits)
            listing = git(repo, "rev-list", "--parents", local, "--not", base)
        else:
            # ref nova no remoto: exclui só o que o remoto TEM AGORA (ls-remote), nunca as refs remotas locais
            # (`--remotes=`), que podem estar desatualizadas e esconder commits não publicados
            if published is None:
                published = _published_commits(repo, remote)
            listing = git(repo, "rev-list", "--parents", local, *(["--not", *published] if published else []))
        for row in listing.splitlines():
            c, *parents = row.split()
            _scan_range(repo, parents[0] if parents else empty, c, hits)
            for kind in security.scan_text(git(repo, "log", "-1", "--format=%B", c)):
                hits.append((f"<mensagem do commit {c[:10]}>", kind))
    return sorted(set(hits))


def _scan_tag_chain(repo, sha, hits):
    """Varre o conteúdo de cada objeto tag (mensagem, nome, autor) da cadeia que começa em `sha` (tag de tag...).
    Commit/outro tipo: nada a fazer aqui. FALHA FECHADA: erro do git ou cadeia anômala levanta VcsError."""
    seen = set()
    while True:
        kind = _git_env(repo, ["cat-file", "-t", sha])
        if kind != "tag":
            return
        if sha in seen or len(seen) > 64:
            raise VcsError("cadeia de tags anômala; varredura abortada")
        seen.add(sha)
        body = _git_env(repo, ["cat-file", "tag", sha], strip=False)
        for k in security.scan_text(body):
            hits.append((f"<mensagem da tag {sha[:10]}>", k))
        target = next((ln[7:].strip() for ln in body.split("\n") if ln.startswith("object ")), None)
        if not target:
            raise VcsError("tag sem objeto alvo; varredura abortada")
        sha = target


def _is_remote(repo, name):
    return name in git(repo, "remote", check=False).split()


def _published_commits(repo, remote):
    """Commits que o remoto anuncia AGORA (ls-remote) e que existem localmente. Sem remoto ou sem resposta: [] —
    nada é excluído e toda a história alcançável é varrida (falha fechada). `remote` deve ser a URL de destino do
    push (o "$2" do pre-push); um nome de remoto é consultado pela URL de push efetiva (pushurl/insteadOf)."""
    remote = push_target(repo, remote)
    if not remote:
        return []                                   # vários destinos ou indeterminado: nada é excluído
    r = subprocess.run([*_GIT, repo,"ls-remote", remote], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120)
    if r.returncode != 0:
        return []
    out = []
    for row in r.stdout.splitlines():
        sha = row.split("\t")[0].strip()
        c = _rev(repo, sha) if sha and not set(sha) <= _ZERO else None
        if c and c not in out:
            out.append(c)
    return out


def install_hooks(repo, motor_root, py):
    """pre-commit e pre-push locais (não versionados) que chamam o scanner do motor: protegem também pushes manuais."""
    import os
    hd = os.path.join(repo, ".git", "hooks")
    os.makedirs(hd, exist_ok=True)
    root, exe = motor_root.replace(chr(92), "/"), py.replace(chr(92), "/")
    # pre-push recebe "$1"=nome do remoto e "$2"=URL de DESTINO efetiva (pushurl, se configurada). A consulta do que já
    # está publicado usa "$2": consultar pelo nome usaria a URL de leitura, que pode ser outro repositório.
    for name, flag in (("pre-commit", "--staged"), ("pre-push", "--pending \"$2\"")):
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
        target = push_target(repo, remote)
        if not target:
            return False, "destino de push indeterminado (vários pushurl ou nenhum); push abortado por segurança"
        local = git(repo, "rev-parse", "--verify", f"{sha or 'HEAD'}^{{commit}}")
        hits = scan_pending(repo, remote, local, work_branch=b)
    except (VcsError, subprocess.TimeoutExpired) as e:
        return False, f"varredura de segredos falhou ({redact_url(e)}); push abortado por segurança"
    if hits:
        return False, f"segredo detectado no que seria publicado: {[h[0] + ':' + h[1] for h in hits]}; push abortado"
    try:
        git(repo, "push", remote, f"{local}:refs/heads/{b}")
        git(repo, "fetch", "-q", remote, f"+refs/heads/{b}:refs/remotes/{remote}/{b}", check=False)
        git(repo, "branch", f"--set-upstream-to={remote}/{b}", b, check=False)
        remote_line = git(repo, "ls-remote", target, f"refs/heads/{b}")   # confere no destino real do push
        rh = remote_line.split()[0] if remote_line else ""
    except (VcsError, subprocess.TimeoutExpired) as e:
        return False, f"falha de publicação: {redact_url(e)}"
    return (rh == local), f"local={local[:10]} remoto={rh[:10]}"


def tag_stable(repo, name, message):
    git(repo, "-c", "user.name=motor-universal", "-c", "user.email=motor@localhost", "tag", "-a", name, "-m", message)


def recover_version(repo, ref, new_branch):
    """Recuperação não destrutiva: cria branch a partir de uma tag/commit anterior."""
    git(repo, "checkout", "-b", new_branch, ref)
    return new_branch
