"""Enforcement: block the action, not just remind.

A rule can forbid a command (regex), edits to paths (globs) or written code (regex on what an edit
ADDS). Every attempt that matches is denied, with the rule and its reason and no invitation to retry.
A retry in the same session, or a user correction ("I told you...", "ya te dije"), counts a violation;
at 2 violations the rule becomes a hard deny. The only exception: the user's own latest message
explicitly asks for that exact action.
"""
import os
import re

from . import paths, store
from .recall import _terms, bm25, path_matches

HARD_AT = 2

NEGATION = re.compile(r"\b(?:don't|do not|dont|never|not|no|nunca|stop|avoid|without|sin|ni)\b[^.!?]{0,25}$", re.I)
CORRECTION = re.compile(
    r"\b(?:i told you|i already told you|i've told you|i have told you|i said (?:not|no|don't|never|to)|how many times|"
    r"as i said|like i said|you did it again|doing it again|not again|stop doing that|again[!]+|"
    r"ya te dije|te lo dije|te dije que|como te dije|otra vez[!]+|de nuevo[!]+|cuántas veces|cuantas veces)",
    re.I,
)
EDIT_VERBS = re.compile(
    r"\b(?:edit|change|update|modify|fix|touch|rewrite|refactor|delete|remove|rename|add|write|patch|"
    r"edita|cambia|actualiza|modifica|arregla|toca|borra|elimina|añade|escribe)\b",
    re.I,
)
WRITE_OPS = re.compile(
    r"(?:>>?|\b(?:rm|rmdir|mv|cp|tee|truncate|touch|ln|unlink|shred|install)\b|\bsed\b[^|;&]*\s-[a-zA-Z]*i|"
    r"\bperl\b[^|;&]*\s-[a-zA-Z]*i|\bgit\s+(?:rm|mv|checkout\s+--|restore))"
)
PATH_TOKEN = re.compile(r"[\w./\-]+")


def _active(data):
    return [m for m in data["memories"] if m.get("status") == "active" and any((m.get("enforce") or {}).values())]


def _in_scope(m, rel):
    pats = (m.get("scope") or {}).get("paths", [])
    if not pats:
        return True
    return bool(rel) and any(path_matches(rel, p) for p in pats)


def _count(rx, text):
    try:
        return len(re.findall(rx, text or "", re.M))
    except re.error:
        return 0


def _first(rx, text):
    try:
        mm = re.search(rx, text or "", re.M)
    except re.error:
        return None
    return mm.group(0).strip() if mm else None


def _added_code(root, tool, tin):
    """[(old, new)] pairs for what the edit writes."""
    if tool == "Edit":
        return [(tin.get("old_string") or "", tin.get("new_string") or "")]
    if tool == "MultiEdit":
        return [(e.get("old_string") or "", e.get("new_string") or "") for e in tin.get("edits") or [] if isinstance(e, dict)]
    if tool == "Write":
        old = ""
        p = tin.get("file_path") or ""
        try:
            full = p if os.path.isabs(p) else os.path.join(root, p)
            with open(full, errors="replace") as f:
                old = f.read()
        except OSError:
            pass
        return [(old, tin.get("content") or "")]
    if tool == "NotebookEdit":
        return [("", tin.get("new_source") or "")]
    return []


def matches(root, data, tool, tin):
    """Rules the action breaks: [(memory, what, literal)] with what in command|path|content."""
    out = []
    rules = _active(data)
    if not rules:
        return out
    if tool == "Bash":
        cmd = tin.get("command") or ""
        for m in rules:
            en = m["enforce"]
            hit = None
            for rx in en.get("commands", []):
                hit = _first(rx, cmd)
                if hit:
                    out.append((m, "command", hit))
                    break
            if hit:
                continue
            if en.get("paths") and WRITE_OPS.search(cmd):
                for tok in PATH_TOKEN.findall(cmd):
                    rel = paths.rel(root, tok)
                    if rel and any(path_matches(rel, g) for g in en["paths"]):
                        out.append((m, "path", rel))
                        break
        return out
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        p = tin.get("file_path") or tin.get("notebook_path") or ""
        rel = paths.rel(root, p)
        pairs = None
        for m in rules:
            en = m["enforce"]
            if rel and any(path_matches(rel, g) for g in en.get("paths", [])):
                out.append((m, "path", rel))
                continue
            if en.get("content") and _in_scope(m, rel):
                pairs = pairs if pairs is not None else _added_code(root, tool, tin)
                for rx in en["content"]:
                    added = sum(_count(rx, new) - _count(rx, old) for old, new in pairs)
                    if added > 0:
                        lit = next((_first(rx, new) for _o, new in pairs if _first(rx, new)), rx)
                        out.append((m, "content", lit))
                        break
    return out


def is_exception(prompt, literal, what, command=""):
    """True when the user's own latest message explicitly asks for this exact action."""
    if not prompt or not literal:
        return False
    low = prompt.lower()
    if what == "command":
        words = (command or literal).split()
        # the attempted command's first two words, in order (e.g. "npm install")
        key = " ".join(words[:2]).lower() if len(words) >= 2 else literal.lower()
        idx = low.find(key)
    elif what == "path":
        key = literal.lower()
        idx = low.find(key)
        if idx < 0:
            base = key.rsplit("/", 1)[-1]
            idx = low.find(base) if "." in base else -1
        if idx >= 0 and not EDIT_VERBS.search(low):
            return False
    else:
        key = re.sub(r"\s*\($", "", literal.lower())
        idx = low.find(key)
    if idx < 0:
        return False
    return not NEGATION.search(low[:idx])


def correction_target(data, prompt, st):
    """The rule a user correction is about: one the prompt names, else the one denied last in this session."""
    rules = [m for m in data["memories"] if m.get("status") == "active"]
    named = []
    low = (prompt or "").lower()
    for m in rules:
        for g in (m.get("enforce") or {}).get("paths", []) + (m.get("scope") or {}).get("paths", []):
            base = g[:-3] if g.endswith("/**") else g
            if base and base.lower() in low:
                named.append(m)
                break
    if named:
        return named[0]
    enforced = [m for m in rules if any((m.get("enforce") or {}).values())]
    docs = {m["id"]: _terms((m.get("text") or "") + " " + (m.get("why") or "")) for m in enforced}
    scores = bm25(docs, _terms(prompt))
    if scores:
        best = max(scores.items(), key=lambda kv: kv[1][0])[0]
        return store.find(data, best)
    last = st.get("last_denied")
    return store.find(data, last) if last else None


def add_violation(m, why):
    m["violations"] = int(m.get("violations") or 0) + 1
    store.note(m, "violation", why)
    if m["violations"] >= HARD_AT and m.get("mode") != "block":
        m["mode"] = "block"
        store.note(m, "hard", "broken %d times: now a hard deny" % m["violations"])


def deny_text(m, literal, what):
    hard = m.get("mode") == "block" or int(m.get("violations") or 0) >= HARD_AT
    head = (
        "BLOCKED by a project rule that keeps being broken (%d violations), so it is enforced strictly:"
        % int(m.get("violations") or 0)
        if hard and m.get("violations")
        else "BLOCKED by a project rule:"
    )
    kind = {"command": "this command", "path": "changes to this file", "content": "this code"}[what]
    return (
        "never-say-it-twice %s\n%s\n(It forbids %s: `%s`.) Do not run or write this. Do the task in a way that "
        "follows the rule; if that is impossible, tell the user why and stop."
        % (head, store.line(m), kind, literal[:80])
    )


NST_CALL = re.compile(r"^\s*(?:nst|\S*/bin/nst)(?:\s|$)")
UNSAFE = re.compile(r"[;&|<>`\n\r]|\$\(|\$\{|\$[A-Za-z_]")


def is_plain_nst(command):
    """The plugin's own CLI, with no chaining, redirection or substitution."""
    if not command or not NST_CALL.match(command):
        return False
    first = command.split()[0]
    if first != "nst" and os.path.realpath(first) != os.path.realpath(paths.NST_BIN):
        return False
    return not UNSAFE.search(command)
