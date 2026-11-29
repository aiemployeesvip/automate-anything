#!/usr/bin/env python3
"""Automate Anything GUI: a simple web page for Automate Anything (the GUI-Owl agent). Open http://127.0.0.1:8090 after running:

    python automate_anything.py

  Tell it what to do   type a task, see the steps it plans, then let it do them.
  Train it             press Start, do the task yourself with your mouse and keyboard, press Stop (or F12).
                       It names what you clicked, saves your steps, and writes a lesson into its memory.
  What it learned      every lesson (the ones you taught and the ones from its own runs), newest first.
  Your phone           with TwinDesk (twindesk.py): run tasks on your phone, watch it work from your phone,
                       and get the result sent to your phone.
  Live view            what the computer's screen shows right now, while a task runs.

Only this computer can open the page (127.0.0.1). To watch from your phone, use TwinDesk.
"""
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Server(ThreadingHTTPServer):
    allow_reuse_address = True   # restart right away, even with old connections still closing
    allow_reuse_port = True      # (the built-in ears use SO_REUSEPORT, so their leftover connections need it too)
    daemon_threads = True

import owl_memory
import twindesk

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("OWL_GUI_PORT", "8090"))
state = {"teacher": None, "run": None, "log": [], "last": None}
lock = threading.Lock()


def screen_jpeg(quality=60, width=1280):
    """The screen as a small JPEG (the live view)."""
    import io
    import mss
    from PIL import Image
    with mss.mss() as sct:
        s = sct.grab(sct.monitors[1])
    img = Image.frombytes("RGB", s.size, s.rgb)
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def send_to_phone(task, code, log):
    """After a run: the last screen and a short summary go to the phone through TwinDesk."""
    result = next((ln[7:] for ln in reversed(log) if ln.startswith("RESULT ")), "")
    try:
        status = json.loads(result).get("status", "") if result else ""
    except ValueError:
        status = ""
    words = {"done": "Done", "failed": "Stopped (a step failed)", "error": "Couldn't start", "not_understood": "Didn't understand"}
    text = f"Automate Anything: {words.get(status, 'Finished' if code == 0 else 'Stopped')}: {task}"
    try:
        out = os.path.join(owl_memory.DATA, "to-phone")
        os.makedirs(out, exist_ok=True)
        path = os.path.join(out, "result-" + time.strftime("%Y%m%d-%H%M%S") + ".jpg")
        with open(path, "wb") as f:
            f.write(screen_jpeg(quality=80, width=1600))
        twindesk.send_files([path])
        twindesk.clipboard(text)
        return f"Sent to your phone: {text}"
    except Exception as e:
        return f"Couldn't send the result to your phone ({e}). In TwinDesk, turn on General > Local API."


def run_agent(task, plan_only, phone=False, to_phone=False):
    args = [sys.executable, "-u", os.path.join(HERE, "owl_agent.py"), task] + (["--plan"] if plan_only else ["--use-last-plan", "--hide"])
    if phone:
        args.append("--phone")
    p = subprocess.Popen(args, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with lock:
        state["run"], state["log"] = {"task": task, "plan_only": plan_only, "phone": phone, "done": False}, []
    for line in p.stdout:
        with lock:
            state["log"].append(line.rstrip())
    p.wait()
    if to_phone and not plan_only:
        note = send_to_phone(task, p.returncode, state["log"])
        with lock:
            state["log"].append(note)
    with lock:
        state["run"]["done"], state["run"]["code"] = True, p.returncode


def install_twindesk():
    try:
        twindesk.install()
        if not twindesk.IS_MAC:     # on a Mac the .dmg opens; you drag TwinDesk to Applications yourself
            twindesk.launch()
    except Exception:
        pass   # the error is in twindesk.DOWNLOAD, which the page shows


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, obj, code=200, ctype="application/json"):
        body = obj if isinstance(obj, bytes) else obj.encode() if isinstance(obj, str) else json.dumps(obj).encode()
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
        if self.path == "/api/twindesk":
            return self.send(twindesk.status())
        if self.path.startswith("/api/screen.jpg"):
            try:
                return self.send(screen_jpeg(), ctype="image/jpeg")
            except Exception as e:
                return self.send({"error": str(e)}, 500)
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
            phone = b.get("on") == "phone"
            threading.Thread(target=run_agent, args=(task, self.path == "/api/plan", phone, bool(b.get("to_phone"))), daemon=True).start()
            return self.send({"ok": True})
        if self.path == "/api/twindesk/install":
            if twindesk.DOWNLOAD["state"] in ("looking", "downloading"):
                return self.send({"error": "Already downloading."}, 409)
            threading.Thread(target=install_twindesk, daemon=True).start()
            return self.send({"ok": True})
        if self.path == "/api/twindesk/open":
            return self.send({"ok": twindesk.launch()})
        if self.path == "/api/twindesk/focus":
            try:
                return self.send({"ok": True, "window": twindesk.focus_phone()})
            except RuntimeError as e:
                return self.send({"error": str(e)}, 409)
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
select{padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit}
.opts{display:flex;gap:16px;flex-wrap:wrap;align-items:center;margin-top:10px}.opts label{display:flex;gap:6px;align-items:center}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--muted);margin-right:6px}.dot.on{background:var(--accent)}.dot.bad{background:var(--warn)}
.steps{margin:6px 0 0;padding-left:20px}.steps li{margin:2px 0}
.bar{height:8px;background:var(--bg);border:1px solid var(--line);border-radius:99px;overflow:hidden;margin-top:8px}.bar>i{display:block;height:100%;background:var(--accent);width:0}
#screen{width:100%;border-radius:8px;border:1px solid var(--line);display:block;margin-top:10px;background:#000}
#screen[hidden]{display:none}input[type=checkbox]{flex:none;min-width:0;width:16px;height:16px;padding:0;margin:0;accent-color:var(--accent)}a{color:var(--accent)}
.lesson{border-top:1px solid var(--line);padding:10px 0}.lesson pre{max-height:none;background:none;padding:4px 0 0}
</style></head><body><main>
<h1>Automate Anything GUI</h1><p class="sub">Your desktop AI. Tell it what to do, or show it once and it learns.</p>

<section class="card"><h2>1. Tell it what to do</h2>
<div class="row"><input id="task" placeholder='e.g. open firefox then search "weather tomorrow"'><button id="plan">See the steps</button><button class="go" id="run">Do it</button></div>
<div class="opts"><label>Run on <select id="on"><option value="computer">this computer</option><option value="phone">my phone (TwinDesk)</option></select></label>
<label><input type="checkbox" id="tophone"> Send the result to my phone</label></div>
<p class="muted">It shows you the steps first. "Do it" minimizes this window and uses your mouse. Move the mouse into a screen corner to stop it.
On your phone, it works in TwinDesk's phone window: a click is a tap.</p>
<pre id="log" hidden></pre></section>

<section class="card"><div class="row" style="justify-content:space-between;align-items:center"><h2 style="margin:0">Live view</h2>
<label class="muted"><input type="checkbox" id="liveon" checked> show while it works</label></div>
<p class="muted" id="livenote">Shows this computer's screen while a task runs. To watch from your phone, open TwinDesk there.</p>
<img id="screen" alt="This computer's screen" hidden></section>

<section class="card"><h2>Your phone (TwinDesk)</h2>
<p class="muted" style="margin-top:0"><a href="https://github.com/InukaAsith/TwinDesk" target="_blank" rel="noopener">TwinDesk</a> is a free app that joins
your computer and phone: your phone shows in a window here (drive it with the mouse), and this computer shows on your phone.
With it, Automate Anything can run tasks on your phone, you can watch it work from your phone, and results go to your phone.</p>
<div id="td">Checking…</div><div class="bar" id="tdbar" hidden><i></i></div>
<div class="row" style="margin-top:10px"><button id="tdinstall" hidden>Download TwinDesk</button><button id="tdopen" hidden>Start TwinDesk</button><button id="tdfocus">Show the phone window</button></div>
<ol class="steps muted"><li>Install TwinDesk on your phone too (Android: the TwinDesk app; iPhone: open <b>twindesk.local</b> in Safari).</li>
<li>Pair them: both show a code; check it matches.</li>
<li>In TwinDesk on this computer, open your phone's <b>Screen</b>. That window is where tasks "on my phone" happen.</li>
<li>For results on your phone: turn on <b>General › Local API</b> in TwinDesk.</li>
<li>To watch from your phone: open TwinDesk on the phone and look at this computer's screen. You can take over the mouse from there too.</li></ol></section>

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
const runBody=()=>({task:$('task').value,on:$('on').value,to_phone:$('tophone').checked});
$('plan').onclick=()=>api('/api/plan',runBody()).catch(err);
$('run').onclick=()=>api('/api/run',runBody()).catch(err);
try{$('on').value=localStorage.getItem('aa-on')||'computer';$('tophone').checked=localStorage.getItem('aa-tophone')==='1';$('liveon').checked=localStorage.getItem('aa-live')!=='0'}catch(e){}
$('on').onchange=()=>{try{localStorage.setItem('aa-on',$('on').value)}catch(e){}};
$('tophone').onchange=()=>{try{localStorage.setItem('aa-tophone',$('tophone').checked?'1':'0')}catch(e){}};
$('liveon').onchange=()=>{try{localStorage.setItem('aa-live',$('liveon').checked?'1':'0')}catch(e){}};
$('tdinstall').onclick=()=>api('/api/twindesk/install',{}).then(twin).catch(err);
$('tdopen').onclick=()=>api('/api/twindesk/open',{}).then(()=>setTimeout(twin,4000)).catch(err);
$('tdfocus').onclick=()=>api('/api/twindesk/focus',{}).catch(err);
const dot=(ok,bad)=>`<span class="dot ${ok?'on':bad?'bad':''}"></span>`;
async function twin(){try{const t=await api('/api/twindesk');const d=t.download||{};
 const busy=d.state==='looking'||d.state==='downloading';
 $('td').innerHTML=[
  `${dot(t.installed)}${t.installed?'Installed':busy?'Downloading TwinDesk…':'Not installed on this computer'}${d.state==='failed'?` <span class="err">(${esc(d.error)})</span>`:''}`,
  `${dot(t.running)}${t.running?'Running':'Not running'}`,
  `${dot(t.connected)}${t.connected?`Connected to <b>${esc(t.device)}</b>`:t.api?'No phone connected':'Local API off (needed for results on your phone)'}`,
  `${dot(!!t.phone_window)}${t.phone_window?`Phone window open: <b>${esc(t.phone_window)}</b>`:'Phone window not open'}`].join('<br>');
 $('tdinstall').hidden=t.installed||busy;$('tdopen').hidden=!t.installed||t.running;
 $('tdbar').hidden=!busy;$('tdbar').firstChild.style.width=(d.total?Math.round(100*d.done/d.total):0)+'%';
 if(busy)setTimeout(twin,1000);
}catch(e){$('td').textContent='Couldn\'t check TwinDesk.'}}
let liveT=0;function live(busy){const img=$('screen');
 if(busy&&$('liveon').checked){if(Date.now()-liveT>900){liveT=Date.now();const n=new Image();n.onload=()=>{img.src=n.src;img.hidden=false};n.src='/api/screen.jpg?'+liveT}}
}
$('tstart').onclick=()=>api('/api/teach/start',{task:$('ttask').value}).then(()=>{$('result').innerHTML=''}).catch(err);
$('tstop').onclick=()=>{$('tstop').textContent='Naming what you clicked…';api('/api/teach/stop',{}).then(r=>{showResult(r.result);lessons()}).catch(err).finally(()=>$('tstop').textContent='Stop & learn (F12)')};
$('tcancel').onclick=()=>api('/api/teach/stop',{discard:true}).catch(err);
$('learn').onclick=()=>api('/api/learn',{}).then(r=>{alert(r.learned.length?`Learned ${r.learned.length} new lesson(s).`:'Nothing new to learn.');lessons()}).catch(err);
function showResult(r){if(!r){$('result').innerHTML='';return}$('result').innerHTML=`<p><b>Learned: ${esc(r.task)}</b>${r.seconds?` <span class="muted">(${r.seconds}s)</span>`:''}</p><ol>${r.steps.map(s=>`<li>${esc(s)}</li>`).join('')}</ol><p class="muted">${r.hindsight?'Saved to its memory (Hindsight).':'Saved on this computer (Hindsight is off).'}</p>`}
async function poll(){try{const s=await api('/api/state');
 $('tstart').disabled=s.teaching;$('tstop').disabled=!s.teaching;$('tcancel').disabled=!s.teaching;
 $('live').innerHTML=s.teaching?`<p class="rec">● Watching you: ${esc(s.task)}</p><ol>${s.seen.map(x=>`<li>${esc(x)}</li>`).join('')||'<li class="muted">Nothing yet.</li>'}</ol>`:'';
 if(!s.teaching&&s.last&&!$('result').innerHTML)showResult(s.last);
 const busy=s.run&&!s.run.done;$('plan').disabled=$('run').disabled=busy;live(busy&&!s.run.plan_only||s.teaching);
 if(s.log.length){$('log').hidden=false;$('log').textContent=s.log.join('\n');$('log').scrollTop=1e9}
}catch(e){}}
async function lessons(){const L=await api('/api/lessons');$('lessons').innerHTML=L.length?L.map(l=>`<div class="lesson"><span class="pill">${l.kind==='manual'?'You showed it':'Its own run'}</span><span class="pill">${l.ok?'worked':'failed'}</span><span class="muted">${esc(l.at)}</span><pre>${esc(l.text)}</pre></div>`).join(''):'Nothing yet. Train it above, or let it do a task.'}
setInterval(poll,1000);poll();lessons();twin();setInterval(twin,10000);
</script></body></html>"""

if __name__ == "__main__":
    print(f"Automate Anything GUI: http://127.0.0.1:{PORT}")
    Server(("127.0.0.1", PORT), H).serve_forever()
