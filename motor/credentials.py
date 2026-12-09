"""Central de credenciais. Ordem: variável de ambiente -> arquivo fora do repositório.
No Windows o valor é CRIPTOGRAFADO em repouso com DPAPI (escopo do usuário: só este usuário, nesta máquina, decifra).
Nunca grava no repositório nem em logs. Valores legados em texto puro continuam legíveis (e são migrados no próximo put)."""
from __future__ import annotations
import base64, ctypes, json, os, stat

IS_NT = os.name == "nt"
if IS_NT:
    from ctypes import wintypes as wt

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    _kern = ctypes.WinDLL("kernel32", use_last_error=True)
    _kern.LocalFree.argtypes = [ctypes.c_void_p]


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def protect(data: bytes) -> bytes:
    inb, _keep = _blob(data); out = _BLOB()
    if not _crypt.CryptProtectData(ctypes.byref(inb), "motor", None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI: falha ao proteger")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kern.LocalFree(out.pbData)


def unprotect(data: bytes):
    inb, _keep = _blob(data); out = _BLOB()
    if not _crypt.CryptUnprotectData(ctypes.byref(inb), None, None, None, None, 0, ctypes.byref(out)):
        return None                                   # adulterado ou de outro usuário/máquina
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kern.LocalFree(out.pbData)


def _store_path():
    base = os.environ.get("MOTOR_HOME") or os.path.join(os.path.expanduser("~"), ".motor-universal")
    return os.path.join(base, "credentials.json")


def _load():
    try:
        with open(_store_path(), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def get(name: str):
    v = os.environ.get(name)
    if v:
        return v
    raw = _load().get(name)
    if raw is None:
        return None
    if isinstance(raw, str) and raw.startswith("dpapi:"):
        if not IS_NT:
            return None
        try:
            dec = unprotect(base64.b64decode(raw[6:]))
        except ValueError:
            return None
        return dec.decode("utf-8") if dec is not None else None
    return raw                                         # legado em texto puro


def has(name: str) -> bool:
    return bool(get(name))


def put(name: str, value: str):
    p = _store_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    d = _load()
    d[name] = "dpapi:" + base64.b64encode(protect(value.encode("utf-8"))).decode() if IS_NT else value
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(d, fh)
    try:
        os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def inside_repo(repo_root: str) -> bool:
    return os.path.abspath(_store_path()).startswith(os.path.abspath(repo_root))
