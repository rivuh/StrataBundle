"""Drives a separate Edge or Chrome window over the DevTools protocol, with a minimal WebSocket client."""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from tools import ToolError, clip


def find_browser() -> str | None:
    paths = [os.path.join(os.environ.get(v, ""), p) for v in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData")
             for p in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")] if os.name == "nt" else [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    for p in paths:
        if os.path.isfile(p):
            return p
    return next(filter(None, map(shutil.which, ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"))), None)


class WS:
    def __init__(self, host: str, port: int, path: str):
        self.s = socket.create_connection((host, port), 10)
        self.s.settimeout(30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        self.f = self.s.makefile("rb")
        if b"101" not in self.f.readline():
            raise ToolError("The browser refused the connection.")
        while self.f.readline().strip():
            pass

    def send(self, data: bytes, op=1):
        n, mask = len(data), os.urandom(4)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else
                                     b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n))
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _exact(self, n):
        b = self.f.read(n)
        if len(b) < n:
            raise OSError("closed")
        return b

    def recv(self) -> bytes:
        msg = b""
        while True:
            a, b = self._exact(2)
            n = b & 127
            if n > 125:
                n = struct.unpack(">H" if n == 126 else ">Q", self._exact(2 if n == 126 else 8))[0]
            data = self._exact(n)
            op = a & 15
            if op == 8:
                raise OSError("closed")
            if op == 9:
                self.send(data, 10)
            elif op in (0, 1, 2):
                msg += data
                if a & 0x80:
                    return msg


READ_JS = r"""(()=>{let n=0;const out=[];document.querySelectorAll('[data-sb]').forEach(e=>e.removeAttribute('data-sb'));
for(const e of document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=button]')){
 const r=e.getBoundingClientRect();if(!r.width||!r.height)continue;if(++n>60)break;e.dataset.sb=n;
 out.push(n+'. '+(e.tagName=='A'?'link':e.type||e.tagName.toLowerCase())+' '+(e.innerText||e.ariaLabel||e.placeholder||e.name||e.value||'').trim().replace(/\s+/g,' ').slice(0,70))}
return JSON.stringify({url:location.href,title:document.title,text:document.body?document.body.innerText.slice(0,6000):'',items:out})})()"""


SEARCH_JS = r"""JSON.stringify([...document.querySelectorAll('article[data-testid=result]')].slice(0,6).map(a=>{
const l=a.querySelector('[data-testid=result-title-a]'),s=a.querySelector('[data-result=snippet]');
return l?l.innerText+'\n'+l.href+'\n'+(s?s.innerText:''):''}).filter(Boolean))"""


class Browser:
    def __init__(self, profile: Path):
        self.profile, self.ws, self.proc, self.n = profile, None, None, 0

    def _start(self):
        if self.ws and self.proc.poll() is None:
            return
        exe = find_browser()
        if not exe:
            raise ToolError("No Edge or Chrome was found on this PC.")
        self.profile.mkdir(parents=True, exist_ok=True)
        portfile = self.profile / "DevToolsActivePort"
        portfile.unlink(missing_ok=True)
        extra = ["--headless=new"] if os.environ.get("SB_HEADLESS") else []
        self.proc = subprocess.Popen([exe, "--remote-debugging-port=0", f"--user-data-dir={self.profile}",
                                      "--no-first-run", "--no-default-browser-check", "--window-size=1200,850", *extra, "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            time.sleep(0.25)
            try:
                port = int(portfile.read_text().splitlines()[0])
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=3))
                tab = next(t for t in tabs if t["type"] == "page")
                self.ws = WS("127.0.0.1", port, "/devtools/page/" + tab["id"])
                self.call("Page.enable")
                return
            except (OSError, ValueError, IndexError, StopIteration):
                continue
        raise ToolError("The browser did not start.")

    def call(self, method, **params):
        self.n += 1
        try:
            self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}).encode())
            while True:
                m = json.loads(self.ws.recv())
                if m.get("id") == self.n:
                    if "error" in m:
                        raise ToolError(m["error"].get("message", "browser error"))
                    return m["result"]
        except OSError:
            self.ws = None
            raise ToolError("The browser window was closed or stopped answering. Open the page again.")

    def js(self, code):
        r = self.call("Runtime.evaluate", expression=code, returnByValue=True)
        if "exceptionDetails" in r:
            raise ToolError("The page raised an error for that action.")
        return r["result"].get("value")

    def settle(self):
        time.sleep(0.5)
        for _ in range(40):
            if self.js("document.readyState") == "complete":
                return
            time.sleep(0.25)

    def label(self, target: int) -> str:
        if not self.ws:
            raise ToolError("No page is open. Use action open first.")
        return self.js("(e=>e?(e.innerText||e.ariaLabel||e.placeholder||e.name||e.tagName).trim().slice(0,60)+' on '+location.host:'')"
                       f"(document.querySelector('[data-sb=\"{int(target)}\"]'))") or ""

    def act(self, action: str, url="", target=0, text="") -> tuple[str, str, str]:
        """Returns text for the model, the address, and a JPEG as base64."""
        if action == "open":
            self._start()
            r = self.call("Page.navigate", url=url)
            if r.get("errorText"):
                raise ToolError("The page did not load: " + r["errorText"])
        elif not self.ws:
            raise ToolError("No page is open. Use action open first.")
        elif action in ("click", "type"):
            el = f"document.querySelector('[data-sb=\"{int(target)}\"]')"
            if not self.js(f"!!{el}"):
                raise ToolError("No item with that number. Use action read to list them again.")
            if action == "click":
                self.js(f"{el}.scrollIntoView({{block:'center'}});{el}.click()")
            else:
                self.js(f"{el}.focus();{el}.select&&{el}.select()")
                self.call("Input.insertText", text=text.rstrip("\n"))
                if text.endswith("\n"):
                    for t in ("keyDown", "keyUp"):
                        self.call("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13,
                                  **({"text": "\r"} if t == "keyDown" else {}))
        elif action != "read":
            raise ToolError("action must be open, read, click or type.")
        self.settle()
        d = json.loads(self.js(READ_JS))
        shot = self.call("Page.captureScreenshot", format="jpeg", quality=60)["data"]
        return clip(f"{d['title']}\n{d['url']}\n\n{d['text']}\n\nItems you can click or type in:\n" + "\n".join(d["items"])), d["url"], shot

    def search(self, query: str) -> tuple[str, str, str]:
        """Searches in the visible window, so the user can answer a "prove you are human" check if the site shows one."""
        text, url, shot = self.act("open", url="https://duckduckgo.com/?" + urllib.parse.urlencode({"q": query}))
        for _ in range(20):
            found = json.loads(self.js(SEARCH_JS))
            if found:
                return "\n\n".join(found), url, self.call("Page.captureScreenshot", format="jpeg", quality=60)["data"]
            time.sleep(0.4)
        if re.search(r"made by a human|anomaly|captcha", text + self.js("document.body.innerText"), re.I):
            raise ToolError("The search site wants to check that a person is searching. Ask the user to complete the check in the "
                            "browser window, then search again.")
        return text, url, shot

    def close(self):
        if self.ws:
            try:
                self.call("Browser.close")
            except ToolError:
                pass
            self.ws = None
