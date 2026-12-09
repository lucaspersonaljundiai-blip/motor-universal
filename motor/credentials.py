"""Central de credenciais. Ordem: variável de ambiente -> arquivo fora do repositório.
Nunca grava no repositório nem em logs. Valores só são entregues ao adaptador que os pede.
Limitação conhecida (registrada como LACUNA): arquivo não é criptografado em repouso no Windows (sem DPAPI)."""
from __future__ import annotations
import json, os, stat


def _store_path():
    base = os.environ.get("MOTOR_HOME") or os.path.join(os.path.expanduser("~"), ".motor-universal")
    return os.path.join(base, "credentials.json")


def get(name: str):
    v = os.environ.get(name)
    if v:
        return v
    p = _store_path()
    try:
        with open(p, "r", encoding="utf-8") as fh:
            return json.load(fh).get(name)
    except (OSError, ValueError):
        return None


def has(name: str) -> bool:
    return bool(get(name))


def put(name: str, value: str):
    p = _store_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        with open(p, "r", encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    d[name] = value
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(d, fh)
    try:
        os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def inside_repo(repo_root: str) -> bool:
    return os.path.abspath(_store_path()).startswith(os.path.abspath(repo_root))
