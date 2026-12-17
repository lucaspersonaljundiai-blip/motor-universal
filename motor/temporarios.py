"""Pastas temporárias que o próprio motor cria: cada uma é anotada em REGISTRO e apagada no fim da tarefa. Se o motor morreu no
meio, a próxima passada apaga o que ele deixou. Só o que está anotado, dentro da pasta temporária e de dono morto é apagado."""
from __future__ import annotations
import json, os, shutil, stat, tempfile

REGISTRO = None         # pasta das anotações (state/temporarias); None = não anota (testes avulsos)


def _anotacao(pasta):
    return os.path.join(REGISTRO, os.path.basename(pasta) + ".json") if REGISTRO else None


def nova(prefixo):
    from . import sandbox
    pasta = tempfile.mkdtemp(prefix=prefixo)
    if REGISTRO:
        try:
            os.makedirs(REGISTRO, exist_ok=True)
            with open(_anotacao(pasta), "w", encoding="utf-8") as fh:
                json.dump({"pasta": pasta, "pid": os.getpid(), "nasceu": sandbox.proc_ctime(os.getpid())}, fh)
        except OSError:
            pass                # sem anotação a pasta ainda é apagada no fim da tarefa
    return pasta


def apagar(pasta):
    def solta(f, p, _):
        try:
            os.chmod(p, stat.S_IWRITE); f(p)
        except OSError:
            pass                # arquivo ainda em uso: a anotação fica e limpar() tenta depois
    shutil.rmtree(pasta, onerror=solta)
    if not os.path.lexists(pasta) and REGISTRO:
        try:
            os.remove(_anotacao(pasta))
        except OSError:
            pass


def meias_copias(projeto):
    """Depois de um desligamento: apaga do projeto as cópias que a entrega interrompida não chegou a pôr no lugar."""
    n = 0
    for pasta, dirs, arquivos in os.walk(projeto):
        dirs[:] = [d for d in dirs if d not in (".git", "state")]
        for a in arquivos:
            if a.startswith(".motor-sync-"):
                try:
                    os.remove(os.path.join(pasta, a)); n += 1
                except OSError:
                    pass
    return n


def limpar(minhas=False):
    """Apaga as anotadas cujo dono morreu (e, com `minhas`, as deste processo: só entre tarefas). Devolve quantas saíram."""
    from . import sandbox
    n = 0
    try:
        nomes = os.listdir(REGISTRO) if REGISTRO else []
    except OSError:
        return 0
    raiz = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    for nome in nomes:
        try:
            with open(os.path.join(REGISTRO, nome), encoding="utf-8") as fh:
                d = json.load(fh)
            pasta, pid = d["pasta"], int(d["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if nome != os.path.basename(pasta) + ".json" or os.path.islink(pasta) \
                or os.path.normcase(os.path.dirname(os.path.realpath(pasta))) != raiz:
            continue            # anotação que não descreve uma pasta temporária do motor: não mexe
        vivo = sandbox.proc_ctime(pid)
        if vivo is not None and vivo == d.get("nasceu") and not (minhas and pid == os.getpid()):
            continue            # ainda em uso, por este motor ou por outro
        apagar(pasta)
        n += not os.path.lexists(pasta)
    return n
