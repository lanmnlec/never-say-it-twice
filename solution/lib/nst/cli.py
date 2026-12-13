"""nst: keep, confirm, correct and inspect the project memory.

Every write goes through here (hand edits to the memory files are denied), so redaction,
rendering and the audit log always happen.
"""
import argparse
import sys

from . import audit, clean, lifecycle, paths, store, until
from .util import now_iso


def _split(values):
    out = []
    for v in values or []:
        for part in v.split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out


def _add_rule_args(p):
    p.add_argument("text", help="the rule, written as an instruction")
    p.add_argument("--why", default="", help="the reason behind it")
    p.add_argument("--by", default="", help="who decided it (default: git user.name)")
    p.add_argument("--paths", action="append", help="only for these files/globs (comma-separated)")
    p.add_argument("--commands", action="append", help="only for commands matching these regexes")
    p.add_argument("--keywords", action="append", help="only for tasks about these words")
    p.add_argument("--until", default="", help="end condition: merged:<branch> tag:<glob> newtag: date:YYYY-MM-DD ...")
    p.add_argument("--supersedes", default="", help="the id this rule replaces")
    _add_enforce_args(p)


def _add_enforce_args(p):
    p.add_argument("--enforce-command", action="append", default=None, help="deny commands matching this regex")
    p.add_argument("--enforce-paths", action="append", default=None, help="deny edits to these globs (comma-separated)")
    p.add_argument("--enforce-content", action="append", default=None, help="deny written code matching this regex")
    p.add_argument("--block", action="store_true", help="hard deny from the start")


def _enforce(a):
    return {
        "commands": list(a.enforce_command or []),
        "paths": _split(a.enforce_paths),
        "content": list(a.enforce_content or []),
    }


def _scope(a):
    return {"paths": _split(a.paths), "commands": _split(a.commands), "keywords": _split(a.keywords)}


def cmd_keep(root, a, kind):
    user = paths.git_user(root)
    by = a.by or user
    with store.transaction(root) as data:
        old = None
        if a.supersedes:
            old = _get(data, a.supersedes)
        else:
            verdict, other = clean.judge(data, a.text, allow_value_change=False)
            if verdict == "dup":
                audit.log(root, "dedupe", id=other["id"], source="cli")
                sys.stderr.write(
                    "nst: not kept, too close to %s \"%s\".\nChange that one with `nst update %s \"...\"`, or keep "
                    "this one in its place with `nst keep \"...\" --supersedes %s`.\n"
                    % (other["id"], other.get("text", ""), other["id"], other["id"])
                )
                raise SystemExit(1)
            if verdict == "supersede":
                old = other
        m = store.add(
            data,
            a.text,
            kind=kind,
            why=a.why,
            by=by,
            relayed_by=user if by != user else "",
            scope=_scope(a),
            until=until.normalize_cli(root, a.until),
            enforce=_enforce(a),
            mode="block" if a.block else "remind",
            auto=False,
        )
        lifecycle.enrich(root, m)
        if old is not None:
            clean.supersede(old, m)
        mid = m["id"]
        line = store.line(m)
        old_id = old["id"] if old is not None else ""
    audit.log(root, "keep", id=mid, source="cli")
    if old_id:
        audit.log(root, "dedupe", id=old_id, action="superseded", by=mid)
    print("kept %s%s" % (line[2:], "  (replaces %s)" % old_id if old_id else ""))
    for f, ln, raw, contra in clean.related_lines(root, a.text):
        print("%s %s:%d: %s" % ("CONTRADICTS, edit in place:" if contra else "related:", f, ln, raw))
    return 0


def cmd_list(root, a):
    data = store.load(root)
    ms = data["memories"] if a.all else store.live(data)
    if not ms:
        print("No memories kept yet." if not data["memories"] else "No live memories (use --all).")
        return 0
    for m in ms:
        s = store.line(m)
        extra = []
        if not store.is_global(m):
            extra.append("applies: " + store.where(m))
        if m.get("until"):
            extra.append("ends: " + m["until"])
        if m.get("status") != "active":
            extra.append(m["status"].upper())
        if extra:
            s += "  {" + "; ".join(extra) + "}"
        print(s)
    return 0


def _get(data, mid):
    m = store.find(data, mid)
    if not m:
        raise SystemExit("nst: no memory %s (see `nst list --all`)" % mid)
    return m


def cmd_update(root, a):
    changed = []
    with store.transaction(root) as data:
        m = _get(data, a.id)
        text = a.text_opt or a.text
        if text:
            m["text"] = text.strip()
            changed.append("text")
        for field in ("why", "by"):
            v = getattr(a, field)
            if v is not None:
                m[field] = v.strip()
                changed.append(field)
        if a.until is not None:
            m["until"] = until.normalize_cli(root, a.until)
            m.pop("anchor", None)
            changed.append("until")
        for field in ("paths", "commands", "keywords"):
            v = getattr(a, field)
            if v is not None:
                m["scope"][field] = _split(v)
                changed.append(field)
        m["auto"] = False
        en = _enforce(a)
        for k, v in en.items():
            if v:
                m["enforce"][k] = v
                changed.append("enforce")
        if a.block:
            m["mode"] = "block"
            changed.append("block")
        if a.unblock:
            m["mode"], m["violations"] = "remind", 0
            changed.append("unblock")
        if changed:
            m["refs"] = {}
            lifecycle.enrich(root, m)
        if m.get("status") in ("ended", "retired", "stale"):
            m["status"] = "active"
            m.pop("stale_reason", None)
            changed.append("reactivated")
        store.note(m, "updated", ", ".join(changed))
        line = store.line(m)
        mid = m["id"]
    audit.log(root, "keep", id=mid, source="cli-update", fields=changed)
    print("updated %s" % line[2:])
    return 0


def cmd_violation(root, a):
    from . import enforce

    with store.transaction(root) as data:
        m = _get(data, a.id)
        enforce.add_violation(m, "counted with nst violation")
        n, mode, mid = m["violations"], m["mode"], m["id"]
    audit.log(root, "violation", id=mid, source="cli", violations=n)
    print("%s: %d violation(s)%s" % (mid, n, ", now a hard deny" if mode == "block" else ""))
    return 0


def cmd_confirm(root, a):
    with store.transaction(root) as data:
        m = _get(data, a.id)
        m["auto"] = False
        store.note(m, "confirmed")
        line = store.line(m)
    audit.log(root, "keep", id=a.id, source="cli-confirm")
    print("confirmed %s" % line[2:])
    return 0


def cmd_drop(root, a):
    with store.transaction(root) as data:
        m = _get(data, a.id)
        m["status"] = "retired"
        m["ended_at"] = now_iso()
        m["end_reason"] = a.reason or "dropped"
        store.note(m, "retired", a.reason or "")
        mid = m["id"]
    audit.log(root, "end", id=mid, source="cli-drop", reason=a.reason or "dropped")
    print("dropped %s" % mid)
    return 0


def cmd_graduate(root, a):
    with store.transaction(root) as data:
        if a.id:
            m = _get(data, a.id)
            if not (m.get("scope") or {}).get("paths"):
                raise SystemExit("nst: %s applies everywhere; only path-scoped rules graduate (add --paths)" % m["id"])
            m["auto"] = False
            store.note(m, "confirmed", "graduated by hand")
    data = store.load(root)
    grads = [m for m in data["memories"] if m.get("graduated")]
    for m in grads:
        print("%s -> %s" % (store.line(m, with_why=False)[2:], m["graduated"]))
    if not grads:
        print("No rule has graduated yet (a path-scoped rule graduates once confirmed).")
    return 0


def cmd_dismiss(root, a):
    with store.transaction(root) as data:
        m = _get(data, a.id)
        m["dismissed"] = True
        m["quiet_sessions"] = 0
        store.note(m, "dismissed", "kept although it rarely fires")
    print("%s stays; it will not be proposed for removal again" % a.id)
    return 0


def cmd_lint(root, a):
    findings = clean.lint(root)
    for f in findings:
        print("- " + f)
    if not findings:
        print("CLAUDE.md files look clean: no duplicates, contradictions or dead references.")
    return 0


def cmd_check(root, a):
    with store.transaction(root) as data:
        ended, newly, back = lifecycle.check_all(root, data)
        stale_now = [dict(m) for m in data["memories"] if m.get("status") == "stale"]
    for m in ended:
        print("ENDED %s (%s)" % (store.line(m, with_why=False)[2:], m.get("end_reason", "")))
    for m in stale_now:
        print("STALE %s (%s)" % (store.line(m, with_why=False)[2:], m.get("stale_reason", "")))
    for m in back:
        print("ACTIVE again %s" % store.line(m, with_why=False)[2:])
    if not (ended or stale_now or back):
        print("All live memories hold: nothing ended, nothing stale.")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="nst", description="never-say-it-twice: the project memory CLI")
    sub = p.add_subparsers(dest="cmd")
    for name, help_ in (("keep", "keep a rule"), ("add", "same as keep"), ("learn", "keep a lesson")):
        _add_rule_args(sub.add_parser(name, help=help_))
    up = sub.add_parser("update", help="correct a memory (also confirms it)")
    up.add_argument("id")
    up.add_argument("text", nargs="?", default="", help="new rule text")
    up.add_argument("--text", dest="text_opt", default="")
    up.add_argument("--why", default=None)
    up.add_argument("--by", default=None)
    up.add_argument("--until", default=None)
    up.add_argument("--paths", action="append", default=None)
    up.add_argument("--commands", action="append", default=None)
    up.add_argument("--keywords", action="append", default=None)
    _add_enforce_args(up)
    up.add_argument("--unblock", action="store_true", help="back to deny-once mode, violations reset")
    vi = sub.add_parser("violation", help="count a broken rule (2 = hard deny)")
    vi.add_argument("id")
    cf = sub.add_parser("confirm", help="mark an automatically kept memory as right")
    cf.add_argument("id")
    for name in ("drop", "retire"):
        dp = sub.add_parser(name, help="end a memory that no longer applies")
        dp.add_argument("id")
        dp.add_argument("--reason", default="")
    sub.add_parser("check", help="check end conditions and staleness now")
    sub.add_parser("lint", help="lint CLAUDE.md files: duplicates, contradictions, dead references")
    gr = sub.add_parser("graduate", help="sync .claude/rules/nst-*.md; with an id, confirm and graduate that rule")
    gr.add_argument("id", nargs="?", default="")
    dm = sub.add_parser("dismiss", help="keep a rule that rarely fires; stop proposing to drop it")
    dm.add_argument("id")
    ls = sub.add_parser("list", help="list live memories")
    ls.add_argument("--all", action="store_true", help="include ended, retired and superseded ones")
    return p


def main(argv):
    parser = build_parser()
    a = parser.parse_args(argv)
    if not a.cmd:
        parser.print_help()
        return 0
    root = paths.project_root()
    if a.cmd in ("keep", "add"):
        return cmd_keep(root, a, "rule")
    if a.cmd == "learn":
        return cmd_keep(root, a, "lesson")
    if a.cmd == "list":
        return cmd_list(root, a)
    if a.cmd == "graduate":
        return cmd_graduate(root, a)
    if a.cmd == "dismiss":
        return cmd_dismiss(root, a)
    if a.cmd == "lint":
        return cmd_lint(root, a)
    if a.cmd == "check":
        return cmd_check(root, a)
    if a.cmd == "update":
        return cmd_update(root, a)
    if a.cmd == "violation":
        return cmd_violation(root, a)
    if a.cmd == "confirm":
        return cmd_confirm(root, a)
    if a.cmd in ("drop", "retire"):
        return cmd_drop(root, a)
    parser.print_help(sys.stderr)
    return 2
