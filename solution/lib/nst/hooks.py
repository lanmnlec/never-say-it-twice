"""One function per hook event. Each returns the JSON answer for Claude Code, or None."""
import re

from . import audit, capture, clean, enforce, guard, lessons, lifecycle, paths, recall, state, store

PREAMBLE = (
    "never-say-it-twice keeps this project's memory. Keeping it accurate needs no permission from the user: "
    "when a rule below is wrong, outdated or duplicated, fix it with `nst` (full path: `{nst}`), "
    "e.g. `nst update m3 \"...\"`, `nst drop m3`, `nst confirm m3`. "
    "`*` = kept automatically, not yet confirmed. Never edit .claude/never-say-it-twice/ by hand."
)


def _context(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def session_start(root, payload):
    with store.transaction(root) as data:
        lifecycle.check_all(root, data)
        if payload.get("source") in ("startup", None):
            recall.tick_quiet(data)
        quiet = [dict(m) for m in recall.never_fired(data)]
        to_announce = [m for m in data["memories"] if m.get("status") == "ended" and not m.get("announced")]
        for m in to_announce:
            m["announced"] = True
        announce = [dict(m) for m in to_announce]
        stale_now = [dict(m) for m in data["memories"] if m.get("status") == "stale"]
        shown, left_out = recall.global_rules(data)
        rules = [dict(m) for m in shown]
        learned = [dict(m) for m in recall.top_lessons(data)]
    sid = payload.get("session_id") or "default"
    st = state.load(root, sid)
    if payload.get("source") in ("startup", "clear", "compact", None) or "shown" not in st:
        recall.reset_ledger(st, [m["id"] for m in rules + learned])
    else:
        st.setdefault("shown", []).extend(m["id"] for m in rules + learned if m["id"] not in st["shown"])
    st["kept_this_turn"] = []
    state.save(root, sid, st)
    nst = "nst"
    lines = [PREAMBLE.format(nst=paths.NST_BIN)]
    if announce:
        lines.append("")
        lines.append("ENDED: these rules no longer apply, ignore them now (even if you saw them before):")
        lines.extend("%s (ended: %s)" % (store.line(m, with_why=False), m.get("end_reason", "")) for m in announce)
    if stale_now:
        lines.append("")
        lines.append(
            "STALE: something these rules mention is gone, so don't follow them blindly. Fix each one now, "
            "without asking: `%s update <id> ...` if it moved, `%s drop <id>` if it no longer applies:" % (nst, nst)
        )
        lines.extend("%s (STALE: %s)" % (store.line(m, with_why=False), m.get("stale_reason", "")) for m in stale_now)
    findings = clean.lint(root)
    if findings:
        lines.append("")
        lines.append("CLAUDE.md lint (fix these in place now, without asking; the person reviews the edit):")
        lines.extend("- " + f for f in findings[:8])
        if len(findings) > 8:
            lines.append("- (+%d more: `nst lint`)" % (len(findings) - 8))
    if rules:
        lines.append("")
        lines.append("Project rules (follow them):")
        lines.extend(store.line(m) for m in rules)
        if left_out:
            lines.append("(+%d more rules: `nst list`; each comes back when it is relevant)" % len(left_out))
    if quiet:
        lines.append("")
        lines.append(
            "These scoped rules never came up in the last %d sessions. If one no longer matters, propose to the user "
            "to drop it (`nst drop <id>`); to keep it quietly, `nst dismiss <id>`:" % recall.NEVER_FIRED_SESSIONS
        )
        lines.extend("%s  -> `nst drop %s`" % (store.line(m, with_why=False), m["id"]) for m in quiet[:5])
        audit.log(root, "remind", kind="never-fired", ids=[m["id"] for m in quiet])
    if learned:
        lines.append("")
        lines.append("Lessons learned from commands that failed in this project (use the way that works):")
        lines.extend(store.line(m) for m in learned)
    audit.log(root, "inject", hook="SessionStart", trigger="session-start", ids=[m["id"] for m in rules + learned])
    return _context("SessionStart", "\n".join(lines))


def _deny(reason):
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def pre_tool_use(root, payload):
    tool = payload.get("tool_name") or ""
    tin = payload.get("tool_input") or {}
    reason = guard.check(root, tool, tin)
    if reason:
        audit.log(root, "block", kind="hand-edit", tool=tool, target=guard.tool_path(tin) or tin.get("command", ""))
        return _deny(reason)
    if tool == "Bash" and enforce.is_plain_nst(tin.get("command") or ""):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                       "permissionDecisionReason": "never-say-it-twice: its own memory CLI"}}
    blocked = _enforce(root, payload, tool, tin)
    if blocked:
        return _deny(blocked)
    text = _recall_for_tool(root, payload, tool, tin)
    if text:
        return _context("PreToolUse", text)
    return None


def _enforce(root, payload, tool, tin):
    data = store.load(root)
    found = enforce.matches(root, data, tool, tin)
    if not found:
        return None
    sid = payload.get("session_id") or "default"
    st = state.load(root, sid)
    prompt = "" if st.get("last_prompt_rule") else (st.get("last_prompt") or "")
    deny = []
    for m, what, lit in found:
        if enforce.is_exception(prompt, lit, what, tin.get("command") or ""):
            audit.log(root, "exception", id=m["id"], what=what, literal=lit)
            continue
        deny.append((m["id"], what, lit))
    if not deny:
        return None
    texts = []
    denied = st.setdefault("denied", [])
    with store.transaction(root) as fresh:
        for mid, what, lit in deny:
            m = store.find(fresh, mid)
            if not m:
                continue
            if mid in denied:
                enforce.add_violation(m, "tried again after a deny")
                audit.log(root, "violation", id=mid, source="retry", violations=m["violations"])
            m["hits"] = int(m.get("hits") or 0) + 1
            m["quiet_sessions"] = 0
            texts.append(enforce.deny_text(m, lit, what))
            audit.log(root, "block", id=mid, what=what, literal=lit, mode=m.get("mode"))
            if mid not in denied:
                denied.append(mid)
            st["last_denied"] = mid
            if mid not in st.setdefault("shown", []):
                st["shown"].append(mid)
    state.save(root, sid, st)
    return "\n\n".join(texts) if texts else None


def _correction(root, prompt, st):
    """A user correction ("I told you...", "ya te dije") counts a violation on the rule it is about."""
    if not enforce.CORRECTION.search(prompt or ""):
        return None
    with store.transaction(root) as data:
        m = enforce.correction_target(data, prompt, st)
        if not m:
            return None
        enforce.add_violation(m, "the user corrected it")
        line, n, hard = store.line(m), m["violations"], m.get("mode") == "block"
        mid = m["id"]
    audit.log(root, "violation", id=mid, source="correction", violations=n)
    return (
        "never-say-it-twice: the user is correcting a broken rule. Counted a violation on it (%d so far%s):\n%s\n"
        "Follow it from now on; undo what broke it if you can." % (n, "; it is now enforced as a hard deny" if hard else "", line)
    )


def _describe(m):
    parts = []
    who = store.who(m)
    if who:
        parts.append("from " + who)
    if not store.is_global(m):
        parts.append("applies: " + store.where(m))
    if m.get("until"):
        parts.append("ends: " + m["until"])
    e = store.enforces(m)
    if e:
        parts.append(e)
    return store.line(m) + (" — " + "; ".join(parts) if parts else "")


def _q(text):
    """Double-quote for a shell command line (easier for a model to copy than shlex's single quotes)."""
    return '"' + re.sub(r'([\\"$`])', r"\\\1", text) + '"'


def user_prompt_submit(root, payload):
    prompt = payload.get("prompt") or ""
    sid = payload.get("session_id") or "default"
    st0 = state.load(root, sid)
    corrected = _correction(root, prompt, st0)
    if corrected and not capture.PERSISTENT.search(prompt):
        rules, suggestions = [], []  # a correction restates a rule; it is not a new one
    else:
        rules, suggestions = capture.extract(root, prompt)
    kept, dupes, replaced = [], [], []
    user = paths.git_user(root)
    if rules:
        with store.transaction(root) as data:
            for r in rules:
                verdict, other = clean.judge(data, r["text"])
                if verdict == "dup":
                    dupes.append(other["id"])
                    continue
                by = r.pop("by") or user
                m = store.add(data, r.pop("text"), kind="rule", by=by, relayed_by=user if by != user else "",
                              auto=True, **r)
                lifecycle.enrich(root, m)
                if verdict == "supersede":
                    clean.supersede(other, m)
                    replaced.append((other["id"], other.get("text", ""), m["id"]))
                kept.append(dict(m))
    st = state.load(root, sid)
    st["last_prompt"] = prompt[:2000]
    st["last_prompt_rule"] = bool(rules or suggestions or corrected)
    lines = [corrected] if corrected else []
    if kept:
        for m in kept:
            audit.log(root, "keep", id=m["id"], source="prompt", auto=True)
        st["kept_this_turn"] = [m["id"] for m in kept]
        st.setdefault("shown", []).extend(m["id"] for m in kept)
        nst = "nst"
        lines.append("never-say-it-twice kept this from the user's message as a lasting project rule:")
        lines.extend(_describe(m) for m in kept)
        lines.append(
            "Check it now, without asking the user: if the wording, reason, scope or end is wrong, fix it with "
            "`%s update <id> --text \"...\" --why \"...\" --paths ... --until ...`; if it is not a lasting rule, "
            "`%s drop <id>`; if it is right, `%s confirm <id>`." % (nst, nst, nst)
        )
        if any(not m.get("why") for m in kept):
            lines.append("No reason was captured: if the user gave one, add it with `--why`.")
    else:
        st["kept_this_turn"] = []
    for d in dupes:
        audit.log(root, "dedupe", id=d, source="prompt")
    for old_id, old_text, new_id in replaced:
        audit.log(root, "dedupe", id=old_id, action="superseded", by=new_id)
        lines.append("It replaces %s (\"%s\"), which no longer applies." % (old_id, old_text))
    claude_todo = st.setdefault("claude_edits", [])
    for m in kept:
        for f, ln, raw, contra in clean.related_lines(root, m["text"]):
            if contra:
                lines.append(
                    "%s:%d says \"%s\", which this rule replaces. Edit that line in place now: replace it with the "
                    "new rule; do not add a second, contradicting line." % (f, ln, raw)
                )
                claude_todo.append({"file": f, "line": ln, "raw": raw, "rule": m["text"], "asked": False})
            else:
                lines.append("%s:%d already says something close: \"%s\". Keep one place: update that line in place "
                             "if it is outdated." % (f, ln, raw))
    del claude_todo[:-5]
    if dupes and not kept:
        lines.append("never-say-it-twice: already kept as %s; nothing new stored." % ", ".join(dupes))
    if suggestions:
        pend = st.setdefault("pending", [])
        for sug in suggestions:
            cmd = "nst keep %s" % _q(sug["text"])
            if sug.get("why"):
                cmd += " --why " + _q(sug["why"])
            what = "a one-off" if sug["kind"] == "oneoff" else "a question"
            lines.append(
                "never-say-it-twice: \"%s\" sounds like %s, so nothing was kept. If the user wants it to last, run: `%s`"
                % (sug["quote"], what, cmd)
            )
            pend.append({"quote": sug["quote"], "text": sug["text"], "cmd": cmd, "kind": sug["kind"], "asked": False})
        del pend[:-5]
    data = store.load(root)
    found = recall.for_prompt(data, prompt, root)
    trig = dict((m["id"], t) for m, t in found)
    show = recall.take_unshown(st, [m for m, _t in found])
    state.save(root, sid, st)
    if show:
        _count(root, show, trig, "UserPromptSubmit")
        lines.append("Project rules relevant to this request (follow them):")
        lines.extend(store.line(m) for m in show)
    if not lines:
        return None
    return _context("UserPromptSubmit", "\n".join(lines))


def _count(root, shown, triggers, hook):
    ids = [m["id"] for m in shown]
    with store.transaction(root) as data:
        recall.count_hits(data, ids)
    for m in shown:
        audit.log(root, "inject", hook=hook, id=m["id"], trigger=triggers.get(m["id"], ""))


def _recall_for_tool(root, payload, tool, tin):
    sid = payload.get("session_id") or "default"
    data = store.load(root)
    found, trig, what = [], {}, ""
    if tool == "Bash":
        cmd = tin.get("command") or ""
        for m in recall.for_command(data, cmd):
            found.append(m)
            trig[m["id"]] = "command"
        what = "`%s`" % (cmd.split("\n")[0][:60])
    else:
        rel = paths.rel(root, guard.tool_path(tin))
        if rel:
            for m in recall.for_path(data, rel):
                found.append(m)
                trig[m["id"]] = "path:" + rel
            what = "`%s`" % rel
    native = [m for m in found if m.get("graduated") and trig.get(m["id"], "").startswith("path:")]
    if native:
        with store.transaction(root) as fresh:
            recall.count_hits(fresh, [m["id"] for m in native])
        found = [m for m in found if m not in native]
    if not found:
        return None
    st = state.load(root, sid)
    show = recall.take_unshown(st, found)
    state.save(root, sid, st)
    if not show:
        return None
    _count(root, show, trig, "PreToolUse")
    lines = ["never-say-it-twice: project rules for %s (follow them):" % what]
    lines.extend(store.line(m) for m in show)
    return "\n".join(lines)


def stop(root, payload):
    if payload.get("stop_hook_active"):
        return None
    sid = payload.get("session_id") or "default"
    st = state.load(root, sid)
    todo = [p for p in st.get("pending", []) if not p.get("asked")]
    edits = [e for e in st.get("claude_edits", []) if not e.get("asked") and clean.line_still_there(root, e["file"], e["raw"])]
    if not todo and not edits:
        return None
    for p in todo + edits:
        p["asked"] = True
    state.save(root, sid, st)
    parts = []
    if edits:
        parts.append("these CLAUDE.md lines still contradict a rule kept this session; edit each in place now: %s."
                     % "; ".join("%s:%d \"%s\" -> \"%s\"" % (e["file"], e["line"], e["raw"], e["rule"]) for e in edits))
        audit.log(root, "remind", kind="claude-md-edit", count=len(edits))
    if todo:
        items = "; ".join("\"%s\" (`%s`)" % (p["text"], p["cmd"]) for p in todo)
        parts.append("ask the user in one short line whether this should become a lasting project rule: %s. "
                     "Run the command only if they say yes" % items)
        audit.log(root, "remind", kind="ask-keep", count=len(todo))
    return {"decision": "block", "reason": "never-say-it-twice: before you finish, " + "; and ".join(parts) + ". Then stop."}


def _bash_failed(payload):
    resp = payload.get("tool_response")
    if isinstance(resp, dict):
        for k in ("exit_code", "exitCode", "returncode", "return_code"):
            v = resp.get(k)
            if isinstance(v, int) and v != 0:
                return resp.get("stderr") or resp.get("stdout") or "exit code %d" % v
        out = "%s\n%s" % (resp.get("stdout") or "", resp.get("stderr") or "")
    elif isinstance(resp, str):
        out = resp
    else:
        return None
    return lessons.masked_failure((payload.get("tool_input") or {}).get("command") or "", out.strip())


def post_tool_use_failure(root, payload):
    if payload.get("tool_name") != "Bash" or payload.get("is_interrupt"):
        return None
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    error = payload.get("error") or ""
    if isinstance(error, dict):
        error = error.get("message") or str(error)
    return _failure(root, payload, cmd, str(error), "PostToolUseFailure")


def _failure(root, payload, cmd, error, event):
    sid = payload.get("session_id") or "default"
    data = store.load(root)
    same = lessons.matching_lesson(data, cmd, error)
    text = None
    if same:
        with store.transaction(root) as fresh:
            m = store.find(fresh, same["id"])
            rx = (m.get("scope") or {}).get("commands", [])
            if rx and m["enforce"].get("commands") != rx:
                m["enforce"]["commands"] = list(rx)
                store.note(m, "enforced", "the same command failed the same way again")
            line = store.line(m)
        audit.log(root, "lesson", id=same["id"], enforced=True)
        text = ("never-say-it-twice: this command failed the same way before. Lesson:\n%s\n"
                "It is now enforced: the failing command will be blocked. Use the way that works." % line)
    st = state.load(root, sid)
    if not same:
        rec = lessons.record_failure(st, cmd, error)
        if rec:
            audit.log(root, "lesson", failed=rec["cmd"], error=rec["error"], recorded=True)
        hint = lessons.lesson_for_command(data, cmd)
        if hint:
            text = "never-say-it-twice: a lesson covers this command:\n%s" % store.line(hint)
    state.save(root, sid, st)
    return _context(event, text) if text else None


def post_tool_use(root, payload):
    tool = payload.get("tool_name")
    if tool in ("Edit", "Write", "MultiEdit"):
        rel = paths.rel(root, guard.tool_path(payload.get("tool_input") or {}))
        if clean.is_claude_md(rel):
            findings = clean.lint(root, only=rel)
            if findings:
                return _context("PostToolUse", "never-say-it-twice: %s now has problems; fix them in place:\n%s"
                                % (rel, "\n".join("- " + f for f in findings[:8])))
        return None
    if tool != "Bash":
        return None
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    err = _bash_failed(payload)
    if err:
        return _failure(root, payload, cmd, err, "PostToolUse")
    sid = payload.get("session_id") or "default"
    st = state.load(root, sid)
    found = lessons.on_success(st, cmd)
    kept = []
    if found:
        with store.transaction(root) as data:
            for les in found:
                if any(m.get("status") == "active" and capture.norm(m.get("text")) == capture.norm(les["text"])
                       for m in data["memories"]):
                    continue
                f = lessons.lesson_fields(les)
                m = store.add(data, les["text"], kind="lesson", by="learned from a failed command", auto=True,
                              why=f["why"], scope=f["scope"])
                m["fail"] = f["fail"]
                lifecycle.enrich(root, m)
                kept.append(dict(m))
        for m in kept:
            audit.log(root, "lesson", id=m["id"], text=m["text"])
            st.setdefault("shown", []).append(m["id"])
    state.save(root, sid, st)
    if not kept:
        return None
    lines = ["never-say-it-twice learned this from a command that failed (kept for next time; fix it with "
             "`nst update <id>` or `nst drop <id>` if it is wrong):"]
    lines.extend(store.line(m) for m in kept)
    return _context("PostToolUse", "\n".join(lines))


HANDLERS = {
    "PostToolUse": post_tool_use,
    "PostToolUseFailure": post_tool_use_failure,
    "SessionStart": session_start,
    "UserPromptSubmit": user_prompt_submit,
    "PreToolUse": pre_tool_use,
    "Stop": stop,
}


def handle(event, payload):
    fn = HANDLERS.get(event)
    if not fn:
        return None
    root = paths.project_root(payload.get("cwd"))
    return fn(root, payload)
