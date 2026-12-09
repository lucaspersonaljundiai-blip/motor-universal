"""Painel administrativo: stdlib http.server, apenas 127.0.0.1, token obrigatório nas ações.
A pausa de Lucas grava paused=1; somente este painel (ação humana autenticada) grava paused=0."""
from __future__ import annotations
import html, json, secrets, threading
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
        "pausado": db.get_ctl("paused") == "1", "emergencia": db.get_ctl("emergency") == "1",
    }


PAGE = """<!doctype html><meta charset=utf-8><title>Motor Universal</title>
<style>body{font:14px system-ui;margin:20px;max-width:1000px}pre{background:#f4f4f4;padding:10px;overflow:auto}
button{padding:8px 14px;margin:4px}.e{background:#c00;color:#fff}</style>
<h1>Motor Universal</h1><div id=c>
<button onclick="a('pause')">Pausar</button><button onclick="a('resume')">Retomar</button>
<button class=e onclick="a('emergency')">EMERGÊNCIA</button></div>
<h3>Autorizações pendentes</h3><div id=ap></div><pre id=s>carregando…</pre>
<script>const T=new URLSearchParams(location.search).get('token')||'';
async function l(){const r=await fetch('/api/status?token='+T);const d=await r.json();document.getElementById('s').textContent=JSON.stringify(d,null,1);
const box=document.getElementById('ap');box.textContent='';for(const x of d.autorizacoes_pendentes){const p=document.createElement('div');p.textContent='#'+x.id+' ['+x.kind+'] '+x.descr+' ';
for(const [lab,act] of [['Aprovar','approve'],['Rejeitar','reject']]){const b=document.createElement('button');b.textContent=lab;b.onclick=async()=>{await fetch('/api/'+act+'?id='+x.id+'&token='+T,{method:'POST'});l()};p.appendChild(b)}box.appendChild(p)}}
async function a(x){await fetch('/api/'+x+'?token='+T,{method:'POST'});l()}l();setInterval(l,5000)</script>"""


def make_server(db, registry=None, port=8765, token=None, policy_path=None):
    token = token or secrets.token_urlsafe(16)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _ok(self):
            q = parse_qs(urlparse(self.path).query)
            return secrets.compare_digest((q.get("token") or [""])[0], token)

        def _send(self, code, body, ctype="application/json"):
            b = body.encode(); self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8"); self.send_header("Content-Length", str(len(b)))
            self.send_header("X-Frame-Options", "DENY"); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            p = urlparse(self.path).path
            if not self._ok():
                return self._send(401, '{"erro":"token"}')
            if p == "/":
                return self._send(200, PAGE, "text/html")
            if p == "/api/status":
                return self._send(200, json.dumps(snapshot(db, registry), default=str, ensure_ascii=False))
            self._send(404, "{}")

        def do_POST(self):
            if not self._ok():
                return self._send(401, '{"erro":"token"}')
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
            elif p == "/api/resume": db.set_ctl("paused", "0"); db.set_ctl("emergency", "0")
            elif p == "/api/emergency": db.set_ctl("emergency", "1"); db.set_ctl("paused", "1")
            else: return self._send(404, "{}")
            db.event("human_control", None, action=p)
            self._send(200, '{"ok":true}')

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.token = token
    return srv


def serve_background(srv):
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start(); return t
