"""Adaptadores de IA. Cada um declara capacidades, ferramentas, permissões e limitações.
Nenhum provedor é obrigatório: o motor funciona com os que estiverem disponíveis."""
from __future__ import annotations
import json, os, shutil, subprocess, sys, threading, time, urllib.request, urllib.error
from dataclasses import dataclass, field

from . import credentials, security


@dataclass
class Result:
    ok: bool
    output: str = ""
    cost: float = 0.0
    seconds: float = 0.0
    killed: str = ""          # "", "timeout", "cancel", "stall"
    returncode: int | None = None


def kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def kill_pid_tree(pid):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            os.kill(pid, 9)
    except Exception:
        pass


def run_monitored(argv, cwd, env, stdin_text=None, timeout=600, on_activity=None, should_stop=None, shell=False, on_start=None):
    """Executa subprocesso emitindo sinais de atividade por linha de saída.
    should_stop() -> str|None permite ao watchdog abortar (stall/cancel)."""
    t0 = time.time()
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", shell=shell)
    except (OSError, ValueError) as e:
        return Result(False, f"falha ao iniciar: {e}", seconds=0, returncode=None)
    if on_start:
        on_start(proc.pid)
    chunks: list[str] = []

    def pump():
        for line in proc.stdout:
            chunks.append(line)
            if on_activity:
                on_activity("output", line)
    th = threading.Thread(target=pump, daemon=True); th.start()
    try:
        if stdin_text is not None:
            proc.stdin.write(stdin_text)
        proc.stdin.close()
    except OSError:
        pass
    killed = ""
    while proc.poll() is None:
        time.sleep(0.2)
        if time.time() - t0 > timeout:
            killed = "timeout"
        elif should_stop and (r := should_stop()):
            killed = r
        if killed:
            kill_tree(proc); break
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    th.join(timeout=5)
    out = "".join(chunks)
    return Result(proc.returncode == 0 and not killed, out, seconds=time.time() - t0, killed=killed, returncode=proc.returncode)


class Adapter:
    name = "base"
    capabilities: dict = {}

    def available(self) -> bool: raise NotImplementedError
    def can(self, cap: str) -> bool: return bool(self.capabilities.get(cap))
    def describe(self):
        return {"name": self.name, "available": self.available(), **self.capabilities}
    def run(self, prompt, cwd, env=None, timeout=900, on_activity=None, should_stop=None, on_start=None) -> Result:
        raise NotImplementedError


class CommandAdapter(Adapter):
    """Agente de linha de comando (Claude Code, Codex, ...). Prompt via stdin."""
    def __init__(self, name, argv, capabilities, vendor=""):
        self.name, self.argv, self.capabilities, self.vendor = name, list(argv), capabilities, vendor

    def available(self):
        return shutil.which(self.argv[0]) is not None

    def run(self, prompt, cwd, env=None, timeout=900, on_activity=None, should_stop=None, on_start=None):
        exe = shutil.which(self.argv[0]) or self.argv[0]     # resolve .cmd/.exe no Windows (npm instala shims .cmd)
        argv = [exe, *self.argv[1:]]
        return run_monitored(argv, cwd, env or security.clean_env(), prompt, timeout, on_activity, should_stop,
                             shell=exe.lower().endswith((".cmd", ".bat")), on_start=on_start)


class DeepSeekAdapter(Adapter):
    """API compatível com OpenAI. Só texto: pode auditar/planejar, NÃO edita arquivos."""
    name = "deepseek"
    capabilities = {"code": False, "audit": True, "plan": True, "tools": [], "permissions": ["rede:api.deepseek.com"],
                    "limits": "sem acesso a arquivos; exige credencial DEEPSEEK_API_KEY", "vendor": "deepseek"}

    def __init__(self, model="deepseek-chat", url="https://api.deepseek.com/chat/completions"):
        self.model, self.url = model, url

    def available(self):
        return credentials.has("DEEPSEEK_API_KEY")

    def run(self, prompt, cwd=None, env=None, timeout=300, on_activity=None, should_stop=None, on_start=None):
        key = credentials.get("DEEPSEEK_API_KEY")
        if not key:
            return Result(False, "credencial ausente")
        body = json.dumps({"model": self.model, "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(self.url, body, {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            text = data["choices"][0]["message"]["content"]
            if on_activity: on_activity("output")
            return Result(True, security.redact(text, [key]), seconds=time.time() - t0, returncode=0)
        except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as e:
            return Result(False, security.redact(f"falha de conexão/resposta: {type(e).__name__}", [key]), seconds=time.time() - t0)


def default_registry():
    """Perfis padrão. Flags dos CLIs devem ser conferidas na instalação real (ver config/adapters.json)."""
    code = {"code": True, "audit": True, "plan": True}
    return [
        CommandAdapter("claude-code", ["claude", "-p", "--permission-mode", "acceptEdits"],
                       {**code, "tools": ["editar", "shell", "git"], "permissions": ["workspace"], "limits": "login do CLI oficial", "vendor": "anthropic"}),
        CommandAdapter("codex", ["codex", "exec", "-"],
                       {**code, "tools": ["editar", "shell"], "permissions": ["workspace"], "limits": "login do CLI oficial", "vendor": "openai"}),
        DeepSeekAdapter(),
    ]


def load_registry(config_path=None):
    """config/adapters.json pode adicionar agentes futuros sem tocar no código:
    [{"name":"x","argv":["x","run"],"capabilities":{"code":true,"vendor":"x"},"enabled":true}]"""
    reg = {a.name: a for a in default_registry()}
    if config_path and os.path.exists(config_path):
        with open(config_path, encoding="utf-8") as fh:
            for e in json.load(fh):
                if not e.get("enabled", True):
                    reg.pop(e["name"], None); continue
                reg[e["name"]] = CommandAdapter(e["name"], e["argv"], e.get("capabilities", {}), e.get("vendor", ""))
    return reg
