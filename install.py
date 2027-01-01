"""StrataBundle installer: checks the PC, installs PolyStrata and the model, and makes a shortcut.

Run install.bat (Windows) or ./install.sh (Linux, Mac). Running it again continues where it stopped.
Standard library only. PolyStrata's own setup does the model download; every file there has a pinned size and SHA-256.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WIN, MAC = os.name == "nt", sys.platform == "darwin"
REPO = "https://github.com/simplexai-labs/PolyStrata"
TAG, COMMIT = "v0.2.20-poly.18", "1d358f5cc985e559ff9ec0517c23836cb659e4a5"   # tested together; change both or neither
# size -> (download in GB, RAM in GB, what it is). From PolyStrata's own list for Qwen4-35B-A3B.
SIZES = {"UD-IQ2_XS": (25, 16, "smallest, lowest quality"), "UD-Q2_K_XL": (28, 20, "small"),
         "UD-Q3_K_XL": (31, 24, "the one StrataBundle is tested with"), "UD-Q4_K_XL": (37, 32, "better answers, slower on small cards"),
         "UD-Q6_K_XL": (53, 40, "near full quality")}
ENGINE_GB = 6          # engine, Python packages and NVIDIA libraries


def say(text=""):
    print(text, flush=True)


def stop(text):
    say("\nStopped: " + text)
    sys.exit(1)


def ask(question, default, yes):
    if yes:
        return default
    try:
        return input(f"{question} [{default}]: ").strip() or default
    except EOFError:
        stop("no answer was given. Run the installer in a window, or add --yes to accept the defaults.")


def run_out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


# ---- what this PC has ------------------------------------------------------
def ram_gb():
    if WIN:
        class M(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in "tapfqvw"]
        m = M()
        m.len = ctypes.sizeof(m)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.t / 2**30
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30


def gpus():
    """(make, name, VRAM in GB or None, driver) for each usable card."""
    found = []
    smi = shutil.which("nvidia-smi")
    for line in run_out(smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits").splitlines() if smi else []:
        p = [x.strip() for x in line.split(",")]
        if len(p) == 3 and p[1].isdigit():
            found.append(("NVIDIA", p[0], int(p[1]) / 1024, p[2]))
    if MAC:
        if platform.machine() == "arm64":
            found.append(("Apple", "Apple silicon", None, ""))
    elif WIN:
        names = run_out("powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name")
        found += [("AMD", n.strip(), None, "") for n in names.splitlines() if "radeon" in n.lower()]
    else:
        found += [("AMD", line.split(": ", 1)[-1], None, "") for line in run_out("lspci").splitlines()
                  if re.search(r"VGA|3D|Display", line) and re.search(r"AMD|ATI", line)]
    return found


def best_size(ram):
    """The tested size, or a smaller one where RAM is short. A PC sold with 32 GB reports about 31."""
    fits = [s for s, (_, need, _) in SIZES.items() if ram >= need - 1.5]
    if not fits:
        return None
    return "UD-Q3_K_XL" if "UD-Q3_K_XL" in fits else fits[-1]


def check_pc(a):
    say("1. Checking this PC")
    ram, cards = ram_gb(), gpus()
    say(f"   RAM: {ram:.0f} GB")
    for make, name, vram, driver in cards:
        say(f"   Graphics: {name}" + (f", {vram:.0f} GB, driver {driver}" if vram else ""))
    if not cards:
        stop("no supported graphics card was found. StrataBundle needs an NVIDIA RTX 20 series or newer, a recent AMD Radeon, "
             "or a Mac with Apple silicon. If you have one, install its driver, restart, and try again.")
    nv = [c for c in cards if c[0] == "NVIDIA"]
    if nv and len(nv) == len(cards):
        if max(c[2] for c in nv) < 7.5:
            stop("the graphics card has less than 8 GB of memory, which is too little.")
        if int(nv[0][3].split(".")[0]) < 580:
            stop(f"the NVIDIA driver is {nv[0][3]}. Update it to 580 or newer from nvidia.com/drivers, restart, and try again.")
    if best_size(ram) is None and not a.model:
        stop("this PC has less than 16 GB of RAM, which is too little for the model.")
    if not WIN or not nv:
        say("   Note: StrataBundle has only been tested on Windows with an NVIDIA card. This PC is different, so expect rough edges.")
    return ram


# ---- PolyStrata ------------------------------------------------------------
def start_scripts(folder):
    return sorted((folder / "terminal").glob("run-qwen4*.bat" if WIN else "run-qwen4*.sh"))


def default_home():
    if WIN:
        return Path(os.environ["LOCALAPPDATA"]) / "StrataBundle"
    return Path.home() / ("Library/Application Support/StrataBundle" if MAC else ".local/share/stratabundle")


def find_existing(a):
    """An installed PolyStrata with a Qwen4 start file."""
    if a.polystrata:
        p = a.polystrata.expanduser().resolve()
        if not start_scripts(p):
            stop(f"{p} has no installed Qwen4 model (terminal/run-qwen4... is missing).")
        return p
    for p in (default_home() / "PolyStrata", ROOT.parent / "PolyStrata", Path.home() / "PolyStrata", Path.home() / "src" / "PolyStrata"):
        if start_scripts(p):
            return p
    return None


def download(url, to):
    part = to.with_name(to.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "stratabundle-installer"})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(part, to)


def unpack(z, to):
    """Without the long top folder and the benchmark results, whose names can pass Windows' 260-character path limit."""
    to = to.resolve()
    with zipfile.ZipFile(z) as f:
        for i in f.infolist():
            name = i.filename.partition("/")[2]
            if not name or i.is_dir() or name.startswith(("docs/bench-results/", "docs/media/")):
                continue
            p = to / name
            if to not in p.resolve().parents:
                stop("the download contains an unsafe file name.")
            p.parent.mkdir(parents=True, exist_ok=True)
            with f.open(i) as src, open(p, "wb") as out:
                shutil.copyfileobj(src, out)
            if not WIN and i.external_attr >> 16 & 0o111:      # zip files opened by Python lose the execute bit
                p.chmod(0o755)


def get_polystrata(home):
    dest = home / "PolyStrata"
    mark = dest / ".stratabundle-commit"
    if mark.exists() and mark.read_text().strip() == COMMIT:
        say("   PolyStrata is already downloaded.")
        return dest
    if dest.exists():
        stop(f"{dest} exists but was not made by this installer. Move it away, or choose another folder with --home.")
    say(f"   Downloading PolyStrata {TAG}")
    home.mkdir(parents=True, exist_ok=True)
    z, tmp = home / "polystrata.zip", home / "unpack"
    try:
        download(f"{REPO}/archive/{COMMIT}.zip", z)
    except OSError as e:
        stop(f"the download failed ({e}). Check the internet connection and run the installer again.")
    shutil.rmtree(tmp, ignore_errors=True)
    unpack(z, tmp)
    (tmp / mark.name).write_text(COMMIT)
    tmp.rename(dest)
    z.unlink()
    return dest


# Runs PolyStrata's setup, but never lets it fall back to installing compilers and building for up to 40 minutes unasked.
GUARD = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import setup
def guard(f):
    def g(*a, **k):
        if f(*a, **k):
            return True
        print('\\nSTRATABUNDLE: there is no ready-made engine for this graphics card, or it could not be downloaded.', flush=True)
        sys.exit(77)
    return g
for n in ('get_poly_prebuilt', 'get_poly_prebuilt_hip'):
    setattr(setup, n, guard(getattr(setup, n)))
sys.argv[0] = setup.__file__
sys.exit(setup.main())
"""


def setup_command(folder, args, data, build=False):
    """The command and environment that run PolyStrata's setup without questions. The Models panel uses it too."""
    term = folder / "terminal"
    env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1", STRATA_POLY_PREBUILT_URL=f"{REPO}/releases/download/{TAG}/")
    args = ["--yes", "--no-start", "--data-dir", data, *args]
    if MAC or build:
        return (["cmd", "/c", folder / "START-HERE.bat"] if WIN else ["sh", folder / "setup.sh"]) + args, env
    return [term / ".venv" / ("Scripts/python.exe" if WIN else "bin/python"), "-c", GUARD, term, *args], env


def polystrata_setup(folder, home, size, a):
    term = folder / "terminal"
    cmd, env = setup_command(folder, ["--family", "qwen4", "--model", size, "--context", "32768", "--vision", "yes", *a.extra],
                             home / "PolyStrata-data", a.build)
    if not (MAC or a.build):
        py = cmd[0]
        if not py.exists() or subprocess.run([py, "-m", "pip", "--version"], capture_output=True).returncode:
            say("   Creating PolyStrata's own Python environment")
            shutil.rmtree(term / ".venv", ignore_errors=True)
            if subprocess.run([sys.executable, "-m", "venv", term / ".venv"]).returncode:
                stop("Python could not create an environment. On Ubuntu or Debian run: sudo apt install python3-venv")
    code = subprocess.run([str(c) for c in cmd], cwd=term, env=env).returncode
    if code == 77:
        stop("no ready-made engine could be used. If the internet connection is fine, this card needs an engine built on this PC, "
             "which installs compilers and takes up to 40 minutes. To do that, run the installer again with --build")
    if code:
        stop("PolyStrata's setup did not finish; its message is above. Run the installer again to continue where it stopped.")


# ---- finishing -------------------------------------------------------------
def shortcut():
    if WIN:
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'StrataBundle.lnk'));"
              "$s.TargetPath=$env:SB_TARGET;$s.WorkingDirectory=$env:SB_DIR;$s.IconLocation=$env:SB_ICON;$s.Save()")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           env=dict(os.environ, SB_TARGET=str(ROOT / "start.bat"), SB_DIR=str(ROOT), SB_ICON=str(ROOT / "app" / "icon.ico")))
        return r.returncode == 0
    if MAC:
        return False
    d = Path.home() / ".local/share/applications"
    d.mkdir(parents=True, exist_ok=True)
    (d / "stratabundle.desktop").write_text(f'[Desktop Entry]\nType=Application\nName=StrataBundle\nExec="{ROOT / "start.sh"}"\n'
                                            f"Icon={ROOT / 'app/static/icon.svg'}\nTerminal=true\n")
    return True


def main():
    ap = argparse.ArgumentParser(description="Installs StrataBundle.")
    ap.add_argument("--yes", action="store_true", help="accept the recommended answers")
    ap.add_argument("--model", choices=SIZES, help="model size")
    ap.add_argument("--home", type=Path, help="folder for PolyStrata and the model (needs 31 GB or more)")
    ap.add_argument("--polystrata", type=Path, help="use this installed PolyStrata folder")
    ap.add_argument("--new", action="store_true", help="install a separate PolyStrata even if one is found")
    ap.add_argument("--build", action="store_true", help="allow building the engine on this PC")
    ap.add_argument("--check", action="store_true", help="only check this PC")
    ap.add_argument("--no-shortcut", action="store_true")
    ap.add_argument("--no-start", action="store_true")
    a, a.extra = ap.parse_known_args()       # anything else goes to PolyStrata's setup
    if sys.version_info < (3, 10):
        stop("Python 3.10 or newer is needed.")
    say("StrataBundle installer\n")
    ram = check_pc(a)
    if a.check:
        return
    old = None if a.new or a.home or a.model else find_existing(a)
    if old:
        say(f"\n2. Using the PolyStrata and model already installed in {old}")
        folder, script = old, start_scripts(old)[0]
    else:
        rec = best_size(ram) or "UD-IQ2_XS"
        size = a.model
        if not size:
            say("\n2. Choose the model size (Qwen4-35B-A3B, Apache 2.0 license)")
            for i, (s, (dl, need, about)) in enumerate(SIZES.items(), 1):
                say(f"   {i}. {s}: {dl} GB download, {need} GB of RAM, {about}" + ("  (recommended)" if s == rec else "") +
                    ("" if ram >= need - 1.5 else "  (too big for this PC)"))
            pick = ask("   Number", str(list(SIZES).index(rec) + 1), a.yes)
            if not pick.isdigit() or not 1 <= int(pick) <= len(SIZES):
                stop("that is not one of the numbers.")
            size = list(SIZES)[int(pick) - 1]
        need = SIZES[size][0] + ENGINE_GB
        home = a.home or Path(ask(f"\n   Folder for the model and engine, about {need} GB", str(default_home()), a.yes))
        home = home.expanduser().resolve()
        if WIN and len(str(home)) > 100:
            stop("that folder's path is too long for Windows. Choose a shorter one with --home, for example D:\\StrataBundle")
        near = next(p for p in (home, *home.parents) if p.exists())
        free = shutil.disk_usage(near).free / 1e9
        have = sum(f.stat().st_size for f in (home / "PolyStrata-data").rglob("*") if f.is_file()) / 1e9 if home.exists() else 0
        if "--gguf-dir" not in a.extra and free + have < need:
            stop(f"{near} has {free:.0f} GB free and this needs about {need} GB. Free some space or choose another drive with --home.")
        if ask(f"\n   Download about {need} GB now? It can be stopped and continued later. y or n", "y", a.yes).lower() not in ("y", "yes"):
            stop("nothing was installed.")
        say("\n3. Installing PolyStrata and the model")
        folder = get_polystrata(home)
        polystrata_setup(folder, home, size, a)
        want = f"run-qwen4-{size.lower()}" + (".bat" if WIN else ".sh")
        script = folder / "terminal" / want
        if not script.is_file():
            stop(f"PolyStrata's setup finished but {want} is missing.")
    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    (data / "engine.json").write_text(json.dumps({"polystrata": str(folder), "script": str(script)}, indent=1), encoding="utf-8")
    made = not a.no_shortcut and shortcut()
    say("\nStrataBundle is installed.")
    say("Start it with the StrataBundle shortcut" + (" on the desktop." if WIN else " in the app menu.") if made else
        f"Start it with {'start.bat' if WIN else 'start.sh'} in {ROOT}")
    if not a.no_start and ask("\nStart it now? y or n", "y", a.yes).lower() in ("y", "yes"):
        if WIN:
            subprocess.Popen(["cmd", "/c", str(ROOT / "start.bat")], cwd=ROOT, creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            os.execv("/bin/sh", ["sh", str(ROOT / "start.sh")])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        stop("you can run the installer again to continue.")
