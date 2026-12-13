"""Lessons: a failed Bash command + the way that worked soon after becomes an instruction.

  fail `sh scripts/run-tests.sh`, then `make test` works      -> "Run `make test` instead of `sh scripts/run-tests.sh`"
  fail `npm test`, `npm install` works, then `npm test` works  -> "Run `npm install` before `npm test`"

Related = same goal (test/build/install/...), a shared word stem, or the success named in the error.
Diagnostic commands (ls, cat, git status, ...) are ignored. If the same command later fails with the same
error, the lesson is enforced: the old command is denied.
"""
import re
import time

from .capture import command_regex
from .util import stem

WINDOW_SECONDS = 20 * 60
MAX_FAILURES = 8
MAX_SUCCESSES = 8
MAX_AFTER = 3  # a failure pairs only with one of the next few real commands

DIAGNOSTIC = {
    "ls", "ll", "cat", "head", "tail", "less", "more", "grep", "egrep", "rg", "ag", "find", "fd", "pwd", "echo", "printf",
    "which", "type", "whoami", "env", "printenv", "wc", "file", "stat", "tree", "du", "df", "ps", "top", "date", "uname",
    "man", "help", "history", "open", "sleep", "true", "false", "test", "[", "diff", "cmp", "jq", "realpath", "dirname",
    "basename", "readlink", "id", "hostname", "nst", "clear", "exit", "cd", "source", ".",
}
GIT_DIAGNOSTIC = {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "describe", "ls-files", "blame", "reflog", "config", "tag"}

GOALS = [
    ("test", r"\b(?:test|tests|pytest|jest|vitest|mocha|spec|rspec|unittest|tox|phpunit|check)\b"),
    ("build", r"\b(?:build|compile|tsc|webpack|vite build|bundle|assemble|package)\b"),
    ("install", r"\b(?:install|ci|add|sync|restore|bundle install|pip|poetry install|uv sync|deps|vendor)\b"),
    ("migrate", r"\b(?:migrate|migration|migrations|db:migrate|alembic|prisma migrate|schema)\b"),
    ("lint", r"\b(?:lint|eslint|ruff|flake8|pylint|rubocop|golangci-lint|stylelint)\b"),
    ("format", r"\b(?:fmt|format|prettier|black|gofmt|isort)\b"),
    ("run", r"\b(?:start|dev|serve|server|run app|up)\b"),
    ("deploy", r"\b(?:deploy|release|publish|ship)\b"),
    ("typecheck", r"\b(?:typecheck|type-check|mypy|pyright|tsc --noEmit)\b"),
]
PREP_GOALS = {"install", "build", "migrate"}
PREP_EXTRA = re.compile(r"\b(?:generate|codegen|prisma generate|docker compose up|docker-compose up|setup|bootstrap|init|export\s+\w+=|seed)\b", re.I)
GENERIC = {"sh", "bash", "zsh", "run", "npm", "npx", "pnpm", "yarn", "bun", "python", "python3", "node", "make", "go",
           "cargo", "exec", "sudo", "env", "script", "scripts", "bin", "src", "the", "all", "-m", "--", "uv", "poetry"}


def core(command):
    """The part of a command line that matters: drop leading `cd x &&`, env assignments, trailing `|| true`."""
    c = (command or "").strip()
    c = re.sub(r"^\s*cd\s+\S+\s*(?:&&|;)\s*", "", c)
    c = c.split("\n")[0].strip()
    c = MASK_TAIL.sub("", c)
    c = re.sub(r"\s*(?:\|\|\s*true|2>&1|>\s*/dev/null)\s*$", "", c)
    return c


# a trailing part that hides the exit status: `; echo "exit: $?"`, `|| true`, `|| echo failed`, `; true`
MASK_TAIL = re.compile(r"(?:\s*(?:;|\|\||&&)\s*(?:echo|printf|true|:)\b[^;&|]*)+\s*$")
EXIT_SHOWN = re.compile(r"(?:exit(?:ed)?(?:\s+(?:code|status))?|status|code|rc)\s*[:=]?\s*([1-9]\d{0,2})\b", re.I)


def masked_failure(command, output):
    """A command whose exit status is hidden by an echo/true tail but whose output shows it failed."""
    c = (command or "").split("\n")[0]
    if not MASK_TAIL.search(c) or not output:
        return None
    tail = output[-2000:]
    if "$?" in c and EXIT_SHOWN.search(tail.splitlines()[-1] if tail.splitlines() else ""):
        return tail
    if ENV_ERROR.search(tail) and re.search(r"error|failed|traceback|not found|no such", tail, re.I):
        return tail
    return None


def words(command):
    c = re.sub(r"^(?:[A-Z_][A-Z0-9_]*=\S*\s+)+", "", core(command))
    return c.split()


def is_diagnostic(command):
    w = words(command)
    if not w:
        return True
    first = w[0].rsplit("/", 1)[-1]
    if first in DIAGNOSTIC:
        return True
    if first == "git" and len(w) > 1 and w[1] in GIT_DIAGNOSTIC:
        return True
    if any(x in ("--version", "-v", "--help", "-h", "-V") for x in w[1:2]):
        return True
    return False


def goals(command):
    c = core(command).lower()
    return {g for g, rx in GOALS if re.search(rx, c)}


def stems(command):
    toks = re.findall(r"[a-z][a-z0-9]+", core(command).lower())
    return {stem(t) for t in toks if t not in GENERIC and len(t) > 2}


def norm(command):
    return " ".join(words(command))


def signature(error):
    """A stable fingerprint of an error: its first meaningful line, numbers and hex removed."""
    lines = [l.strip() for l in (error or "").splitlines() if l.strip()]
    first = ""
    for l in lines:
        if re.search(r"error|not found|cannot|can't|failed|missing|no such|denied|invalid|undefined|not set|exception", l, re.I):
            first = l
            break
    first = first or (lines[0] if lines else "")
    first = re.sub(r"0x[0-9a-f]+|\d+", "#", first.lower())
    return first[:120]


def first_error_line(error, n=160):
    lines = [l.strip() for l in (error or "").splitlines() if l.strip()]
    for l in lines:
        if re.search(r"error|not found|cannot|can't|failed|missing|no such|denied|invalid|undefined|not set|exception", l, re.I):
            return l[:n]
    return (lines[0] if lines else "it failed")[:n]


def related(failed_cmd, error, ok_cmd):
    g1, g2 = goals(failed_cmd), goals(ok_cmd)
    if g1 & g2:
        return True
    if stems(failed_cmd) & stems(ok_cmd):
        return True
    w = words(ok_cmd)
    if w:
        key = " ".join(w[:2]) if len(w) > 1 else w[0]
        if key.lower() in (error or "").lower():
            return True
    return False


ENV_ERROR = re.compile(
    r"not found|no such file|not set|is not defined in the environment|missing|cannot find module|can't find|"
    r"modulenotfounderror|importerror|no module named|unknown (?:command|option|script)|unrecognized|not recognized|"
    r"permission denied|econnrefused|connection refused|could not connect|requires|unsupported|not installed|"
    r"use .{1,40} instead|deprecated|environment variable|env var|missing script|no rule to make target|"
    r"command not found|enoent|keyerror: '[A-Z_]{3,}'|undefined variable|not configured|lockfile",
    re.I,
)
CODE_FAILURE = re.compile(
    r"assertionerror|assert\s|expected .{0,60} (?:received|got|but)|\bfailed\b.*\btests?\b|\d+ failed|failures?:|"
    r"syntaxerror|typeerror|referenceerror|nameerror|attributeerror|valueerror|zerodivisionerror|error ts\d+|"
    r"type error|compilation failed|segmentation fault",
    re.I,
)


def learnable(failed_cmd, error, ok_cmd):
    """Only command/environment problems teach a lesson; failing tests or broken code never do."""
    if CODE_FAILURE.search(error or "") and not ENV_ERROR.search(error or ""):
        return False
    w1, w2 = words(failed_cmd), words(ok_cmd)
    same_tool = bool(w1 and w2 and w1[0] == w2[0])
    if ENV_ERROR.search(error or ""):
        return True
    return not same_tool


def is_prep(command):
    return bool(goals(command) & PREP_GOALS) or bool(PREP_EXTRA.search(core(command)))


def record_failure(st, command, error):
    if is_diagnostic(command):
        return None
    f = {"cmd": core(command), "norm": norm(command), "sig": signature(error), "error": first_error_line(error),
         "t": time.time(), "after": []}
    fails = st.setdefault("failures", [])
    for old in fails:  # a newer failure toward the same goal replaces an older one
        if not old.get("done") and (goals(old["cmd"]) & goals(f["cmd"]) or stems(old["cmd"]) & stems(f["cmd"])):
            old["done"] = True
    fails.append(f)
    del fails[:-MAX_FAILURES]
    return f


def on_success(st, command):
    """Return a list of lesson dicts {text, why, failed} created by this success."""
    if is_diagnostic(command):
        return []
    now = time.time()
    ok = core(command)
    out = []
    keep = []
    for f in st.get("failures", []):
        if f.get("done") or now - f.get("t", 0) > WINDOW_SECONDS:
            continue
        if norm(command) == f["norm"]:
            preps = [a for a in f.get("after", []) if is_prep(a) and norm(a) != f["norm"]]
            if preps and not (CODE_FAILURE.search(f.get("error", "")) and not ENV_ERROR.search(f.get("error", ""))):
                out.append({"text": "Run `%s` before `%s`" % (preps[-1], f["cmd"]),
                            "why": "`%s` failed until it ran: %s" % (f["cmd"], f["error"]), "failed": f, "kind": "before"})
            f["done"] = True
            continue
        if related(f["cmd"], f.get("error", ""), ok):
            if not learnable(f["cmd"], f.get("error", ""), ok):
                f["done"] = True  # a failing test or broken code: nothing to learn about the command
                continue
            if is_prep(ok) and not is_prep(f["cmd"]):
                f.setdefault("after", []).append(ok)  # maybe a setup step: wait for the original to work
                keep.append(f)
                continue
            out.append({"text": "Run `%s` instead of `%s`" % (ok, f["cmd"]),
                        "why": "`%s` failed: %s" % (f["cmd"], f["error"]), "failed": f, "kind": "instead"})
            f["done"] = True
            continue
        f.setdefault("after", []).append(ok)
        if len(f["after"]) >= MAX_AFTER:
            f["done"] = True  # not soon after any more
        keep.append(f)
    st["failures"] = [f for f in st.get("failures", []) if not f.get("done")]
    succ = st.setdefault("successes", [])
    succ.append(ok)
    del succ[:-MAX_SUCCESSES]
    return out


def lesson_fields(lesson):
    f = lesson["failed"]
    kws = sorted(goals(f["cmd"]))
    return {
        "why": lesson["why"],
        "scope": {"paths": [], "commands": [command_regex(" ".join(words(f["cmd"])[:3]))], "keywords": kws},
        "fail": {"cmd": f["norm"], "sig": f["sig"]},
    }


def matching_lesson(data, command, error):
    """A live lesson learned from this exact failing command and error."""
    n, sig = norm(command), signature(error)
    for m in data["memories"]:
        if m.get("kind") != "lesson" or m.get("status") != "active":
            continue
        fail = m.get("fail") or {}
        if fail.get("cmd") == n and fail.get("sig") == sig:
            return m
        if fail.get("cmd") == n:
            return m if not sig else None
    return None


def lesson_for_command(data, command):
    n = norm(command)
    for m in data["memories"]:
        if m.get("kind") == "lesson" and m.get("status") == "active" and (m.get("fail") or {}).get("cmd") == n:
            return m
    return None
