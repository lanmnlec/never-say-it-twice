"""memory.json is the source of truth; MEMORY.md is its readable render, regenerated on every change.

A memory:
  id          m1, m2, ...
  kind        rule | lesson | decision
  text        the rule, written as an instruction
  why         the reason
  by          who decided it ("Maria (finance)")
  relayed_by  who typed it, when someone else decided (git user.name)
  at          when it was kept (UTC ISO)
  quote       the words it came from (redacted)
  scope       {"paths": [globs], "commands": [regex], "keywords": [words]}; all empty = global
  until       end condition, e.g. "merged:redesign", "tag:v2*", "date:2026-12-31"
  refs        what it mentions that existed when kept: {"files", "globs", "idents", "scripts"}
  enforce     {"commands": [regex], "paths": [globs], "content": [regex]}
  mode        remind | block (block = hard deny)
  violations  how many times it was broken after a deny
  status      active | stale | ended | retired | superseded
  auto        True while kept automatically and not yet confirmed
  hits        how many times it was brought back
  history     [{"at", "event", "note"}]
"""
import contextlib
import fcntl
import json
import os
import tempfile

from . import paths
from .redact import redact_obj
from .util import now_iso

LIVE = ("active", "stale")


def empty():
    return {"version": 1, "next_id": 1, "memories": []}


def load(root):
    try:
        with open(paths.memory_json(root)) as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("memories"), list):
            raise ValueError("bad shape")
        data.setdefault("next_id", 1 + max([_num(m.get("id")) for m in data["memories"]] or [0]))
        for m in data["memories"]:
            normalize(m)
        return data
    except FileNotFoundError:
        return empty()


def _num(mid):
    try:
        return int(str(mid).lstrip("m"))
    except ValueError:
        return 0


def normalize(m):
    m.setdefault("kind", "rule")
    for k in ("text", "why", "by", "relayed_by", "at", "quote", "until"):
        m.setdefault(k, "")
    sc = m.setdefault("scope", {})
    for k in ("paths", "commands", "keywords"):
        sc.setdefault(k, [])
    refs = m.setdefault("refs", {})
    for k in ("files", "globs", "idents", "scripts"):
        refs.setdefault(k, [])
    en = m.setdefault("enforce", {})
    for k in ("commands", "paths", "content"):
        en.setdefault(k, [])
    m.setdefault("mode", "remind")
    m.setdefault("violations", 0)
    m.setdefault("status", "active")
    m.setdefault("auto", False)
    m.setdefault("hits", 0)
    m.setdefault("history", [])
    return m


def save(root, data):
    """Atomic write of memory.json (redacted) and MEMORY.md."""
    data = redact_obj(root, data)
    d = paths.store_dir(root)
    os.makedirs(d, exist_ok=True)
    paths.state_dir(root)
    from . import audit, graduate

    written, removed = graduate.sync(root, data)
    for mid in written:
        audit.log(root, "graduate", id=mid, file=graduate.rel_file(mid))
    for mid in removed:
        audit.log(root, "graduate", id=mid, removed=True)
    _atomic(paths.memory_json(root), json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    _atomic(paths.memory_md(root), render(data))
    return data


def _atomic(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def transaction(root):
    """Lock, load, yield the data, save if the body finishes without error."""
    lock_path = os.path.join(paths.state_dir(root), "lock")
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            data = load(root)
            yield data
            save(root, data)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def add(data, text, **fields):
    """Append a new memory to data and return it (caller saves)."""
    mid = "m%d" % data["next_id"]
    data["next_id"] += 1
    m = normalize({"id": mid, "text": text.strip(), "at": now_iso()})
    for k, v in fields.items():
        if v is None:
            continue
        if isinstance(v, dict) and isinstance(m.get(k), dict):
            for kk, vv in v.items():
                if vv:
                    m[k][kk] = vv
        else:
            m[k] = v
    note(m, "kept", "automatically" if m.get("auto") else "")
    data["memories"].append(m)
    return m


def note(m, event, text=""):
    m.setdefault("history", []).append({"at": now_iso(), "event": event, "note": text})
    del m["history"][:-20]


def find(data, mid):
    mid = str(mid).strip()
    if mid and not mid.startswith("m"):
        mid = "m" + mid
    for m in data["memories"]:
        if m.get("id") == mid:
            return m
    return None


def live(data):
    return [m for m in data["memories"] if m.get("status") in LIVE]


def is_global(m):
    sc = m.get("scope") or {}
    return not (sc.get("paths") or sc.get("commands") or sc.get("keywords"))


# ---------- rendering ----------


def line(m, with_why=True):
    """One rule-first context line: - [m3*] Use pnpm, never npm (why: ...)."""
    tag = m["id"] + ("*" if m.get("auto") else "")
    s = "- [%s] %s" % (tag, m.get("text", ""))
    if with_why:
        bits = []
        if m.get("why"):
            bits.append("why: %s" % m["why"])
        by = m.get("by") or ""
        if by and m.get("kind") != "lesson":  # who decided and when: part of what was agreed
            bits.append("%s, %s" % (by, (m.get("at") or "")[:10]))
        if bits:
            s += " (%s)" % "; ".join(bits)
    return s


def who(m):
    by = m.get("by") or ""
    rel = m.get("relayed_by") or ""
    if by and rel and rel != by:
        return "%s, relayed by %s" % (by, rel)
    return by or rel


def where(m):
    sc = m.get("scope") or {}
    parts = []
    if sc.get("paths"):
        parts.append("files " + ", ".join("`%s`" % p for p in sc["paths"]))
    if sc.get("commands"):
        parts.append("commands " + ", ".join("`%s`" % c for c in sc["commands"]))
    if sc.get("keywords"):
        parts.append("tasks about " + ", ".join(sc["keywords"]))
    return "; ".join(parts) or "everywhere"


def enforces(m):
    en = m.get("enforce") or {}
    parts = []
    if en.get("commands"):
        parts.append("commands matching " + ", ".join("`%s`" % c for c in en["commands"]))
    if en.get("paths"):
        parts.append("edits to " + ", ".join("`%s`" % p for p in en["paths"]))
    if en.get("content"):
        parts.append("code matching " + ", ".join("`%s`" % c for c in en["content"]))
    if not parts:
        return ""
    return ("blocks " if m.get("mode") == "block" else "denies once, then blocks: ") + "; ".join(parts)


def render(data):
    ms = data.get("memories", [])
    out = [
        "# Project memory (never-say-it-twice)",
        "",
        "Generated from `memory.json` on every change: do not edit by hand, use `nst` (see `nst --help`).",
        "`*` = kept automatically, not yet confirmed.",
        "",
    ]

    def block(m):
        lines = ["### %s%s — %s" % (m["id"], "*" if m.get("auto") else "", m.get("text", ""))]
        if m.get("why"):
            lines.append("- why: %s" % m["why"])
        w = who(m)
        lines.append("- from: %s, %s" % (w or "unknown", (m.get("at") or "")[:10]))
        lines.append("- applies: %s" % where(m))
        if m.get("until"):
            lines.append("- ends: %s" % m["until"])
        e = enforces(m)
        if e:
            lines.append("- enforces: %s (violations: %d)" % (e, m.get("violations", 0)))
        if m.get("graduated"):
            lines.append("- graduated: `%s` (Claude Code loads it for those files)" % m["graduated"])
        if m.get("status") == "stale" and m.get("stale_reason"):
            lines.append("- STALE: %s" % m["stale_reason"])
        if m.get("quote"):
            lines.append('- said: "%s"' % m["quote"])
        return lines + [""]

    sections = [
        ("Rules", [m for m in ms if m.get("status") == "active" and m.get("kind") != "lesson"]),
        ("Lessons", [m for m in ms if m.get("status") == "active" and m.get("kind") == "lesson"]),
        ("Stale (something it mentions is gone)", [m for m in ms if m.get("status") == "stale"]),
    ]
    for title, group in sections:
        if group:
            out.append("## %s" % title)
            out.append("")
            for m in group:
                out.extend(block(m))
    done = [m for m in ms if m.get("status") in ("ended", "retired", "superseded")]
    if done:
        out.append("## History (no longer applies)")
        out.append("")
        for m in done[-30:]:
            reason = m.get("end_reason") or m.get("status")
            out.append("- %s %s — %s (%s)" % (m["id"], m.get("text", ""), reason, (m.get("ended_at") or "")[:10]))
        out.append("")
    if not ms:
        out.append("Nothing kept yet.")
        out.append("")
    return "\n".join(out)
