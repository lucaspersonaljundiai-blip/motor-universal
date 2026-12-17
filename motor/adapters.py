"""Adaptadores de IA. Cada um declara capacidades, ferramentas, permissões e limitações.
Nenhum provedor é obrigatório: o motor funciona com os que estiverem disponíveis."""
from __future__ import annotations
import json, os, shutil, subprocess, sys, threading, time, urllib.request, urllib.error, glob, re
from dataclasses import dataclass, field

from . import precos, sandbox, security
import tomllib


def _credentials():
    """Importa o cofre só quando necessário: cópias isoladas excluem arquivos *credentials* por desenho."""
    from . import credentials
    return credentials


@dataclass
class Result:
    ok: bool
    output: str = ""
    cost: float = 0.0
    seconds: float = 0.0
    killed: str = ""          # "", "timeout", "cancel", "stall"
    returncode: int | None = None
    stdout: str | None = None   # só a resposta final (stdout); output junta stdout e stderr (transcrição/avisos)


def kill_tree(proc):
    """Derruba a árvore; se o taskkill falhar (código != 0 ou exceção), tenta TerminateProcess/kill direto."""
    try:
        if os.name == "nt":
            r = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
            if r.returncode == 0:
                return
        proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _abort_unisolated(proc, job):
    """Processo criado suspenso que não pôde ser preso ao job: encerra-o (ainda sem ter executado nada) e confirma
    a morte. Retorna True se o encerramento foi confirmado."""
    if job is not None:
        job.terminate()
    dead = False
    for _ in range(5):
        try:
            proc.kill()                     # TerminateProcess: funciona com o processo suspenso
        except Exception:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            kill_tree(proc)
        if proc.poll() is not None:
            dead = True
            break
    if job is not None:
        job.close()
    for s in (proc.stdin, proc.stdout, proc.stderr):
        try:
            s.close()
        except Exception:
            pass
    return dead


def kill_pid_tree(pid):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            os.kill(pid, 9)
    except Exception:
        pass


ISOLATE = {"max_processes": 64, "max_memory_mb": 6144, "enabled": True}   # ajustável pelo motor (cfg)


class LiveLog:
    """Saída de um comando gravada enquanto ele roda, para o painel acompanhar. Sempre o texto inteiro já sem
    segredos (um segredo partido em duas linhas não escapa). Falha de gravação nunca derruba o comando."""

    def __init__(self, path, command):
        self.path, self.text, self.lock = path, f"$ {command}\n\n", threading.Lock()
        self.write("")

    def write(self, piece):
        with self.lock:
            self.text = (self.text + piece)[-60_000:]
            try:
                with open(self.path, "w", encoding="utf-8") as fh:
                    fh.write(security.redact(self.text))
            except OSError:
                pass


def run_monitored(argv, cwd, env, stdin_text=None, timeout=600, on_activity=None, should_stop=None, shell=False, on_start=None, log=None):
    """Executa subprocesso emitindo sinais de atividade por linha de saída.
    should_stop() -> str|None permite ao watchdog abortar (stall/cancel)."""
    t0 = time.time()
    job = sandbox.JobObject(ISOLATE["max_processes"], ISOLATE["max_memory_mb"]) if ISOLATE.get("enabled") else None
    isolate = job is not None and sandbox.IS_NT
    if isolate and not job.active:
        # sem limitador não há execução: o job é criado ANTES do processo
        return Result(False, "falha ao criar o limitador de processos (Job Object): execução abortada",
                      seconds=time.time() - t0, killed="isolation", returncode=None)
    try:
        # com isolamento, o processo nasce SUSPENSO: não executa nada antes de estar preso ao job
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", shell=shell,
                                creationflags=sandbox.CREATE_SUSPENDED if isolate else 0)
    except (OSError, ValueError) as e:
        if job is not None:
            job.close()
        return Result(False, f"falha ao iniciar: {e}", seconds=0, returncode=None)
    if isolate:
        try:
            assigned = bool(job.assign(proc))
        except Exception:
            assigned = False
        if not assigned or not sandbox.resume(proc):
            # executor e descendentes devem estar no job (kill-on-close, limite de processos e memória); sem isso não roda
            dead = _abort_unisolated(proc, job)
            what = "prender o executor ao" if not assigned else "retomar o executor no"
            msg = f"falha ao {what} limitador de processos (Job Object): execução abortada"
            if not dead:
                msg += "; ATENÇÃO: encerramento do processo não confirmado"
            return Result(False, msg, seconds=time.time() - t0, killed="isolation", returncode=proc.returncode)
    if on_start:
        on_start(proc.pid)
    chunks: list[str] = []
    final: list[str] = []
    ao_vivo = LiveLog(log, argv) if log else None

    def pump(stream, keep):
        for line in stream:
            chunks.append(line)
            if ao_vivo:
                ao_vivo.write(line)
            if keep is not None:
                keep.append(line)
            if on_activity:
                on_activity("output", line)
    ths = [threading.Thread(target=pump, args=a, daemon=True) for a in ((proc.stdout, final), (proc.stderr, None))]
    for th in ths:
        th.start()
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
            if job is not None:
                job.terminate()
            kill_tree(proc); break
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    for th in ths:
        th.join(timeout=5)
    if job is not None:
        job.close()                 # derruba qualquer processo em segundo plano que o executor tenha deixado
    out = "".join(chunks)
    return Result(proc.returncode == 0 and not killed, out, seconds=time.time() - t0, killed=killed, returncode=proc.returncode, stdout="".join(final))


_VERSIONED = re.compile(r"^(\d+(\.\d+)+|[0-9a-f]{8,})$")   # pasta de versão/hash que o app troca ao atualizar


def refreshed_path(exe):
    """Se o executável configurado sumiu porque o app se atualizou, devolve o mais novo no MESMO lugar: só as pastas de
    versão/hash podem mudar (mesmo programa, mesma instalação). Argumentos e permissões não mudam. None se não achar."""
    parts = os.path.normpath(exe).split(os.sep)
    if os.path.isfile(exe) or not any(_VERSIONED.match(p) for p in parts):
        return None
    pattern = os.sep.join("*" if _VERSIONED.match(p) else glob.escape(p) for p in parts)
    hits = [h for h in glob.glob(pattern)
            if all(_VERSIONED.match(n) for o, n in zip(parts, os.path.normpath(h).split(os.sep)) if o != n)]
    return max(hits, key=os.path.getmtime) if hits else None


def read_cost(res):
    """Saída `--output-format json` do Claude Code: extrai o custo informado pelo provedor e devolve só a resposta.
    Saída em outro formato fica como está (custo 0: desconhecido, nunca inventado). Na assinatura, o valor é a
    estimativa do próprio CLI, não uma cobrança."""
    try:
        data = json.loads((res.stdout or "").strip())
        if data.get("type") != "result":
            return res
        cost = float(data.get("total_cost_usd") or 0)
    except (ValueError, TypeError, AttributeError):
        return res
    answer = str(data.get("result") or "")
    res.output = res.output.replace(res.stdout, answer + "\n")
    res.stdout, res.cost = answer, cost if 0 <= cost < float("inf") else 0.0
    res.ok = res.ok and not data.get("is_error")
    return res


def read_codex(res, argv):
    """Saída `exec --json` da Codex (um evento por linha): soma o consumo informado e devolve a resposta final em stdout e o texto
    legível em output. Linha que não é evento fica como está. Na assinatura, o valor é o equivalente na API, não uma cobrança."""
    final, uso, linhas = "", {}, []
    for linha in res.output.splitlines():
        try:
            d = json.loads(linha)
        except ValueError:
            d = None
        if not isinstance(d, dict) or not isinstance(d.get("type"), str):
            linhas.append(linha)
            continue
        item = d.get("item") if isinstance(d.get("item"), dict) else {}
        if d["type"] == "item.completed":
            if item.get("type") == "agent_message":
                final = str(item.get("text") or "")
            linhas += [str(item[k]) for k in ("command", "text", "aggregated_output", "message") if item.get(k)]
        elif d["type"] == "turn.completed" and isinstance(d.get("usage"), dict):
            for k, v in d["usage"].items():
                uso[k] = uso.get(k, 0) + (v if isinstance(v, int) else 0)
        elif d["type"] in ("error", "turn.failed"):
            e = d.get("error")
            linhas.append("ERRO: " + str(d.get("message") or (e.get("message") if isinstance(e, dict) else e) or ""))
    modelo = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("-m", "--model")), None)
    res.output, res.stdout, res.cost = "\n".join(linhas) + "\n", final, precos.codex(uso, modelo)
    return res


def _program_name(path):
    name = os.path.basename(str(path).replace("\\", "/")).lower()
    stem, ext = os.path.splitext(name)
    return stem if ext in (".exe", ".cmd", ".bat", ".com", ".ps1") else name


def program_identity(argv):
    """Quem de fato roda: o programa (pelo nome e pelo destino de atalhos, não pela pasta, que muda nas atualizações).
    Lançadores (cmd, npx, python, node...) não são o agente: vale o programa/script que eles chamam."""
    found = shutil.which(argv[0]) or argv[0]
    names = {_program_name(found), _program_name(os.path.realpath(found))}
    python = any(re.fullmatch(r"py|pythonw?[\d.]*", n) for n in names)
    if not python and not names & {"cmd", "powershell", "pwsh", "bash", "sh", "node", "npx"}:
        return names
    with_value = {"-w", "-x", "-executionpolicy", "-r", "--require"} if python or "node" in names else {"-executionpolicy"}
    rest = iter(argv[1:])
    for arg in rest:
        low = arg.lower()
        if low in with_value:
            next(rest, None)
        elif not (arg.startswith("-") or (low in ("/c", "/k", "/d", "/s"))):
            if os.path.isfile(arg):
                return {os.path.normcase(os.path.realpath(arg))}
            return {_program_name(arg)}
    return names


_TROCA_CODEX = {"-s", "--sandbox"}
_SOLTA = {"--full-auto", "--yolo", "--dangerously-bypass-approvals-and-sandbox", "--dangerously-skip-permissions",
          "--allow-dangerously-skip-permissions"}
_LEITURA_CLAUDE = {"--permission-mode": "plan", "--allowedTools": "Read,Glob,Grep",
                   "--disallowedTools": "Bash,Edit,Write,NotebookEdit,WebFetch,WebSearch"}


def somente_leitura(argv):
    """Comando do auditor sem permissão de escrita, qualquer que seja a configuração: no Codex e no Claude o modo de leitura é
    imposto aqui. Outro programa fica como está (trabalha numa cópia que é descartada)."""
    quem = program_identity(argv)
    if not quem & {"codex", "claude"}:
        return list(argv)
    codex, out, i = "codex" in quem, [], 0
    while i < len(argv):
        a, nome = argv[i], argv[i].split("=", 1)[0]
        trocado = nome in (_TROCA_CODEX if codex else _LEITURA_CLAUDE)
        if a in _SOLTA or trocado:
            i += 1 if a in _SOLTA or "=" in a else 2
        elif codex and a in ("-c", "--config") and re.match(r"\s*(sandbox|approval)", (argv + [""])[i + 1]):
            i += 2
        else:
            out.append(a); i += 1
    if codex:
        n = out.index("exec") + 1 if "exec" in out else 1
        return out[:n] + ["-s", "read-only"] + out[n:]
    return out + [x for par in _LEITURA_CLAUDE.items() for x in par]


class Adapter:
    name = "base"
    capabilities: dict = {}

    def identity(self) -> set: return {self.name}
    def independent_of(self, other) -> bool:
        """Auditor independente: outro nome E outro agente por trás dele."""
        return self.name != other.name and not self.identity() & other.identity()
    def available(self) -> bool: raise NotImplementedError
    def can(self, cap: str) -> bool: return bool(self.capabilities.get(cap))
    def describe(self):
        d = {"name": self.name, "available": self.available(), **self.capabilities}
        if getattr(self, "notice", ""):
            d["aviso"] = self.notice
        return d
    def run(self, prompt, cwd, env=None, timeout=900, on_activity=None, should_stop=None, on_start=None, mode="exec") -> Result:
        raise NotImplementedError


class CommandAdapter(Adapter):
    """Agente de linha de comando (Claude Code, Codex, ...). Prompt via stdin."""
    def __init__(self, name, argv, capabilities, vendor="", audit_argv=None):
        self.name, self.argv, self.capabilities, self.vendor = name, list(argv), capabilities, vendor
        self.audit_argv = list(audit_argv) if audit_argv else None      # modo somente leitura para auditoria

    def identity(self):
        return program_identity(self.argv)

    def available(self):
        if shutil.which(self.argv[0]) is not None:
            return True
        new = refreshed_path(self.argv[0])
        if not new:
            return False
        old = self.argv[0]
        self.argv[0] = new
        if self.audit_argv and self.audit_argv[0] == old:
            self.audit_argv[0] = new
        self.notice = f"O programa do {self.name} se atualizou; o motor encontrou o novo local sozinho."
        print(self.notice, file=sys.stderr, flush=True)
        return shutil.which(new) is not None

    def run(self, prompt, cwd, env=None, timeout=900, on_activity=None, should_stop=None, on_start=None, mode="exec"):
        base = self.audit_argv if (mode == "audit" and self.audit_argv) else self.argv
        if mode == "audit":
            base = somente_leitura(base)
        exe = shutil.which(base[0]) or base[0]     # resolve .cmd/.exe no Windows (npm instala shims .cmd)
        argv = without_user_connectors([exe, *base[1:]])
        res = run_monitored(argv, cwd, env or security.clean_env(), prompt, timeout, on_activity, should_stop,
                            shell=exe.lower().endswith((".cmd", ".bat")), on_start=on_start)
        if "exec" in base and "--json" in base:
            return read_codex(res, base)
        return read_cost(res) if ("--output-format", "json") in zip(base, base[1:]) else res


class DeepSeekAdapter(Adapter):
    """API compatível com OpenAI. Só texto: pode auditar/planejar, NÃO edita arquivos."""
    name = "deepseek"
    capabilities = {"code": False, "audit": True, "plan": True, "files": False, "tools": [], "permissions": ["rede:api.deepseek.com"],
                    "limits": "sem acesso a arquivos; exige credencial DEEPSEEK_API_KEY", "vendor": "deepseek"}

    def __init__(self, model="deepseek-chat", url="https://api.deepseek.com/chat/completions"):
        self.model, self.url = model, url

    def identity(self):
        return {self.url}

    def available(self):
        try:
            return _credentials().has("DEEPSEEK_API_KEY")
        except ImportError:
            return False

    def run(self, prompt, cwd=None, env=None, timeout=300, on_activity=None, should_stop=None, on_start=None, mode="exec"):
        try:
            key = _credentials().get("DEEPSEEK_API_KEY")
        except ImportError:
            key = None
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
            custo = precos.deepseek(data.get("usage") or {}, data.get("model") or self.model)
            return Result(True, security.redact(text, [key]), custo, seconds=time.time() - t0, returncode=0)
        except urllib.error.HTTPError as e:                  # o serviço respondeu: o motivo dele vai inteiro para o aviso
            erro = f"a DeepSeek recusou: HTTP {e.code}: {_motivo_http(e)}"
        except (OSError, KeyError, IndexError, TypeError, ValueError) as e:
            erro = f"falha de conexão/resposta: {type(e).__name__}: {e}"
        return Result(False, security.redact(erro, [key])[:400], seconds=time.time() - t0)


def _motivo_http(e):
    try:
        corpo = e.read(4000).decode("utf-8", "replace")
    except (OSError, ValueError, AttributeError):
        return str(e.reason)
    try:
        return str(json.loads(corpo)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return corpo.strip() or str(e.reason)


def default_registry():
    """Perfis padrão. Flags dos CLIs devem ser conferidas na instalação real (ver config/adapters.json)."""
    code = {"code": True, "audit": True, "plan": True}
    return [
        CommandAdapter("claude-code", ["claude", "-p", "--permission-mode", "acceptEdits"],
                       {**code, "tools": ["editar", "shell", "git"], "permissions": ["workspace"], "limits": "login do CLI oficial", "vendor": "anthropic"},
                       audit_argv=["claude", "-p", "--permission-mode", "plan",
                                   "--allowedTools", "Read,Glob,Grep", "--disallowedTools", "Bash,Edit,Write,WebFetch,WebSearch"]),
        CommandAdapter("codex", ["codex", "exec", "-"],
                       {**code, "tools": ["editar", "shell"], "permissions": ["workspace"], "limits": "login do CLI oficial", "vendor": "openai"},
                       audit_argv=["codex", "exec", "-s", "read-only", "-"]),
        DeepSeekAdapter(),
    ]


def codex_windows_sandbox():
    """Só a opção de proteção do Windows da configuração pessoal do Codex ('elevated'/'unelevated'), ou ''. Sem ela o
    Codex não consegue ler nem escrever no Windows quando a configuração pessoal é ignorada."""
    home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    try:
        with open(os.path.join(home, "config.toml"), "rb") as fh:
            value = tomllib.load(fh).get("windows", {}).get("sandbox")
    except (OSError, ValueError, AttributeError):
        return ""
    return value if value in ("elevated", "unelevated") else ""


def without_user_connectors(argv):
    """Os executores do motor não herdam conectores (servidores MCP) da configuração pessoal de quem usa o computador:
    dariam à tarefa acesso a serviços alheios ao motor. O login continua o mesmo; a configuração pessoal não muda."""
    program = os.path.splitext(os.path.basename(argv[0]))[0].lower()
    if program == "codex" and "exec" in argv and "--ignore-user-config" not in argv:
        i = argv.index("exec") + 1
        keep = codex_windows_sandbox()
        extra = ["-c", f'windows.sandbox="{keep}"'] if keep else []
        return [*argv[:i], "--ignore-user-config", *extra, *argv[i:]]
    if program == "claude" and "--strict-mcp-config" not in argv:
        return [*argv, "--strict-mcp-config"]
    return list(argv)


def ignores_codex_config(agent):
    """True se a configuração pessoal do Codex não vale para este agente: não é Codex, ou roda com --ignore-user-config
    (em execução e em auditoria). Codex chamado por outro programa ou sem a opção: False (o arquivo inteiro é vigiado)."""
    caps = getattr(agent, "capabilities", None) or {}
    vendor = str(getattr(agent, "vendor", "") or caps.get("vendor") or "").lower()
    for argv in (getattr(agent, "argv", None), getattr(agent, "audit_argv", None)):
        if not argv:
            continue
        program = os.path.splitext(os.path.basename(argv[0]))[0].lower()
        codex = program == "codex" or "codex" in str(agent.name).lower() or vendor == "openai"
        if codex and "--ignore-user-config" not in without_user_connectors(argv):
            return False
    return True


def detect_installed():
    """Detecta CLIs oficiais já instalados (Claude Code, Codex) e devolve entradas de configuração.
    Usa os instaladores oficiais existentes e o login existente: não baixa nada e não lê credenciais."""
    import glob
    la = os.environ.get("LOCALAPPDATA", "")
    def newest(patterns):
        found = [p for pat in patterns for p in glob.glob(pat)]
        return max(found, key=os.path.getmtime) if found else None
    cl = newest([os.path.join(la, "Claude-Data", "*", "claude-code", "*", "*", "claude.exe"),
                 os.path.join(la, "AnthropicClaude", "**", "claude.exe")]) or shutil.which("claude")
    cx = newest([os.path.join(la, "OpenAI", "Codex", "bin", "*", "codex.exe")]) or shutil.which("codex")
    out = []
    if cl:
        out.append({"name": "claude-code", "argv": [cl, "-p", "--permission-mode", "acceptEdits", "--no-session-persistence",
                             "--allowedTools", "Read,Edit,Write,Glob,Grep", "--disallowedTools", "Bash,WebFetch,WebSearch",
                             "--output-format", "json"],
                    "audit_argv": [cl, "-p", "--permission-mode", "plan", "--no-session-persistence",
                                   "--allowedTools", "Read,Glob,Grep", "--disallowedTools", "Bash,Edit,Write,WebFetch,WebSearch",
                                   "--output-format", "json"],
                    "capabilities": {"code": True, "audit": False, "plan": True, "vendor": "anthropic", "tools": ["editar", "shell"],
                                     "permissions": ["workspace"], "limits": "login existente do CLI oficial"}})
    if cx:
        base = [cx, "exec", "--skip-git-repo-check", "--ephemeral", "--color", "never"]
        out.append({"name": "codex", "argv": [*base, "-s", "workspace-write", "-"], "audit_argv": [*base, "-s", "read-only", "-"],
                    "capabilities": {"code": True, "audit": False, "plan": True, "vendor": "openai", "tools": ["editar", "shell"],
                                     "permissions": ["workspace"], "limits": "login existente do CLI oficial"}})
    return out


def load_registry(config_path=None):
    """config/adapters.json pode adicionar agentes futuros sem tocar no código:
    [{"name":"x","argv":["x","run"],"capabilities":{"code":true,"vendor":"x"},"enabled":true}]
    Só a DeepSeek audita: na configuração real (pasta config, ou sem arquivo) nenhum outro agente recebe audit;
    em qualquer pasta, Claude/Codex nunca auditam e o adaptador dela não é trocado por um comando."""
    reg = {a.name: a for a in default_registry()}
    if config_path and os.path.exists(config_path):
        entries = []
        for p in ([config_path] + [config_path.replace("adapters.json", "adapters.local.json"),
                                    os.path.join(os.path.dirname(os.path.dirname(config_path)), "state", "adapters.local.json")]):
            if os.path.exists(p):
                with open(p, encoding="utf-8") as fh:
                    entries += json.load(fh)
        for e in entries:
            if not e.get("enabled", True):
                reg.pop(e["name"], None); continue
            if e["name"] == DeepSeekAdapter.name:
                continue        # o auditor não é substituível por configuração (desligar pode: a tarefa espera)
            reg[e["name"]] = CommandAdapter(e["name"], e["argv"], e.get("capabilities", {}), e.get("vendor", ""), e.get("audit_argv"))
    for a in reg.values():      # a Codex só informa o consumo (e o custo) com --json
        for argv in ((a.argv, a.audit_argv) if isinstance(a, CommandAdapter) and "codex" in a.identity() else ()):
            if argv and "exec" in argv and "--json" not in argv:
                argv.insert(argv.index("exec") + 1, "--json")
    # regra em código (ordem do Lucas): vale com ou sem arquivo local
    real = config_path is None or os.path.basename(os.path.dirname(os.path.abspath(config_path))).lower() == "config"
    for a in reg.values():
        if isinstance(a, DeepSeekAdapter):
            continue
        vendors = {str(v).strip().lower() for v in (getattr(a, "vendor", ""), a.capabilities.get("vendor", ""))}
        # fora da configuração real pode haver outro auditor, nunca Claude/Codex (nem sob outro nome)
        if (real or a.name in ("claude-code", "codex") or vendors & {"anthropic", "openai"}
                or a.identity() & {"claude", "claude-code", "codex"}):
            a.capabilities = {**a.capabilities, "audit": False}
    return reg
