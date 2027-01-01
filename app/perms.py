"""Permission rules: Tool(argument) patterns, checked deny first, then ask, then allow."""
from __future__ import annotations

import re

MODES = ("ask", "edits", "plan", "auto")
DEFAULT_RULES = [["allow", "Read(*)"], ["deny", "Run(rm -rf *)"], ["deny", "Run(git push --force*)"]]
RULE_RE = re.compile(r"^(Read|Edit|Run|Search|Fetch|Browse|Remember|Mcp)\((.+)\)$", re.S)
READ_ONLY = {"Read", "Search", "Fetch"}


def _norm(s: str) -> str:
    return " ".join(s.split()).lower()


def matches(pattern: str, value: str) -> bool:
    rx = ".*".join(re.escape(p) for p in _norm(pattern).split("*"))
    return re.fullmatch(rx, _norm(value), re.S) is not None


def split_command(cmd: str) -> list[str]:
    """The separate commands in a line. Quotes are ignored on purpose: splitting too often is the safe side."""
    return [p.strip() for p in re.split(r"\|\||&&|[;|&\n]", cmd) if p.strip()]


def _rule_hits(kind: str, rule: str, tool: str, arg: str, outside: bool) -> bool:
    m = RULE_RE.match(rule)
    if not m or m.group(1) != tool:
        return False
    pat = m.group(2)
    if tool != "Run":
        # A leading wildcard never reaches outside the project folder.
        if kind == "allow" and outside and pat.lstrip().startswith("*"):
            return False
        return matches(pat, arg)
    if kind != "allow":
        return matches(pat, arg) or any(matches(pat, p) for p in split_command(arg))
    if " ".join(pat.split()) == " ".join(arg.split()):
        return True
    # Wildcards may not approve text that can hide another command or write a file.
    if "*" not in pat or re.search(r"[$`<>(){}]", arg):
        return False
    parts = split_command(arg)
    return bool(parts) and all(matches(pat, p) for p in parts)


def decide(mode: str, rules: list, tool: str, arg: str, outside: bool = False) -> str:
    """Returns allow, ask, deny or plan (refused because plan mode changes nothing)."""
    def hit(kind):
        return any(k == kind and _rule_hits(kind, r, tool, arg, outside) for k, r in rules)
    if hit("deny"):
        return "deny"
    if mode == "plan" and tool not in READ_ONLY:
        return "plan"
    if hit("ask"):
        return "ask"
    if hit("allow"):
        return "allow"
    if outside:
        return "ask"          # leaving the project folder asks in every mode
    if mode == "auto" or tool == "Read" or (mode == "edits" and tool == "Edit"):
        return "allow"
    return "ask"
