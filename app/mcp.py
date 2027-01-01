"""A small MCP client for servers that talk over stdin and stdout."""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading

from tools import ToolError, clip


class McpServer:
    def __init__(self, name: str, command: list[str], env: dict | None = None):
        self.name, self.tools, self.n = name, [], 0
        self.lock, self.wait = threading.Lock(), {}
        exe = shutil.which(command[0])
        if not exe:
            raise ToolError(f"Command not found: {command[0]}")
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.p = subprocess.Popen([exe, *command[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=dict(os.environ, **(env or {})), **flags)
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "stratabundle", "version": "0.1"}}, 60)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.tools = self.call("tools/list", {}, 30).get("tools", [])
        except ToolError:
            self.close()
            raise

    def _send(self, obj):
        try:
            with self.lock:
                self.p.stdin.write(json.dumps(obj).encode() + b"\n")
                self.p.stdin.flush()
        except OSError:
            raise ToolError(f"The MCP server {self.name} stopped.")

    def _read(self):
        for line in self.p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if "method" in m and "id" in m:         # the server asks us something we do not offer
                try:
                    self._send({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported"}})
                except ToolError:
                    pass
            elif m.get("id") in self.wait:
                self.wait[m["id"]].put(m)
        for q in list(self.wait.values()):
            q.put({"error": {"message": "the server stopped"}})

    def call(self, method, params, timeout=120):
        with self.lock:
            self.n += 1
            i = self.n
        q = self.wait[i] = queue.Queue()
        try:
            self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
            m = q.get(timeout=timeout)
        except queue.Empty:
            raise ToolError(f"The MCP server {self.name} did not answer in {timeout} seconds.")
        finally:
            self.wait.pop(i, None)
        if "error" in m:
            raise ToolError(f"{self.name}: {m['error'].get('message', 'error')}")
        return m.get("result") or {}

    def run(self, tool, args):
        r = self.call("tools/call", {"name": tool, "arguments": args})
        text = "\n".join(c.get("text") or f"[{c.get('type')}]" for c in r.get("content", []))
        if r.get("isError"):
            raise ToolError(clip(text))
        return clip(text)

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
