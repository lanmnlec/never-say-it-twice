"""Deny hand edits to the plugin's own files, so every change goes through `nst`
(which redacts, renders MEMORY.md and writes the audit log)."""
import fnmatch
import re

from . import paths

STORE_PREFIX = ".claude/never-say-it-twice"
GRADUATED = ".claude/rules/nst-*.md"

MENTION = re.compile(r"never-say-it-twice|\.claude/rules/nst-")
WRITE_OPS = [
    re.compile(r">>?\s*['\"]?[^\s|;&]*(?:never-say-it-twice|\.claude/rules/nst-)"),  # redirect into it
    re.compile(r"(?:^|[\s;&|(])(?:rm|rmdir|mv|cp|tee|truncate|touch|ln|install|dd|chmod|chown|unlink|shred)\b"),
    re.compile(r"\bsed\b[^|;&]*\s-[a-zA-Z]*i"),
    re.compile(r"\bperl\b[^|;&]*\s-[a-zA-Z]*i"),
    re.compile(r"\b(?:python3?|node|ruby|php)\b.*(?:['\"]w['\"]|['\"]a['\"]|write|dump|unlink|remove)"),
]


def protected_path(root, path):
    r = paths.rel(root, path)
    if not r:
        return False
    if r == STORE_PREFIX or r.startswith(STORE_PREFIX + "/"):
        return True
    return fnmatch.fnmatch(r, GRADUATED)


def protected_command(command):
    if not command or not MENTION.search(command):
        return False
    return any(rx.search(command) for rx in WRITE_OPS)


def tool_path(tool_input):
    return (tool_input or {}).get("file_path") or (tool_input or {}).get("notebook_path") or ""


def check(root, tool_name, tool_input):
    """Return a deny reason, or None."""
    reason = (
        "never-say-it-twice: its memory files are changed only through its CLI, so every change is "
        "redacted, rendered and logged. Use `nst list`, `nst update <id> \"...\"`, `nst drop <id>` "
        "or `nst confirm <id>` instead (full path: `{nst}`)."
    ).format(nst=paths.NST_BIN)
    if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        if protected_path(root, tool_path(tool_input)):
            return reason
    elif tool_name == "Bash":
        if protected_command((tool_input or {}).get("command", "")):
            return reason
    return None
