"""StrataBundle: serves the page on this PC and connects it to the agent.

    python app/server.py            # opens http://127.0.0.1:8095
"""
from __future__ import annotations

import argparse
import ctypes
import hmac
import json
import mimetypes
import os
import queue
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import perms  # noqa: E402
import tools  # noqa: E402
from agent import DEFAULTS, App, save_json  # noqa: E402
from models import Models  # noqa: E402
from tools import ToolError  # noqa: E402

STATIC, ROOT = HERE / "static", HERE.parent
NOWIN = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
app: App = None
term: "Terminal" = None
models: Models = None
HOSTS: set[str] = set()
TOKEN = ""


class Terminal:
    """The user's own terminal: one command at a time, remembering the folder. No permission checks, since the user types it."""

    def __init__(self):
        self.cwd, self.proc, self.lock, self.stop = Path(app.project), None, threading.Lock(), threading.Event()

    def run(self, cmd):
        with self.lock:
            if self.proc:
                self.proc.write(cmd + "\n")        # an answer to a program that is waiting for input
                app.emit("term", text=cmd + "\n")
                return
            if not self.cwd.is_dir():
                self.cwd = Path(app.project)
            app.emit("term", prompt=str(self.cwd), cmd=cmd)
            self.stop.clear()
            self.proc = tools.Proc(cmd, self.cwd, lambda t: app.emit("term", text=t), track_cwd=True, stdin=True)
        threading.Thread(target=self._wait, args=(self.proc,), daemon=True).start()

    def _wait(self, p):
        code, _ = p.wait(1e9, self.stop)
        if p.new_cwd:
            self.cwd = Path(p.new_cwd)
        with self.lock:
            self.proc = None
        app.emit("term", done=True, code=code, cwd=str(self.cwd))


# ---- live numbers ----------------------------------------------------------
def ram():
    if os.name == "nt":
        class M(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in "tapfqvw"]
        m = M()
        m.len = ctypes.sizeof(m)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.t - m.a, m.t
    try:
        v = {k: int(x.split()[0]) * 1024 for k, x in (line.split(":") for line in open("/proc/meminfo"))}
        return v["MemTotal"] - v["MemAvailable"], v["MemTotal"]
    except OSError:
        return None


def vram():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5, **NOWIN).stdout.splitlines()[0]
        a, b = out.split(",")
        return int(a) * 2**20, int(b) * 2**20
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def watch():
    gpu, n = None, 0
    while True:
        if app.listeners:
            if n % 5 == 0:
                gpu = vram()
            n += 1
            d = {"up": False, "switching": models.switching, "ram": ram(), "gpu": gpu}
            try:
                m = app.get("/metrics")
                e, live = m.get("engine") or {}, m.get("live") or {}
                app.max_context = e.get("context") or app.max_context
                d.update(up=True, model=e.get("model"), context=app.max_context, slots=e.get("expert_slots"), experts=e.get("experts"),
                         live={k: live.get(k) for k in ("state", "phase", "tok_s", "prompt_read", "prompt_total", "generated")},
                         last=((m.get("requests") or [{}])[0]).get("decode_tok_s"))
            except (OSError, ValueError):
                pass
            app.emit("stats", stats=d)
        time.sleep(1)


def model_script():
    """The start file the installer chose, or the first one of a PolyStrata folder next to this one."""
    try:
        f = Path(json.loads((app.data / "engine.json").read_text(encoding="utf-8"))["script"])
        if f.is_file():
            return f
    except (OSError, ValueError, KeyError):
        pass
    found = sorted((ROOT.parent / "PolyStrata" / "terminal").glob("run-*.bat" if os.name == "nt" else "run-*.sh"))
    return found[0] if found else None


def start_model():
    try:
        app.get("/health")
        return "The model is already running."
    except (OSError, ValueError):
        pass
    f = model_script()
    if not f:
        raise ToolError("The model is not installed yet. Close StrataBundle and run the install file in its folder.")
    if os.name == "nt":
        subprocess.Popen(["cmd", "/c", str(f)], cwd=f.parent, creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        subprocess.Popen(["/bin/sh", str(f)], cwd=f.parent, start_new_session=True)
    return "Starting the model. This can take a minute."


def pick(dialog):
    code = ("import tkinter as t,tkinter.filedialog as f,sys;r=t.Tk();r.withdraw();r.attributes('-topmost',1);"
            "sys.stdout.buffer.write((" + dialog + ",initialdir=sys.argv[1]) or '').encode())")
    r = subprocess.run([sys.executable, "-c", code, app.project], capture_output=True, **NOWIN)
    if r.returncode:
        raise ToolError("The file window could not open. Type the path instead.")
    return r.stdout.decode()


def set_project(path):
    p = Path(os.path.expanduser(path.strip().strip('"')))
    if not p.is_absolute() or not p.is_dir():
        raise ToolError("That folder does not exist. Give its full path.")
    p = p.resolve()
    if p == app.data.resolve() or app.data.resolve() in p.parents:
        raise ToolError("That folder holds StrataBundle's own data.")
    app.project = str(p)
    if not term.proc:
        term.cwd = p
    app.changed()


def clean_settings(d):
    s = dict(app.settings)
    if d.get("reset"):
        return dict(DEFAULTS)
    if "system" in d:
        s["system"] = str(d["system"])[:20000]
    if d.get("effort") in ("none", "low", "medium", "high"):
        s["effort"] = d["effort"]
    for k, lo, hi, t in (("temperature", 0, 1.5, float), ("top_p", .05, 1, float), ("max_tokens", 16, 65536, int)):
        if k in d:
            s[k] = max(lo, min(hi, t(d[k])))
    if "showThinking" in d:
        s["showThinking"] = bool(d["showThinking"])
    return s


# ---- actions the page can ask for ------------------------------------------
def act(name, d):
    if name == "new":
        return app.new_session().view()
    if name == "send":
        text = str(d.get("text", "")).strip()
        images = d.get("images") or []
        if len(images) > 4 or not all(isinstance(u, str) and re.match(r"data:image/(png|jpeg);base64,[A-Za-z0-9+/=]+\Z", u) for u in images):
            raise ToolError("Add up to 4 pictures, as PNG or JPEG.")
        if not text and not images:
            raise ToolError("Type a message first.")
        app.session(d["sid"]).send(text, images)
    elif name == "stop":
        app.session(d["sid"]).cancel()
    elif name == "answer":
        app.session(d["sid"]).reply(d["id"], d["answer"])
    elif name == "compact":
        app.session(d["sid"]).compact()
    elif name == "keep":
        app.session(d["sid"]).keep(d["path"])
    elif name == "undo":
        return {"ok": app.session(d["sid"]).undo(d["path"], bool(d.get("force")))}
    elif name == "delete":
        s = app.session(d["sid"])
        if s.busy:
            raise ToolError("Stop the task before deleting its session.")
        (app.data / "sessions" / f"{s.id}.json").unlink(missing_ok=True)
        app.sessions.pop(s.id, None)
        app.emit("sessions")
    elif name == "mode":
        if d["mode"] not in perms.MODES:
            raise ToolError("Unknown mode.")
        app.mode = d["mode"]
        app.changed()
    elif name == "settings":
        app.settings = clean_settings(d)
        app.changed()
    elif name == "rules":
        rules = [[k, r.strip()] for k, r in d["rules"]]
        for k, r in rules:
            if k not in ("allow", "ask", "deny") or not perms.RULE_RE.match(r):
                raise ToolError("Write a rule as Tool(pattern), for example Run(git status*). Tools: Read, Edit, Run, Search, Fetch, Browse, Remember, Mcp.")
        app.rules = rules
        app.changed()
    elif name == "tool":
        app.off = [t for t in app.off if t != d["name"]] + ([] if d["on"] else [d["name"]])
        app.changed()
    elif name == "forget":
        app.memory = [m for i, m in enumerate(app.memory) if i != d["index"]]
        save_json(app.data / "memory.json", app.memory)
        app.changed()
    elif name == "mcp":
        n = d["name"].strip()
        if not re.fullmatch(r"[A-Za-z0-9-]{1,30}", n):
            raise ToolError("Use letters, digits and dashes for the server name.")
        if d.get("remove"):
            app.mcp_conf.pop(n, None)
            app.mcp_err.pop(n, None)
            s = app.mcp.pop(n, None)
            if s:
                s.close()
        else:
            if d.get("command"):
                app.mcp_conf[n] = {"command": [x.strip('"') for x in shlex.split(d["command"], posix=os.name != "nt")], "on": True}
            else:
                app.mcp_conf[n]["on"] = bool(d["on"])
            threading.Thread(target=app.mcp_start, args=(n,), daemon=True).start()
        app.changed()
    elif name == "project":
        set_project(d["path"])
    elif name == "pick":
        p = pick("f.askdirectory(title='Choose a project folder'")
        if p:
            set_project(p)
    elif name == "term":
        term.run(str(d["cmd"]))
    elif name == "termstop":
        term.stop.set()
    elif name == "usemodel":
        models.use(d["id"])
    elif name == "addmodel":
        models.add(d["family"], d["size"])
    elif name == "addfile":
        models.add_file(str(d["path"]))
    elif name == "pickfile":
        p = pick("f.askopenfilename(title='Choose a model file',filetypes=[('GGUF models','*.gguf')]")
        return {"path": p}
    elif name == "modelcancel":
        models.cancel()
    elif name == "model":
        return {"text": start_model()}
    else:
        raise ToolError("Unknown action.")
    return {"ok": True}


def look(name, q):
    if name == "state":
        return {"config": app.config(), "sessions": app.list_sessions(), "cwd": str(term.cwd), "running": bool(term.proc),
                "busy": next((s.id for s in app.sessions.values() if s.busy), None)}
    if name == "sessions":
        return app.list_sessions()
    if name == "models":
        return models.view()
    if name == "catalog":
        return models.catalog()
    if name == "session":
        return app.session(q["sid"]).view()
    root = app.session(q["sid"]).project if q.get("sid") else Path(app.project)
    p, outside, rel = tools.resolve(root, q.get("path") or ".", app.data.resolve())
    if outside:
        raise ToolError("That is outside the project folder.")
    if name == "tree":
        rows = sorted(p.iterdir(), key=lambda f: (f.is_file(), f.name.lower()))
        return [{"name": f.name, "path": (Path(rel) / f.name).as_posix(), "dir": f.is_dir()} for f in rows if f.name not in tools.SKIP][:500]
    if name == "file":
        return {"path": rel, "text": tools.read_text(p)[:200_000]}
    raise ToolError("Unknown request.")


class Handler(BaseHTTPRequestHandler):
    server_version = "StrataBundle"

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, body, ctype="application/json", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache" if ctype != "application/json" else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        """This page can run commands, so only the user's own browser gets in: right host, right origin, secret cookie."""
        if (self.headers.get("Host") or "").lower() not in HOSTS:
            self.reply(421, {"error": "Wrong address."})
            return False
        o = self.headers.get("Origin")
        if o and urllib.parse.urlsplit(o).netloc.lower() not in HOSTS:
            self.reply(403, {"error": "Requests from other sites are refused."})
            return False
        c = SimpleCookie(self.headers.get("Cookie") or "").get("stratabundle")
        if not c or not hmac.compare_digest(c.value.encode(), TOKEN.encode()):
            self.reply(403, b"Open StrataBundle with its start file. That link signs this browser in.", "text/plain; charset=utf-8")
            return False
        return True

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/open" and (self.headers.get("Host") or "").lower() in HOSTS and hmac.compare_digest(q.get("key", "").encode(), TOKEN.encode()):
            return self.reply(302, b"", "text/plain", [("Location", "/"), ("Set-Cookie",
                              f"stratabundle={TOKEN}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000")])
        if not self.allowed():
            return
        if u.path == "/api/events":
            return self.events()
        if u.path.startswith("/api/"):
            return self.guard(lambda: look(u.path[5:], q))
        f = (STATIC / (u.path.lstrip("/") or "index.html")).resolve()
        if STATIC not in f.parents or not f.is_file():
            return self.reply(404, {"error": "Not found."})
        kind = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}.get(f.suffix) or mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        self.reply(200, f.read_bytes(), kind + ("; charset=utf-8" if kind.startswith("text/") else ""), [
            ("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")])

    def do_POST(self):
        if not self.allowed():
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20_000_000 or self.headers.get("Content-Type") != "application/json":
            return self.reply(400, {"error": "Bad request."})
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.reply(400, {"error": "Bad request."})
        self.guard(lambda: act(urllib.parse.urlsplit(self.path).path[5:], d))

    def guard(self, fn):
        try:
            self.reply(200, fn())
        except ToolError as e:
            self.reply(400, {"error": str(e)})
        except KeyError:
            self.reply(404, {"error": "That session was not found."})
        except (OSError, ValueError, TypeError) as e:
            self.reply(400, {"error": str(e)})

    def events(self):
        q = queue.Queue()
        with app.lock:
            app.listeners.append(q)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b": hello\n\n")
            while True:
                try:
                    out = [q.get(timeout=15)]
                    while not q.empty() and len(out) < 200:
                        out.append(q.get())
                    self.wfile.write("".join(f"data: {x}\n\n" for x in out).encode())
                except queue.Empty:
                    self.wfile.write(b": still here\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            with app.lock:
                app.listeners.remove(q)
            self.close_connection = True


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"      # on Windows, reuse would let two copies share the port


def make(port, data, upstream, workspace):
    """Builds the server without starting it; the tests use this too."""
    global app, term, models, TOKEN
    data.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    key = data / "key"
    if not key.exists():
        key.write_text(secrets.token_urlsafe(32))
        if os.name != "nt":
            key.chmod(0o600)
    TOKEN = key.read_text().strip()
    app = App(data, upstream, workspace)
    if not Path(app.project).is_dir():
        app.project = str(workspace)
    term = Terminal()
    models = Models(app, model_script, vram)
    httpd = Server(("127.0.0.1", port), Handler)
    port = httpd.server_address[1]
    HOSTS.update({f"127.0.0.1:{port}", f"localhost:{port}"})
    return httpd, f"http://127.0.0.1:{port}/open?key={TOKEN}"


def main():
    ap = argparse.ArgumentParser(description="StrataBundle")
    ap.add_argument("--port", type=int, default=8095)
    ap.add_argument("--upstream", default=os.environ.get("POLYSTRATA_URL", "http://127.0.0.1:8080"))
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--no-model", action="store_true", help="do not start the model")
    a = ap.parse_args()
    url = None
    try:
        httpd, url = make(a.port, a.data.resolve(), a.upstream, ROOT / "workspace")
    except OSError:
        key = a.data / "key"
        print(f"Port {a.port} is in use, so StrataBundle is probably already running. Opening it.")
        if key.exists() and not a.no_open:
            webbrowser.open(f"http://127.0.0.1:{a.port}/open?key={key.read_text().strip()}")
        return
    if not a.no_model:
        try:
            print(start_model())
        except ToolError as e:
            print(e)
    threading.Thread(target=watch, daemon=True).start()
    print(f"StrataBundle is running. Open this address if the page does not appear:\n{url}\nPress Ctrl+C to stop.")
    if not a.no_open:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for s in app.sessions.values():
            s.cancel()
        for m in app.mcp.values():
            m.close()
        if models.proc and models.proc.poll() is None:
            models.cancel()            # the download continues next time
        if term.proc:
            term.proc.kill()
        app.browser.close()


if __name__ == "__main__":
    main()
