"""Staleness: snapshot what a rule mentions that exists when it is kept (files, globs, code identifiers,
npm/make scripts); if one disappears later the rule is stale, and it comes back when they do."""
import fnmatch
import json
import os
import re

from . import paths
from .capture import KNOWN_CLI, PATH_TOKEN, file_index, resolve_path

IDENT = re.compile(r"`([A-Za-z_$][\w$.]*)\(?\)?`|\b([a-z]+[A-Z]\w*|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+|[a-z][a-z0-9]*_[a-z0-9_]+)\b")
SCRIPT = re.compile(r"\b(?:(npm|pnpm|yarn|bun)\s+(?:run\s+)?|(make)\s+)([\w:.\-]+)")
NOT_SCRIPTS = {"install", "i", "ci", "add", "remove", "update", "init", "exec", "dlx", "x", "publish", "link", "audit", "outdated"}


def npm_scripts(root):
    try:
        with open(os.path.join(root, "package.json")) as f:
            return set((json.load(f).get("scripts") or {}).keys())
    except (OSError, ValueError, AttributeError):
        return set()


def make_targets(root):
    for name in ("Makefile", "makefile", "GNUmakefile"):
        try:
            with open(os.path.join(root, name), errors="replace") as f:
                return set(re.findall(r"(?m)^([A-Za-z0-9_.\-]+)\s*:(?!=)", f.read()))
        except OSError:
            continue
    return set()


def ident_exists(root, ident):
    r = paths.git(root, "grep", "--untracked", "-I", "-q", "-w", "-F", "-e", ident, "--", ".", ":!.claude",
                   ":(exclude,glob)**/CLAUDE*.md", ":(exclude,glob)**/AGENTS.md", timeout=5)
    return r is not None


def snapshot(root, m):
    """Fill m["refs"] with what the rule mentions that exists now."""
    text = " ".join([m.get("text") or "", m.get("why") or ""])
    refs = m.setdefault("refs", {})
    for k in ("files", "globs", "idents", "scripts"):
        refs.setdefault(k, [])
    index = None
    # files: from capture, plus scope paths, plus path-looking tokens
    for p in (m.get("scope") or {}).get("paths", []) + (m.get("enforce") or {}).get("paths", []):
        if "*" in p:
            base = p[:-3] if p.endswith("/**") else None
            if base and "*" not in base and os.path.isdir(os.path.join(root, base)):
                _add(refs["files"], base)
            else:
                index = index if index is not None else file_index(root)
                if any(fnmatch.fnmatch(x, p) for x in index):
                    _add(refs["globs"], p)
        elif os.path.exists(os.path.join(root, p)):
            _add(refs["files"], p)
    for tok in PATH_TOKEN.findall(text):
        if "/" in tok or re.search(r"\.[A-Za-z0-9]{1,6}$", tok):
            index = index if index is not None else file_index(root)
            rel = resolve_path(root, tok, index)
            if rel and "*" not in rel:
                _add(refs["files"], rel)
    # scripts
    scripts, targets = npm_scripts(root), make_targets(root)
    for tool, mk, name in SCRIPT.findall(text):
        if mk and name in targets:
            _add(refs["scripts"], "make:" + name)
        elif tool and name not in NOT_SCRIPTS and name in scripts:
            _add(refs["scripts"], "npm:" + name)
    # identifiers that appear in the code now
    seen = 0
    for a, b in IDENT.findall(text):
        ident = (a or b).rstrip(".")
        if not ident or len(ident) < 4 or ident.lower() in KNOWN_CLI or ident in refs["idents"]:
            continue
        if "/" in ident or resolve_path(root, ident):
            continue
        if ident_exists(root, ident):
            _add(refs["idents"], ident)
            seen += 1
        if seen >= 5:
            break
    return m


def _add(lst, v):
    if v not in lst:
        lst.append(v)


def missing(root, m):
    """What the rule mentions that is gone now: a list of human-readable strings."""
    refs = m.get("refs") or {}
    gone = []
    index = None
    for f in refs.get("files", []):
        if not os.path.exists(os.path.join(root, f)):
            index = index if index is not None else file_index(root)
            base = f.rstrip("/").rsplit("/", 1)[-1]
            moved = [p for p in index if p.rsplit("/", 1)[-1] == base]
            gone.append("`%s` is gone%s" % (f, " (moved to `%s`?)" % moved[0] if len(moved) == 1 else ""))
    for g in refs.get("globs", []):
        index = index if index is not None else file_index(root)
        if not any(fnmatch.fnmatch(p, g) for p in index):
            gone.append("nothing matches `%s` any more" % g)
    if refs.get("scripts"):
        scripts, targets = npm_scripts(root), make_targets(root)
        for s in refs["scripts"]:
            kind, _, name = s.partition(":")
            if (kind == "npm" and name not in scripts) or (kind == "make" and name not in targets):
                gone.append("the %s script `%s` is gone" % ("npm" if kind == "npm" else "make", name))
    for ident in refs.get("idents", []):
        if not ident_exists(root, ident):
            gone.append("`%s` no longer appears in the code" % ident)
    return gone
