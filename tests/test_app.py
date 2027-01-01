"""Run with: python -m unittest discover tests"""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import perms  # noqa: E402
import server  # noqa: E402
import tools  # noqa: E402
from tools import ToolError  # noqa: E402

FAKE_MCP = r'''
import sys,json
for l in sys.stdin:
    m=json.loads(l)
    if "id" not in m: continue
    r={"initialize":{"protocolVersion":"2025-06-18","capabilities":{}},"tools/list":{"tools":[{"name":"add","inputSchema":{"type":"object"}}]}}.get(m["method"])
    if r is None: a=m["params"]["arguments"]; r={"content":[{"type":"text","text":str(a["a"]+a["b"])}]}
    print(json.dumps({"jsonrpc":"2.0","id":m["id"],"result":r}),flush=True)
'''


class Rules(unittest.TestCase):
    def d(self, mode, tool, arg, rules=(), outside=False):
        return perms.decide(mode, list(rules), tool, arg, outside)

    def test_modes(self):
        self.assertEqual(self.d("ask", "Read", "a"), "allow")
        self.assertEqual(self.d("ask", "Edit", "a"), "ask")
        self.assertEqual(self.d("edits", "Edit", "a"), "allow")
        self.assertEqual(self.d("edits", "Run", "ls"), "ask")
        self.assertEqual(self.d("plan", "Edit", "a", [["allow", "Edit(*)"]]), "plan")
        self.assertEqual(self.d("plan", "Run", "ls"), "plan")
        self.assertEqual(self.d("auto", "Run", "ls"), "allow")

    def test_deny_wins_and_sees_every_part(self):
        r = [["allow", "Run(*)"], ["deny", "Run(rm -rf *)"]]
        for c in ("rm -rf x", "RM  -rf x", "ls && rm -rf x", "ls; rm -rf x", "ls\nrm -rf x"):
            self.assertEqual(self.d("auto", "Run", c, r), "deny", c)

    def test_wildcard_allow_cannot_be_smuggled(self):
        r = [["allow", "Run(git status*)"]]
        self.assertEqual(self.d("ask", "Run", "git status -s", r), "allow")
        for c in ("git status; del x", "git status && x", "git status | x", "git status $(x)", "git status `x`", "git status > f", "git status\nx", "git status & x"):
            self.assertEqual(self.d("ask", "Run", c, r), "ask", c)

    def test_exact_allow(self):
        r = [["allow", "Run(a | b > c)"]]
        self.assertEqual(self.d("ask", "Run", "a | b > c", r), "allow")
        self.assertEqual(self.d("ask", "Run", "a | b > d", r), "ask")

    def test_outside_always_asks(self):
        r = [["allow", "Read(*)"], ["allow", "Edit(*)"]]
        for mode in ("ask", "edits", "auto"):
            self.assertEqual(self.d(mode, "Read", "C:/x", r, True), "ask")
        self.assertEqual(self.d("ask", "Read", "C:/x", [["allow", "Read(C:/x)"]], True), "allow")


class Files(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()

    def test_paths(self):
        p = self.dir / "proj"
        p.mkdir()
        self.assertFalse(tools.resolve(p, "a/b.txt")[1])
        self.assertTrue(tools.resolve(p, "../x")[1])
        self.assertTrue(tools.resolve(p, str(self.dir / "projother"))[1])
        with self.assertRaises(ToolError):
            tools.resolve(p, "../data/key", self.dir / "data")

    def test_edit_keeps_windows_line_ends(self):
        f = self.dir / "a.txt"
        f.write_bytes(b"one\r\ntwo\r\nthree\r\n")
        tools.write_text(f, tools.plan_edit(f, "one\ntwo", "1\n2")[1])
        self.assertEqual(f.read_bytes(), b"1\r\n2\r\nthree\r\n")
        for bad in ("nope", "e"):
            with self.assertRaises(ToolError):
                tools.plan_edit(f, bad, "x") if bad == "nope" else tools.plan_edit(f, "\n", "x")

    def test_private_addresses_refused(self):
        for u in ("http://127.0.0.1:8095/", "http://localhost/", "http://192.168.1.1/", "http://[::1]/", "file:///etc/passwd"):
            with self.assertRaises(ToolError, msg=u):
                tools.check_public(u)

    def test_command_output_code_and_folder(self):
        (self.dir / "sub").mkdir()
        out = []
        p = tools.Proc("echo héllo; cd sub", self.dir, out.append, track_cwd=True)
        code, _ = p.wait(30, threading.Event())
        self.assertEqual((code, "".join(out).strip()), (0, "héllo"))
        self.assertEqual(Path(p.new_cwd).resolve(), self.dir / "sub")
        out.clear()
        code, _ = tools.Proc(f'& "{sys.executable}" -c "import sys;sys.stderr.write(\'bad\');sys.exit(3)"' if tools.WIN else "echo bad >&2; exit 3",
                             self.dir, out.append).wait(30, threading.Event())
        self.assertEqual((code, "".join(out).strip()), (3, "bad"))

    @unittest.skipUnless(tools.WIN, "PowerShell only")
    def test_powershell_tables_are_not_lost(self):
        (self.dir / "seen.txt").write_text("x")
        out = []
        code, _ = tools.Proc("Get-ChildItem | Select-Object Name", self.dir, out.append).wait(30, threading.Event())
        self.assertIn("seen.txt", "".join(out))
        self.assertNotIn("SBCWD", "".join(out))
        self.assertEqual(code, 0)

    def test_memory_reading(self):
        used, total = server.ram()
        self.assertTrue(0 < used < total)

    def test_command_timeout(self):
        t = time.time()
        _, why = tools.Proc("sleep 30", self.dir, lambda x: None).wait(1, threading.Event())
        self.assertEqual(why, "timeout")
        self.assertLess(time.time() - t, 10)


class Fake(BaseHTTPRequestHandler):
    """Stands in for PolyStrata: plays back self.script, one entry per request."""
    script, seen = [], []

    def log_message(self, *a):
        pass

    def do_POST(self):
        Fake.seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        step = Fake.script.pop(0)
        self.send_response(200)
        self.end_headers()
        if step == "hang":
            while True:
                try:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    time.sleep(.1)
                except OSError:
                    return
        if isinstance(step, str):
            deltas, fin = [{"reasoning_content": "hm"}, {"content": step[:3]}, {"content": step[3:]}], "stop"
        else:
            raw = step[1] if isinstance(step[1], str) else json.dumps(step[1])
            deltas = [{"tool_calls": [{"index": 0, "id": "c%d" % len(Fake.seen), "function": {"name": step[0], "arguments": ""}}]},
                      {"tool_calls": [{"index": 0, "function": {"arguments": raw[:4]}}]}, {"tool_calls": [{"index": 0, "function": {"arguments": raw[4:]}}]}]
            fin = "tool_calls"
        for d in deltas:
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": d}]}).encode() + b"\n\n")
        self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": fin}], "usage": {"total_tokens": 99}}).encode() + b"\n\ndata: [DONE]\n\n")


class Agent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name).resolve()
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        cls.fake.daemon_threads = True
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        cls.httpd, url = server.make(0, cls.root / "data", f"http://127.0.0.1:{cls.fake.server_address[1]}", cls.root / "proj")
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.port = cls.httpd.server_address[1]
        cls.proj = cls.root / "proj"

    @classmethod
    def tearDownClass(cls):
        for m in server.app.mcp.values():
            m.close()
        cls.httpd.shutdown()
        cls.fake.shutdown()
        cls.httpd.server_close()
        cls.fake.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        Fake.script, Fake.seen = [], []
        server.app.rules = [list(r) for r in perms.DEFAULT_RULES]
        server.app.mode = "ask"

    def req(self, method, path, body=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        head = {"Cookie": "stratabundle=" + server.TOKEN, "Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in h.items()}}
        c.request(method, path, json.dumps(body) if body is not None else None, head)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw) if raw[:1] in b"{[" else raw

    def start(self, *script, text="go"):
        Fake.script = list(script)
        sid = self.req("POST", "/api/new", {})[1]["id"]
        self.assertEqual(self.req("POST", "/api/send", {"sid": sid, "text": text})[0], 200)
        return server.app.session(sid)

    def until(self, fn):
        for _ in range(400):
            v = fn()
            if v:
                return v
            time.sleep(.05)
        self.fail("timed out")

    def ask(self, s, answer):
        it = self.until(lambda: next((i for i in s.items if i.get("status") == "ask"), None))
        self.req("POST", "/api/answer", {"sid": s.id, "id": it["id"], "answer": answer})
        self.until(lambda: it["status"] != "ask")
        return it

    def done(self, s):
        self.until(lambda: not s.busy and not server.app.running.locked())

    def test_only_the_signed_in_browser_gets_in(self):
        self.assertEqual(self.req("GET", "/api/state", Cookie="")[0], 403)
        self.assertEqual(self.req("GET", "/api/state", Cookie="stratabundle=wrong")[0], 403)
        self.assertEqual(self.req("POST", "/api/term", {"cmd": "x"}, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.req("GET", "/", Host="evil.example")[0], 421)
        self.assertEqual(self.req("GET", "/open?key=no", Cookie="")[0], 403)
        self.assertEqual(self.req("GET", "/api/state")[0], 200)
        self.assertEqual(self.req("GET", "/../server.py")[0], 404)
        self.assertEqual(self.req("GET", "/api/file?path=../data/key")[0], 400)

    def test_edit_approve_undo(self):
        (self.proj / "a.py").write_text("x = 1\n")
        s = self.start(("edit_file", {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}), "Done.")
        it = self.ask(s, "once")
        self.assertIn(["+", "x = 2"], it["diff"])
        self.done(s)
        self.assertEqual((self.proj / "a.py").read_text(), "x = 2\n")
        self.assertEqual(Fake.seen[1]["messages"][-1]["role"], "tool")
        path = next(iter(s.changes))
        (self.proj / "a.py").write_text("mine\n")
        self.assertFalse(self.req("POST", "/api/undo", {"sid": s.id, "path": path})[1]["ok"])
        self.assertEqual((self.proj / "a.py").read_text(), "mine\n")
        self.assertTrue(self.req("POST", "/api/undo", {"sid": s.id, "path": path, "force": True})[1]["ok"])
        self.assertEqual((self.proj / "a.py").read_text(), "x = 1\n")

    def test_undo_removes_a_new_file(self):
        s = self.start(("write_file", {"path": "new/n.txt", "content": "hi"}), "ok")
        self.ask(s, "once")
        self.done(s)
        self.assertTrue((self.proj / "new/n.txt").exists())
        s.undo(next(iter(s.changes)))
        self.assertFalse((self.proj / "new/n.txt").exists())

    def test_deny_and_deny_rule(self):
        s = self.start(("write_file", {"path": "no.txt", "content": "hi"}), ("run_command", {"command": "echo a; rm -rf zzz"}), "ok")
        self.ask(s, "no")
        self.done(s)
        self.assertFalse((self.proj / "no.txt").exists())
        self.assertIn("said no", Fake.seen[1]["messages"][-1]["content"])
        self.assertIn("deny rule", Fake.seen[2]["messages"][-1]["content"])

    def test_always_adds_rule(self):
        s = self.start(("run_command", {"command": "echo hi"}), ("run_command", {"command": "echo hi"}), "ok")
        self.ask(s, "always")
        self.done(s)
        self.assertIn(["allow", "Run(echo hi)"], server.app.rules)
        self.assertIn("hi", Fake.seen[2]["messages"][-1]["content"])

    def test_plan_mode_and_own_data(self):
        server.app.mode = "plan"
        s = self.start(("write_file", {"path": "p.txt", "content": "x"}), ("read_file", {"path": str(self.root / "data/key")}), "1. Plan")
        self.done(s)
        self.assertFalse((self.proj / "p.txt").exists())
        self.assertIn("off limits", Fake.seen[2]["messages"][-1]["content"])
        self.assertEqual(s.items[-1]["kind"], "plan")

    def test_bad_calls_do_not_break_the_run(self):
        s = self.start(("read_file", '{"path": "a'), ("nonsense", {}), ("read_file", {"path": "missing"}), "ok")
        self.done(s)
        self.assertEqual(s.items[-1]["text"], "ok")
        for m in Fake.seen[-1]["messages"]:
            for c in m.get("tool_calls", []):
                json.loads(c["function"]["arguments"])

    def test_stop_while_asking_and_while_generating(self):
        s = self.start(("run_command", {"command": "echo no"}), "later")
        self.until(lambda: any(i.get("status") == "ask" for i in s.items))
        self.req("POST", "/api/stop", {"sid": s.id})
        self.done(s)
        self.assertEqual(s.messages[-1]["role"], "tool")
        Fake.script = ["hang"]
        self.req("POST", "/api/send", {"sid": s.id, "text": "again"})
        self.until(lambda: len(Fake.seen) == 2)
        t = time.time()
        self.req("POST", "/api/stop", {"sid": s.id})
        self.done(s)
        self.assertLess(time.time() - t, 3)

    def test_long_session_is_compacted(self):
        s = self.start("First.")
        self.done(s)
        s.messages = [m for i in range(12) for m in ({"role": "user", "content": "u" * 9000}, {"role": "assistant", "content": "a"})]
        Fake.script = ["SUMMARY", "After."]
        self.req("POST", "/api/send", {"sid": s.id, "text": "latest wish"})
        self.done(s)
        self.assertEqual(s.items[-1]["text"], "After.")
        last = Fake.seen[-1]["messages"][1]["content"]
        self.assertIn("SUMMARY", last)
        self.assertIn("latest wish", last)

    def test_terminal_remembers_folder_and_takes_input(self):
        (self.proj / "deep").mkdir(exist_ok=True)
        self.req("POST", "/api/term", {"cmd": "cd deep"})
        self.until(lambda: server.term.proc is None)
        self.assertEqual(server.term.cwd.resolve(), self.proj / "deep")
        import queue
        q = queue.Queue()
        server.app.listeners.append(q)
        call = "& " if tools.WIN else ""
        self.req("POST", "/api/term", {"cmd": f"{call}\"{sys.executable}\" -c \"print('got '+input())\""})
        time.sleep(1)
        self.req("POST", "/api/term", {"cmd": "abc"})
        self.until(lambda: server.term.proc is None)
        server.app.listeners.remove(q)
        self.assertIn("got abc", "".join(json.loads(x).get("text", "") for x in q.queue))

    def test_pictures(self):
        u = "data:image/png;base64,iVBORw0KGgo="
        Fake.script = ["A cat."]
        sid = self.req("POST", "/api/new", {})[1]["id"]
        self.assertEqual(self.req("POST", "/api/send", {"sid": sid, "text": "", "images": ["http://x/y.png"]})[0], 400)
        self.assertEqual(self.req("POST", "/api/send", {"sid": sid, "text": "what is this", "images": [u]})[0], 200)
        s = server.app.session(sid)
        self.done(s)
        self.assertEqual(Fake.seen[0]["messages"][1]["content"][1]["image_url"]["url"], u)
        s.messages[0]["content"][1]["image_url"]["url"] = u + "A" * 900000
        self.assertLess(s._size(), 5000)

    def test_memory(self):
        s = self.start(("remember", {"text": "Likes tea"}), "ok")
        self.ask(s, "once")
        self.done(s)
        self.assertEqual(server.app.memory, ["Likes tea"])
        self.assertIn("Likes tea", Fake.seen[1]["messages"][0]["content"])
        self.req("POST", "/api/forget", {"index": 0})
        self.assertEqual(server.app.memory, [])

    def test_models(self):
        import models
        term = self.root / "PolyStrata" / "terminal"
        term.mkdir(parents=True)
        gguf = self.root / "m.gguf"
        gguf.write_text("x")
        for k in ("a", "b"):
            (term / f"run-{k}{models.EXT}").write_text("")
            (term / f"strata-{k}.json").write_text(json.dumps({"display_name": k.upper(), "args": ["--model", str(gguf if k == "a" else self.root / "gone.gguf")]}))
        now = term / f"run-a{models.EXT}"
        m = models.Models(server.app, lambda: now, lambda: None)
        got = {x["id"]: x for x in m.installed()}
        self.assertTrue(got["a"]["current"] and not got["a"]["missing"] and got["b"]["missing"])
        for bad in ("b", "zzz"):
            with self.assertRaises(ToolError):
                m.use(bad)
        with server.app.running, self.assertRaises(ToolError):
            m.use("a")
        m.use("a")                                   # the model server is off: remembered for the next start
        self.until(lambda: not m.switching and not server.app.running.locked())
        self.assertEqual(json.loads((server.app.data / "engine.json").read_text())["script"], str(now))
        for bad in ("relative.gguf", str(self.root / "no.gguf"), str(now)):
            with self.assertRaises(ToolError):
                m.add_file(bad)
        code = "import sys;print('=== Step 5: downloading X ===');sys.stdout.write('  X: 1.50 / 3.00 GB (50%%)\\r');sys.stdout.flush();print();sys.exit(%d)"
        for rc, state in ((0, "done"), (1, "failed"), (77, "failed")):
            with unittest.mock.patch.object(models.install, "setup_command", lambda *a, **k: ([sys.executable, "-c", code % rc], dict(os.environ))):
                m._start("X", [])
            self.until(lambda: m.job["state"] != "working")
            self.assertEqual((m.job["state"], m.job["percent"], m.job["amount"]), (state, 50, "1.50 of 3.00 GB"))

    def test_mcp(self):
        f = self.root / "m.py"
        f.write_text(FAKE_MCP)
        self.assertEqual(self.req("POST", "/api/mcp", {"name": "calc", "command": f'"{sys.executable}" "{f}"'})[0], 200)
        self.until(lambda: "calc" in server.app.mcp)
        s = self.start(("mcp__calc__add", {"a": 2, "b": 3}), "ok")
        self.ask(s, "once")
        self.done(s)
        self.assertEqual(Fake.seen[1]["messages"][-1]["content"], "5")
        self.req("POST", "/api/mcp", {"name": "calc", "remove": True})

    def test_session_survives_restart(self):
        s = self.start("Hello there.", text="keep me")
        self.done(s)
        server.app.sessions.clear()
        v = self.req("GET", "/api/session?sid=" + s.id)[1]
        self.assertEqual([i["kind"] for i in v["items"]], ["me", "think", "say"])
        self.assertEqual(v["title"], "keep me")


if __name__ == "__main__":
    unittest.main()
