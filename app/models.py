"""Installed models, the catalog of ones that can be added, and the download job. PolyStrata's setup does the installing."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import tools
from tools import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import install  # noqa: E402

WIN = os.name == "nt"
NOWIN = {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else {}
EXT = ".bat" if WIN else ".sh"

# Runs in PolyStrata's own Python, so the list always fits the installed version.
CATALOG = r"""
import contextlib, io, json, sys
term, vram, what = sys.argv[1], float(sys.argv[2]), sys.argv[3]
sys.path.insert(0, term)
import setup
fams = {k: f for k, f in {**setup.QWEN4_FAMILIES, **setup.FAMILIES}.items()
        if f.get('engine') == 'poly' and f.get('models') and (f.get('windows') or not setup.WIN)}
if what != '-':
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            fam, size, _ = setup.resolve_custom_gguf(what, check=True)
        out = {'family': fam, 'size': size, 'ok': fam in fams, 'title': fams.get(fam, {}).get('title', fam)}
    except (Exception, SystemExit) as e:
        out = {'ok': False, 'why': (buf.getvalue().strip() or str(e))[-600:]}
else:
    ram, hip = setup.ram_gb(), not vram
    if not vram:
        try:
            cards = setup.amd_gpus_win() if setup.WIN else setup.amd_gpus()
            vram = max(float(c.get('vram_gb') or 0) for c in cards)
        except Exception:
            vram = 0
    out = []
    for k, f in fams.items():
        sizes = []
        for n, d in f['models'].items():
            try:
                fits, need = setup.poly_fits(d, ram, vram, hip), setup.poly_ram_need(d, vram)
            except Exception:
                fits, need = None, None
            sizes.append({'size': n, 'about': d.get('about', ''), 'gb': d.get('download_gb'), 'ram': need, 'fits': bool(fits) if vram else None})
        out.append({'family': k, 'title': f['title'], 'by': f.get('by', ''), 'about': f.get('about', ''), 'license': f.get('license') or '',
                    'pictures': bool(f.get('vision')), 'tag': f.get('tag', ''), 'sizes': sizes})
print('@@' + json.dumps(out))
"""


class Models:
    def __init__(self, app, script, vram):
        self.app, self.script, self.vram = app, script, vram      # script() and vram() come from server.py
        self.proc, self.job, self.switching, self.cache = None, None, None, None

    def term(self) -> Path:
        s = self.script()
        if not s:
            raise ToolError("PolyStrata is not installed yet. Close StrataBundle and run the install file in its folder.")
        return s.parent

    def installed(self):
        term, now = self.term(), self.script().stem
        up = {}
        try:
            up = {Path(m["config"]).name: m for m in self.app.get("/api/models")["models"]}
            live = next((n for n, m in up.items() if m["current"]), None)
        except (OSError, ValueError, KeyError, TypeError):
            live = None
        out = []
        for r in sorted(term.glob("run-*" + EXT)):
            key = r.stem[4:]
            try:
                c = json.loads((term / f"strata-{key}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            files = [Path(x) for x in c.get("args", []) if str(x).lower().endswith(".gguf")]
            out.append({"id": key, "name": c.get("display_name") or c.get("model_name") or key, "pictures": bool(c.get("vision")),
                        "missing": any(not f.exists() for f in files),
                        "current": f"strata-{key}.json" == live if live else r.stem == now, "running": f"strata-{key}.json" == live or bool(up and not live and r.stem == now)})
        return out

    def view(self):
        return {"installed": self.installed(), "job": self.job, "switching": self.switching}

    def push(self):
        try:
            self.app.emit("models", models=self.view())
        except ToolError:
            pass

    # ---- switching ----
    def use(self, key):
        m = next((m for m in self.installed() if m["id"] == key), None)
        if not m:
            raise ToolError("That model is not installed.")
        if m["missing"]:
            raise ToolError("Its model file was moved or deleted. Add it again.")
        if not self.app.running.acquire(blocking=False):
            raise ToolError("The model is working on a task. Stop it or wait, then switch.")
        self.switching = m["name"]
        self.push()
        threading.Thread(target=self._use, args=(key, m["name"]), daemon=True).start()

    def _use(self, key, name):
        text = f"Now using {name}."
        try:
            term = self.term()
            try:
                found = self.app.get("/api/models")["models"]
            except (OSError, ValueError, KeyError):
                found = None
            if found is None:
                text = f"{name} will be used the next time the model starts. Press Start model."
            else:
                target = next((x["id"] for x in found if Path(x["config"]).name == f"strata-{key}.json"), None)
                if not target and any(Path(x["config"]).parent == term for x in found):
                    raise ToolError("PolyStrata sees it as the same model as another installed one. Close the model's window, press Use again, then Start model.")
                if not target:
                    raise ToolError("The running model server belongs to another PolyStrata folder. Close its window, then start the model here.")
                self.app.post("/api/models/load", {"model": target}, 600)
            (self.app.data / "engine.json").write_text(json.dumps({"polystrata": str(term.parent), "script": str(term / f"run-{key}{EXT}")}, indent=1),
                                                       encoding="utf-8")
        except (ToolError, OSError, ValueError) as e:
            text = f"Could not switch to {name}: {e}"
        finally:
            self.switching = None
            self.app.running.release()
        self.app.emit("notice", text=text)
        self.push()

    # ---- catalog ----
    def _ask(self, what):
        term = self.term()
        py = term / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
        v = self.vram()
        try:
            r = subprocess.run([str(py), "-c", CATALOG, str(term), str(v[1] / 2**30 if v else 0), what], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=90, cwd=term, env=dict(os.environ, PYTHONUTF8="1"), **NOWIN)
            return json.loads(r.stdout.rsplit("@@", 1)[1])
        except (OSError, subprocess.SubprocessError, IndexError, ValueError):
            raise ToolError("PolyStrata's model list could not be read. This version of PolyStrata may not fit StrataBundle.")

    def catalog(self):
        if not self.cache:
            self.cache = self._ask("-")
        return self.cache

    # ---- adding ----
    def add(self, family, size):
        f = next((f for f in self.catalog() if f["family"] == family), None)
        s = f and next((s for s in f["sizes"] if s["size"] == size), None)
        if not s:
            raise ToolError("That model is not in the list.")
        self._start(f"{f['title']} {size}", ["--family", family, "--model", size])

    def add_file(self, path):
        p = Path(os.path.expanduser(path.strip().strip('"')))
        if not p.is_absolute() or not p.exists() or (p.is_file() and p.suffix.lower() != ".gguf"):
            raise ToolError("Give the full path of a .gguf file, or of the folder that holds all its parts.")
        r = self._ask(str(p))
        if not r["ok"]:
            raise ToolError(r.get("why") or f"PolyStrata runs {r['title']} on a different engine, which StrataBundle does not install.")
        self._start(f"{p.stem} ({r['title']})", ["--custom-gguf", str(p)])

    def _start(self, title, args):
        with self.app.lock:
            if self.proc and self.proc.poll() is None:
                raise ToolError("Another model is being added. Wait for it or cancel it first.")
            term = self.term()
            before = {m["id"] for m in self.installed()}
            cmd, env = install.setup_command(term.parent, ["--context", "32768", *args], term.parent.parent / "PolyStrata-data")
            flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else {"start_new_session": True}
            self.proc = subprocess.Popen([str(c) for c in cmd], cwd=term, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, **flags)
            self.job = {"title": title, "state": "working", "step": "Starting", "percent": None, "log": []}
        threading.Thread(target=self._follow, args=(self.proc, self.job, before), daemon=True).start()
        self.push()

    def _follow(self, p, job, before):
        last, buf = 0.0, b""
        while chunk := p.stdout.read1(8192):
            *lines, buf = re.split(rb"[\r\n]+", buf + chunk)
            for raw in lines:
                line = tools.ANSI.sub("", raw.decode("utf-8", "replace")).strip()
                if not line:
                    continue
                m = re.search(r"([\d.]+) / ([\d.]+) ([GM]B) \((\d+)%\)", line)
                if m:
                    job.update(step=line.split(":")[0][:80], percent=int(m.group(4)), amount=f"{m.group(1)} of {m.group(2)} {m.group(3)}")
                else:
                    s = re.match(r"=== Step \d+: (.*?) ===", line)
                    if s:
                        job.update(step=s.group(1)[:1].upper() + s.group(1)[1:], percent=None, amount="")
                    job["log"] = (job["log"] + [line[:300]])[-60:]
            if time.time() - last > .4:
                last = time.time()
                self.app.emit("modeljob", job=job)
        code = p.wait()
        if job["state"] == "working":
            new = [m for m in self.installed() if m["id"] not in before]
            job["state"] = "done" if code == 0 else "failed"
            job["step"] = ((f"Installed. Press Use to switch to {new[0]['name']}." if new else "This model is already installed.") if code == 0 else
                           "There is no ready-made engine for this graphics card, or it could not be downloaded." if code == 77 else
                           "It did not finish. The reason is at the end of the details. Adding it again continues the download.")
        self.push()

    def cancel(self):
        p = self.proc
        if not p or p.poll() is not None:
            self.job = None
            return self.push()
        self.job.update(state="stopped", step="Stopped. Adding it again continues the download.")
        if WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, **NOWIN)
        else:
            os.killpg(p.pid, 15)
