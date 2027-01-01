"""The agent's file, command and web tools. Standard library only."""
from __future__ import annotations

import base64
import difflib
import ipaddress
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

WIN = os.name == "nt"
SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "target", "dist"}
MAX_OUT = 9000            # characters of one tool result; the model has a small context
MAX_FILE = 2_000_000
ANSI = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07]*(\x07|\x1b\\)|[@-_])")


class ToolError(Exception):
    pass


def clip(text: str, limit: int = MAX_OUT) -> str:
    if len(text) <= limit:
        return text
    a, b = limit * 2 // 3, limit // 3
    return f"{text[:a]}\n[... {len(text) - a - b} characters left out ...]\n{text[-b:]}"


# ---- files -----------------------------------------------------------------
def resolve(project: Path, path: str, blocked: Path | None = None) -> tuple[Path, bool, str]:
    """Real path, whether it is outside the project, and the name used in rules and on screen."""
    project = project.resolve()
    p = Path(os.path.expanduser(path or "."))
    p = (p if p.is_absolute() else project / p).resolve()
    if blocked and (p == blocked or blocked in p.parents):
        raise ToolError("That folder holds StrataBundle's own data and is off limits.")
    inside = p == project or project in p.parents
    return p, not inside, (p.relative_to(project).as_posix() if inside else str(p))


def read_text(p: Path) -> str:
    if not p.is_file():
        raise ToolError(f"No such file: {p}")
    if p.stat().st_size > MAX_FILE:
        raise ToolError("The file is over 2 MB. Search it instead of reading it.")
    try:
        return p.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError("Not a UTF-8 text file.")


def write_text(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".sbtmp")
    tmp.write_bytes(text.encode("utf-8"))
    if p.exists():
        shutil.copymode(p, tmp)
    os.replace(tmp, p)


def read_file(p: Path, offset: int = 1, limit: int = 400) -> str:
    lines = read_text(p).splitlines()
    offset, limit = max(1, offset), max(1, min(limit, 2000))
    part, used = [], 0
    for line in lines[offset - 1:offset - 1 + limit]:
        used += len(line) + 1
        if used > MAX_OUT and part:
            break
        part.append(line[:2000])
    end = offset - 1 + len(part)
    more = f"\n[lines {offset} to {end} of {len(lines)}; use offset={end + 1} for more]" if end < len(lines) else ""
    return "\n".join(part) + more


def walk(root: Path):
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP)
        for n in sorted(names):
            yield Path(d) / n


def list_files(root: Path, pattern: str = "") -> str:
    if not root.is_dir():
        raise ToolError(f"No such folder: {root}")
    out = []
    for f in walk(root):
        rel = f.relative_to(root).as_posix()
        if not pattern or Path(rel).match(pattern):
            out.append(rel)
        if len(out) >= 300:
            out.append("[stopped at 300 files; narrow the pattern]")
            break
    return "\n".join(out) or "No files."


def search_files(root: Path, pattern: str) -> str:
    try:
        rx = re.compile(pattern, re.I)
    except re.error:
        rx = re.compile(re.escape(pattern), re.I)
    out, base, end = [], root if root.is_dir() else root.parent, time.time() + 15
    for f in (walk(root) if root.is_dir() else [root]):
        if time.time() > end:
            out.append("[stopped after 15 seconds]")
            break
        try:
            text = read_text(f)
        except (ToolError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if rx.search(line[:2000]):
                out.append(f"{f.relative_to(base).as_posix()}:{i}: {line.strip()[:200]}")
        if len(out) >= 100:
            out = out[:100] + ["[stopped at 100 matches]"]
            break
    return clip("\n".join(out)) or "No matches."


def plan_edit(p: Path, old: str, new: str) -> tuple[str, str]:
    text = read_text(p)
    if not old:
        raise ToolError("old_text is empty. Use write_file to create a file.")
    if "\r\n" in text:
        old, new = (s.replace("\r\n", "\n").replace("\n", "\r\n") for s in (old, new))
    n = text.count(old)
    if n != 1:
        raise ToolError("old_text was not found. Read the file again and copy it exactly." if n == 0 else
                        f"old_text appears {n} times. Include more lines so it is unique.")
    return text, text.replace(old, new)


def diff(before: str | None, after: str | None) -> list[list[str]]:
    a, b = (before or "").splitlines(), (after or "").splitlines()
    out = []
    for line in list(difflib.unified_diff(a, b, lineterm="", n=3))[2:]:
        out.append(["@", ""] if line.startswith("@@") else [line[:1], line[1:]])
    return out[:1500]


# ---- commands --------------------------------------------------------------
def shell_name() -> str:
    if WIN:
        return "PowerShell"
    return Path(os.environ.get("SHELL") or "/bin/bash").name


CWD_MARK = "\x02SBCWD:"


def _argv(cmd: str, track_cwd: bool) -> list[str]:
    if WIN:
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        script = ("$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  "if($PSStyle){$PSStyle.OutputRendering='PlainText'}\n" + cmd +
                  "\n$sbOk=$?;$sbCode=$LASTEXITCODE\n")
        # The exit code travels in the marker: ending with `exit` would drop table output still being formatted.
        script += ("if($sbOk){$sbCode=0}elseif(!$sbCode){$sbCode=1}\n"
                   "[Console]::Out.WriteLine([char]2+'SBCWD:'+$sbCode+'|'+(Get-Location -PSProvider FileSystem).Path)\n")
        return [exe, "-NoLogo", "-NoProfile", "-OutputFormat", "Text", "-EncodedCommand",
                base64.b64encode(script.encode("utf-16-le")).decode()]
    sh = os.environ.get("SHELL") or "/bin/bash"
    if Path(sh).name not in ("bash", "zsh", "sh", "dash", "ksh"):
        sh = "/bin/sh"
    if track_cwd:
        cmd += "\nsb_code=$?; printf '\\002SBCWD:%s|%s\\n' $sb_code \"$PWD\"; exit $sb_code"
    return [sh, "-c", cmd]


class Proc:
    """One running command. Output goes to on_output as it arrives."""

    def __init__(self, cmd: str, cwd: Path, on_output, track_cwd=False, stdin=False):
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else {"start_new_session": True}
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", NO_COLOR="1", GIT_PAGER="cat", PAGER="cat")
        self.p = subprocess.Popen(_argv(cmd, track_cwd), cwd=cwd, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT,
                                  stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, **flags)
        self.new_cwd = self.code = None
        self._on = on_output
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        import codecs
        dec, hold = codecs.getincrementaldecoder("utf-8")("replace"), ""
        while True:
            chunk = self.p.stdout.read1(8192)
            text = hold + dec.decode(chunk, final=not chunk)
            hold = ""
            at = text.find("\x02")
            if at >= 0:
                if "\n" not in text[at:] and chunk:
                    text, hold = text[:at], text[at:]
                else:
                    m = re.search(re.escape(CWD_MARK) + r"(-?\d+)\|([^\r\n]*)\r?\n?", text)
                    if m:
                        self.code, self.new_cwd = int(m.group(1)), m.group(2)
                        text = text[:m.start()] + text[m.end():]
            text = ANSI.sub("", text).replace("\r\n", "\n")
            if text:
                self._on(text)
            if not chunk:
                return

    def write(self, text: str):
        try:
            self.p.stdin.write(text.encode())
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass

    def kill(self):
        if self.p.poll() is not None:
            return
        try:
            if WIN:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.p.pid)], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(self.p.pid, signal.SIGKILL)
        except OSError:
            self.p.kill()

    def wait(self, timeout: float, stop: threading.Event) -> tuple[int | None, str]:
        end = time.time() + timeout
        why = ""
        while self.p.poll() is None:
            if stop.is_set() or time.time() > end:
                why = "stopped" if stop.is_set() else "timeout"
                self.kill()
                break
            time.sleep(0.05)
        self.reader.join(3)       # a background child may keep the pipe open; do not wait for it
        return self.p.poll() if self.code is None or why else self.code, why


# ---- web -------------------------------------------------------------------
UA = "Mozilla/5.0 (compatible; StrataBundle)"


def check_public(url: str) -> None:
    """Only public web addresses: a page must not steer the agent to services on this PC or network."""
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError("Only http and https addresses work.")
    try:
        found = {i[4][0] for i in socket.getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError) as e:
        raise ToolError(f"Could not find {u.hostname}: {e}")
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise ToolError("That address is on this PC or a private network, so it is refused.")


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str) -> tuple[str, str]:
    check_public(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    try:
        with urllib.request.build_opener(_Redirect).open(req, timeout=20) as r:
            kind, charset, raw = r.headers.get_content_type(), r.headers.get_content_charset(), r.read(3_000_000)
    except urllib.error.HTTPError as e:
        raise ToolError(f"The site answered with error {e.code}.")
    except OSError as e:
        why = getattr(e, "reason", e)
        if not (WIN and isinstance(why, ssl.SSLCertVerificationError)):
            raise ToolError(f"Could not load the page: {why}")
        kind, charset, raw = _curl(url)
    if not (kind.startswith("text/") or kind.endswith(("json", "xml"))):
        raise ToolError(f"The page is {kind or 'of an unknown type'}, not text.")
    try:
        return raw.decode(charset or "utf-8", "replace"), kind
    except LookupError:
        return raw.decode("utf-8", "replace"), kind


def _curl(url: str) -> tuple[str, str | None, bytes]:
    """Windows' own curl checks certificates with the full Windows list, which Python only sees part of."""
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    if not exe.is_file():
        raise ToolError("Could not check the site's certificate.")
    for _ in range(6):
        check_public(url)
        r = subprocess.run([str(exe), "-q", "-sS", "-m", "20", "--max-filesize", "3000000", "--proto", "=http,https", "-A", UA,
                            "-w", "%{stderr}\n%{http_code}\t%{redirect_url}\t%{content_type}", "--url", url],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        *err, last = r.stderr.decode("utf-8", "replace").split("\n")
        code, to, ctype = (last.split("\t") + ["", ""])[:3]
        if r.returncode:
            raise ToolError("Could not load the page: " + " ".join(err).strip()[:200])
        if to:
            url = to
            continue
        if not code.startswith("2"):
            raise ToolError(f"The site answered with error {code}.")
        m = re.search(r"charset=([\w-]+)", ctype)
        return ctype.split(";")[0].strip().lower(), m and m.group(1), r.stdout
    raise ToolError("The site redirected too many times.")


class _Text(HTMLParser):
    DROP = {"script", "style", "noscript", "svg", "template", "nav", "footer"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "pre", "table", "ul", "ol"}

    def __init__(self):
        super().__init__()
        self.out, self.drop = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.DROP:
            self.drop += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append("  ")

    def handle_endtag(self, tag):
        if tag in self.DROP and self.drop:
            self.drop -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.drop:
            self.out.append(re.sub(r"\s+", " ", data))


def html_text(src: str) -> str:
    p = _Text()
    p.feed(src)
    return re.sub(r"\n\s*\n+", "\n", "".join(p.out)).strip()


def web_fetch(url: str) -> str:
    text, kind = _get(url)
    return clip(html_text(text) if "html" in kind else text)
