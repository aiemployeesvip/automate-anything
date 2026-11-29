#!/usr/bin/env python3
"""Automate Anything GUI: a simple web page for Automate Anything (the GUI-Owl agent). Open http://127.0.0.1:8090 after running:

    python automate_anything.py

  Tell it what to do   type a task, see the steps it plans, then let it do them.
  Train it             press Start, do the task yourself with your mouse and keyboard, press Stop (or F12).
                       It names what you clicked, saves your steps, and writes a lesson into its memory.
  What it learned      every lesson (the ones you taught and the ones from its own runs), newest first.
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Server(ThreadingHTTPServer):
    allow_reuse_address = True   # restart right away, even with old connections still closing
    allow_reuse_port = True      # (the built-in ears use SO_REUSEPORT, so their leftover connections need it too)
    daemon_threads = True

import owl_memory

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("OWL_GUI_PORT", "8090"))
state = {"teacher": None, "run": None, "log": [], "last": None}
lock = threading.Lock()


def run_agent(task, plan_only):
    args = [sys.executable, "-u", os.path.join(HERE, "owl_agent.py"), task] + (["--plan"] if plan_only else ["--use-last-plan", "--hide"])
    p = subprocess.Popen(args, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with lock:
        state["run"], state["log"] = {"task": task, "plan_only": plan_only, "done": False}, []
    for line in p.stdout:
        with lock:
            state["log"].append(line.rstrip())
    p.wait()
    with lock:
        state["run"]["done"], state["run"]["code"] = True, p.returncode


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, obj, code=200, ctype="application/json"):
        body = obj.encode() if isinstance(obj, str) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        if self.path == "/":
            return self.send(PAGE, ctype="text/html; charset=utf-8")
        if self.path == "/api/state":
            t = state["teacher"]
            with lock:
                return self.send({"teaching": bool(t and t.active), "task": t.task if t else "", "seen": t.seen()[-40:] if t and t.active else [],
                                  "run": state["run"], "log": state["log"][-80:], "last": state["last"]})
        if self.path.startswith("/api/lessons"):
            return self.send(owl_memory.list_lessons(limit=80))
        self.send({"error": "not found"}, 404)

    def do_POST(self):
        b = self.body()
        if self.path == "/api/teach/start":
            if state["teacher"] and state["teacher"].active:
                return self.send({"error": "Already watching. Press Stop first."}, 409)
            task = str(b.get("task", "")).strip()
            if not task:
                return self.send({"error": "Write what you're going to do first."}, 400)
            try:
                state["teacher"], state["last"] = owl_memory.Teacher(task), None
            except Exception as e:
                return self.send({"error": f"Can't watch the mouse and keyboard: {e}"}, 500)
            return self.send({"ok": True})
        if self.path == "/api/teach/stop":
            t = state["teacher"]
            if not t:
                return self.send({"error": "Not watching."}, 400)
            r = t.stop(discard=bool(b.get("discard")))
            if r is None and not b.get("discard"):
                return self.send({"ok": True, "result": None, "note": "It didn't see you do anything, so nothing was saved."})
            state["last"] = None if r is None else {k: r[k] for k in ("task", "steps", "seconds", "hindsight", "text") if k in r}
            return self.send({"ok": True, "result": state["last"]})
        if self.path in ("/api/plan", "/api/run"):
            task = str(b.get("task", "")).strip()
            if not task:
                return self.send({"error": "Write a task first."}, 400)
            if state["run"] and not state["run"]["done"]:
                return self.send({"error": "It's still busy with the last task."}, 409)
            threading.Thread(target=run_agent, args=(task, self.path == "/api/plan"), daemon=True).start()
            return self.send({"ok": True})
        if self.path == "/api/learn":
            return self.send({"learned": owl_memory.learn_all()})
        self.send({"error": "not found"}, 404)


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Automate Anything GUI</title><style>
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1f;--muted:#6b6b70;--line:#e4e2dd;--accent:#2f7d5b;--accent-ink:#fff;--warn:#b91c1c}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--card:#1e1e21;--ink:#ececee;--muted:#9a9aa1;--line:#2e2e33;--accent:#4fb488;--accent-ink:#0d1a14;--warn:#f87171}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:24px 16px 60px}h1{font-size:26px;margin:0 0 4px}.sub{color:var(--muted);margin:0 0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:16px}
h2{font-size:17px;margin:0 0 10px}.row{display:flex;gap:8px;flex-wrap:wrap}input{flex:1;min-width:220px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit}
button{padding:10px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);font:inherit;cursor:pointer}
button.go{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}button:disabled{opacity:.5;cursor:default}
ol{margin:8px 0;padding-left:22px}pre{white-space:pre-wrap;margin:0;font:13px/1.5 ui-monospace,monospace;max-height:260px;overflow:auto;background:var(--bg);padding:10px;border-radius:8px}
.muted{color:var(--muted);font-size:13px}.rec{color:var(--warn);font-weight:600}.err{color:var(--warn)}
.pill{display:inline-block;font-size:12px;padding:1px 8px;border-radius:99px;border:1px solid var(--line);margin-right:6px}
.lesson{border-top:1px solid var(--line);padding:10px 0}.lesson pre{max-height:none;background:none;padding:4px 0 0}
</style></head><body><main>
<h1>Automate Anything GUI</h1><p class="sub">Your desktop AI. Tell it what to do, or show it once and it learns.</p>

<section class="card"><h2>1. Tell it what to do</h2>
<div class="row"><input id="task" placeholder='e.g. open firefox then search "weather tomorrow"'><button id="plan">See the steps</button><button class="go" id="run">Do it</button></div>
<p class="muted">It shows you the steps first. "Do it" minimizes this window and uses your mouse. Move the mouse into a screen corner to stop it.</p>
<pre id="log" hidden></pre></section>

<section class="card"><h2>2. Train it: show it once</h2>
<div class="row"><input id="ttask" placeholder="What you're about to do, e.g. save this page as a PDF"><button class="go" id="tstart">Start watching</button><button id="tstop" disabled>Stop &amp; learn (F12)</button><button id="tcancel" disabled>Cancel</button></div>
<p class="muted">Press Start, then do the task yourself with your mouse and keyboard, as you normally would. Press F12 (or Stop) when you're done. Next time you ask for the same thing, it uses your steps.</p>
<div id="live"></div><div id="result"></div></section>

<section class="card"><div class="row" style="justify-content:space-between;align-items:center"><h2 style="margin:0">3. What it learned</h2><button id="learn">Learn from past runs</button></div>
<div id="lessons" class="muted">Loading…</div></section>
</main><script>
const $=id=>document.getElementById(id);const esc=s=>String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
async function api(p,b){const r=await fetch(p,b===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);return j}
function err(e){alert(e.message)}
$('plan').onclick=()=>api('/api/plan',{task:$('task').value}).catch(err);
$('run').onclick=()=>api('/api/run',{task:$('task').value}).catch(err);
$('tstart').onclick=()=>api('/api/teach/start',{task:$('ttask').value}).then(()=>{$('result').innerHTML=''}).catch(err);
$('tstop').onclick=()=>{$('tstop').textContent='Naming what you clicked…';api('/api/teach/stop',{}).then(r=>{showResult(r.result);lessons()}).catch(err).finally(()=>$('tstop').textContent='Stop & learn (F12)')};
$('tcancel').onclick=()=>api('/api/teach/stop',{discard:true}).catch(err);
$('learn').onclick=()=>api('/api/learn',{}).then(r=>{alert(r.learned.length?`Learned ${r.learned.length} new lesson(s).`:'Nothing new to learn.');lessons()}).catch(err);
function showResult(r){if(!r){$('result').innerHTML='';return}$('result').innerHTML=`<p><b>Learned: ${esc(r.task)}</b>${r.seconds?` <span class="muted">(${r.seconds}s)</span>`:''}</p><ol>${r.steps.map(s=>`<li>${esc(s)}</li>`).join('')}</ol><p class="muted">${r.hindsight?'Saved to its memory (Hindsight).':'Saved on this computer (Hindsight is off).'}</p>`}
async function poll(){try{const s=await api('/api/state');
 $('tstart').disabled=s.teaching;$('tstop').disabled=!s.teaching;$('tcancel').disabled=!s.teaching;
 $('live').innerHTML=s.teaching?`<p class="rec">● Watching you: ${esc(s.task)}</p><ol>${s.seen.map(x=>`<li>${esc(x)}</li>`).join('')||'<li class="muted">Nothing yet.</li>'}</ol>`:'';
 if(!s.teaching&&s.last&&!$('result').innerHTML)showResult(s.last);
 const busy=s.run&&!s.run.done;$('plan').disabled=$('run').disabled=busy;
 if(s.log.length){$('log').hidden=false;$('log').textContent=s.log.join('\n');$('log').scrollTop=1e9}
}catch(e){}}
async function lessons(){const L=await api('/api/lessons');$('lessons').innerHTML=L.length?L.map(l=>`<div class="lesson"><span class="pill">${l.kind==='manual'?'You showed it':'Its own run'}</span><span class="pill">${l.ok?'worked':'failed'}</span><span class="muted">${esc(l.at)}</span><pre>${esc(l.text)}</pre></div>`).join(''):'Nothing yet. Train it above, or let it do a task.'}
setInterval(poll,1000);poll();lessons();
</script></body></html>"""

if __name__ == "__main__":
    print(f"Automate Anything GUI: http://127.0.0.1:{PORT}")
    Server(("127.0.0.1", PORT), H).serve_forever()
