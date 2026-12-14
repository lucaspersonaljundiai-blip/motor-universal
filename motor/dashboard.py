"""Painel administrativo: stdlib http.server, apenas 127.0.0.1, token obrigatório nas ações.
A pausa de Lucas grava paused=1; somente este painel (ação humana autenticada) grava paused=0."""
from __future__ import annotations
import html, json, secrets, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import issues, policy
from .resources import Budget


def snapshot(db, registry=None, budget=None):
    m = db.one("SELECT * FROM missions ORDER BY id DESC LIMIT 1")
    tasks = db.rows("SELECT id,key,title,state,executor,attempts FROM tasks ORDER BY prio,id") if m else []
    groups = {"concluidas": [], "em_execucao": [], "bloqueadas": [], "reprovadas": [], "pendentes": []}
    for t in tasks:
        s = t["state"]
        g = {"done": "concluidas", "running": "em_execucao", "blocked": "bloqueadas"}.get(s)
        if s == "ready" and t["attempts"] > 0:
            g = "reprovadas"
        groups[g or "pendentes"].append(t)
    done = len(groups["concluidas"])
    return {
        "missao": m and {"id": m["id"], "titulo": m["title"], "estado": m["state"]},
        "progresso_comprovado": f"{done}/{len(tasks)}",
        "executor_atual": next((t["executor"] for t in groups["em_execucao"]), None),
        "etapa_atual": next((t["key"] for t in groups["em_execucao"]), None),
        "tarefas": groups,
        "ocorrencias": issues.summary(db),
        "auditorias": db.rows("SELECT task_id,auditor,verdict,ts FROM audits ORDER BY id DESC LIMIT 20"),
        "versoes": db.rows("SELECT task_id,substr(content,1,120) c,ts FROM evidence WHERE kind='commit' ORDER BY id DESC LIMIT 20"),
        "consumo": (budget or Budget(db)).totals(),
        "servicos": {n: a.describe() for n, a in (registry or {}).items()},
        "autorizacoes_pendentes": db.rows("SELECT id,kind,descr FROM approvals WHERE state='pending'"),
        "autorizacoes_vigentes": _vigentes(db),
        "diagnostico": db.get_ctl("diagnostico") or "",
        "pausado": db.get_ctl("paused") == "1", "emergencia": db.get_ctl("emergency") == "1",
    }


def _vigentes(db):
    """Autorizações persistentes ainda válidas (não revogadas, não expiradas, com usos restantes). Somente leitura."""
    from . import authz
    now = time.time()
    return [{"id": a["id"], "kind": a["kind"], "scope": a["scope"], "origem": a["source"], "usos": a["uses"],
             "expira_em_dias": round((a["expires"] - now) / 86400, 1) if a["expires"] else None}
            for a in authz.listing(db)
            if not a["revoked"] and not (a["expires"] and a["expires"] < now)
            and not (a["max_uses"] is not None and a["uses"] >= a["max_uses"])]


PAGE = """<!doctype html><meta charset=utf-8><title>Motor Universal</title>
<style>body{font:14px system-ui;margin:20px;max-width:1000px}pre{background:#f4f4f4;padding:10px;overflow:auto}
button{padding:8px 14px;margin:4px}.e{background:#c00;color:#fff}</style>
<h1>Motor Universal</h1><div id=c>
<button data-a="pause">Pausar</button><button data-a="resume">Retomar</button>
<button class=e data-a="emergency">EMERGÊNCIA</button><button id=ce>Encerrar emergência</button></div>
<div id=m role=alert></div><h3>Autorizações pendentes</h3><div id=ap></div><pre id=s>carregando…</pre>
<script>const T=new URLSearchParams(location.search).get('token')||'';history.replaceState(null,'',location.pathname);let A='',seen='',timer=0;
const say=t=>{document.getElementById('m').textContent=t};
const why=s=>s===429?'Muitas tentativas erradas: acesso bloqueado temporariamente. Aguarde um minuto e tente de novo.':s===401?'Token recusado ou sessão expirada.':s===403?'Acesso recusado (Host/Origin).':'Erro '+s+'.';
async function post(path){if(!A)A=prompt('Token de admin:')||'';if(!A){say('Ação cancelada: sem token de admin.');return}
const r=await fetch(path,{method:'POST',headers:{'X-Motor-Admin':A}});if(r.ok){say('Ação registrada.')}else{if(r.status===401)A='';say(why(r.status)+(r.status===401?' Token de admin errado: clique de novo para informar.':''))}seen='';l()}
async function l(){const r=await fetch('/api/status',{headers:{'X-Motor-Token':T}});
if(!r.ok){say(why(r.status)+(r.status===401?' Abra o painel pelo endereço completo impresso no terminal (com ?token=).':''));if(r.status===401)clearInterval(timer);return}
const d=await r.json();document.getElementById('s').textContent=JSON.stringify(d,null,1);
const now=JSON.stringify(d.autorizacoes_pendentes);if(now===seen)return;seen=now;
const box=document.getElementById('ap');box.textContent='';for(const x of d.autorizacoes_pendentes){const p=document.createElement('div');p.textContent='#'+x.id+' ['+x.kind+'] '+x.descr+' ';
for(const [lab,act] of [['Aprovar','approve'],['Rejeitar','reject']]){const b=document.createElement('button');b.textContent=lab;b.addEventListener('click',()=>post('/api/'+act+'?id='+x.id));p.appendChild(b)}box.appendChild(p)}}
document.querySelectorAll('button[data-a]').forEach(b=>b.addEventListener('click',()=>post('/api/'+b.dataset.a)));
document.getElementById('ce').addEventListener('click',()=>{if(confirm('Encerrar a emergência? A pausa continua até Retomar.'))post('/api/clear-emergency?confirm=ENCERRAR-EMERGENCIA')});timer=setInterval(l,5000);l()</script>"""


def make_server(db, registry=None, port=8765, token=None, policy_path=None, admin_token=None, ttl=8 * 3600,
                max_fail=5, lock_s=60, clock=time.time):
    """Autenticação em camadas: (1) token de LEITURA (header X-Motor-Token; na query só para abrir a página) e
    (2) token de ADMIN distinto, só por header, para toda ação que muda estado; (3) checagem de Host (anti DNS-rebinding)
    e de Origin nas ações (anti CSRF); (4) bloqueio temporário após falhas; (5) expiração; (6) falhas auditadas."""
    token = token or secrets.token_urlsafe(16)
    admin_token = admin_token or secrets.token_urlsafe(24)
    st = {"fails": [], "locked_until": 0.0, "expires": clock() + ttl}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _port(self):
            return self.server.server_address[1]

        def _host_ok(self):
            return self.headers.get("Host", "") in (f"127.0.0.1:{self._port()}", f"localhost:{self._port()}")

        def _fail(self, why):
            now = clock(); st["fails"] = [x for x in st["fails"] if now - x < lock_s] + [now]
            if len(st["fails"]) >= max_fail:
                st["locked_until"] = now + lock_s; st["fails"] = []
            try:
                db.event("panel_auth_fail", None, motivo=why)
            except Exception:
                pass
            return False

        def _auth(self, admin=False, allow_query=False):
            """Devolve None se autorizado; senão a resposta (code, corpo)."""
            now = clock()
            if not self._host_ok():
                self._fail("host"); return 403, '{"erro":"host"}'
            if now < st["locked_until"]:
                return 429, '{"erro":"bloqueado temporariamente"}'
            if now > st["expires"]:
                return 401, '{"erro":"sessao expirada; reinicie o painel"}'
            if admin:
                origin = self.headers.get("Origin")
                if origin is not None and origin not in (f"http://127.0.0.1:{self._port()}", f"http://localhost:{self._port()}"):
                    self._fail("origin"); return 403, '{"erro":"origin"}'
                given, want = self.headers.get("X-Motor-Admin", ""), admin_token
            else:
                given = self.headers.get("X-Motor-Token", "")
                if not given and allow_query:
                    given = (parse_qs(urlparse(self.path).query).get("token") or [""])[0]
                want = token
            if secrets.compare_digest(given.encode(), want.encode()):
                return None
            self._fail("token_admin" if admin else "token"); return 401, '{"erro":"token"}'

        def _send(self, code, body, ctype="application/json", extra=None):
            b = body.encode(); self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8"); self.send_header("Content-Length", str(len(b)))
            self.send_header("X-Frame-Options", "DENY"); self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            p = urlparse(self.path).path
            if p == "/favicon.ico" and self._host_ok():
                return self._send(204, "")       # navegador pede sozinho e sem token: não é tentativa de acesso
            bad = self._auth(admin=False, allow_query=(p == "/"))
            if bad:
                if p == "/":
                    msg = ("Muitas tentativas erradas: aguarde um minuto." if bad[0] == 429 else
                           "Acesso negado. Abra o painel pelo endereço completo impresso no terminal (com ?token=). "
                           "Ao recarregar a página o token sai da barra de endereço: cole o endereço completo de novo.")
                    return self._send(bad[0], "<!doctype html><meta charset=utf-8><title>Motor Universal</title><p>" + msg,
                                      "text/html", {"Content-Security-Policy": "default-src 'none'"})
                return self._send(*bad)
            if p == "/":
                nonce = secrets.token_urlsafe(12)
                csp = f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'"
                return self._send(200, PAGE.replace("<script>", f'<script nonce="{nonce}">'), "text/html", {"Content-Security-Policy": csp})
            if p == "/api/status":
                return self._send(200, json.dumps(snapshot(db, registry), default=str, ensure_ascii=False))
            self._send(404, "{}")

        def do_POST(self):
            bad = self._auth(admin=True)
            if bad:
                return self._send(*bad)
            p = urlparse(self.path).path
            q = parse_qs(urlparse(self.path).query)
            if p in ("/api/approve", "/api/reject"):
                try:
                    aid = int((q.get("id") or [""])[0])
                except ValueError:
                    return self._send(400, '{"erro":"id"}')
                ap = db.one("SELECT id,state FROM approvals WHERE id=?", (aid,))
                if not ap:
                    return self._send(404, '{"erro":"inexistente"}')
                if ap["state"] != "pending":
                    return self._send(200, json.dumps({"ok": True, "estado": ap["state"], "ja_decidido": True}))
                if p == "/api/approve":
                    issues.approve(db, aid, by="lucas-painel")
                else:
                    db.exec("UPDATE approvals SET state='rejected:lucas-painel' WHERE id=? AND state='pending'", (aid,))
                db.event("human_decision", None, id=aid, action=p)
                return self._send(200, json.dumps({"ok": True, "estado": db.one("SELECT state FROM approvals WHERE id=?", (aid,))["state"]}))
            if p == "/api/approve-policy":
                # aprovação humana POR HASH: quem aprova digita o SHA-256 que conferiu no arquivo
                pol = policy_path
                typed = (q.get("sha256") or [""])[0].lower()
                if not pol or typed != policy.file_sha(pol):
                    return self._send(400, '{"erro":"hash nao confere com o arquivo da politica"}')
                try:
                    policy.approve_policy(db, pol, by="lucas-painel")
                except ValueError as e:
                    return self._send(400, json.dumps({"erro": str(e)[:200]}))
                return self._send(200, '{"ok":true}')
            if p == "/api/pause": db.set_ctl("paused", "1")
            elif p == "/api/resume":
                # retomar limpa SOMENTE a pausa: emergência exige ação própria e confirmação explícita
                db.set_ctl("paused", "0")
            elif p == "/api/emergency": db.set_ctl("emergency", "1"); db.set_ctl("paused", "1")
            elif p == "/api/clear-emergency":
                if (q.get("confirm") or [""])[0] != "ENCERRAR-EMERGENCIA":
                    return self._send(400, '{"erro":"confirmacao explicita exigida para encerrar a emergencia"}')
                db.set_ctl("emergency", "0")          # a pausa continua: retomar é outra ação humana
            else: return self._send(404, "{}")
            db.event("human_control", None, action=p)
            self._send(200, '{"ok":true}')

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.token = token
    srv.admin_token = admin_token
    return srv


def serve_background(srv):
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start(); return t
