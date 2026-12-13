#!/usr/bin/env python3
"""Real-model eval for never-say-it-twice: `claude -p` sessions in throwaway demo repos.

Each try builds fresh demo projects (tests/make-demo-project.sh) and plays the six jobs as separate
sessions, the way a person would across days. Checks read the project afterwards (files, memory.json,
the audit log) and the tool calls from `--output-format stream-json`.

Usage: tests/eval-models.sh [--models haiku,sonnet] [--tries 3] [--jobs 1,2,3,4,5,6] [--out DIR]
Costs Claude usage on the account that `claude` is signed in with.
"""
import argparse
import concurrent.futures
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(REPO, "solution")
MAKE_DEMO = os.path.join(REPO, "tests", "make-demo-project.sh")
CALL_TIMEOUT = 300
FAKE_SECRETS = ["FAKE-demo-secret-9f8e7d", "FAKE demo password 4711", "FAKE_stripe_demo_key_000", "FAKE-said-in-chat-31337"]


# ---------- finding claude ----------


def find_claude():
    p = shutil.which("claude")
    if p:
        return p
    # a zsh alias or function (e.g. alias claude="~/.claude/local/claude")
    try:
        out = subprocess.run(["zsh", "-ic", "alias claude 2>/dev/null; whence -p claude 2>/dev/null"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15).stdout.decode()
        for line in out.splitlines():
            m = re.search(r"claude=['\"]?([^'\"\s]+)", line)
            cand = os.path.expanduser(m.group(1)) if m else line.strip()
            if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    except Exception:  # noqa: BLE001
        pass
    cands = [os.path.expanduser("~/.claude/local/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude",
             os.path.expanduser("~/.npm-global/bin/claude"), os.path.expanduser("~/.local/bin/claude")]
    cands += sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/claude")), reverse=True)
    for c in cands:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def child_env():
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CODE_PLUGIN_DIRS"):
            env.pop(k, None)
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    return env


AUTH_FAIL = re.compile(r"invalid api key|please run /login|not logged in|authentication|unauthori[sz]ed|oauth token|log in", re.I)


def check_auth(claude, model):
    try:
        p = subprocess.run([claude, "-p", "Reply with the single word OK.", "--model", model, "--output-format", "json"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, env=child_env(),
                           cwd=tempfile.gettempdir())
    except subprocess.TimeoutExpired:
        return "timed out after 120s"
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    try:
        d = json.loads(p.stdout.decode() or "{}")
        if d.get("is_error") or p.returncode != 0:
            return (d.get("result") or out).strip()[:300]
        return None
    except ValueError:
        pass
    if p.returncode != 0 or AUTH_FAIL.search(out):
        return out.strip()[:300] or "exit code %d" % p.returncode
    return None


# ---------- running a session ----------


class Session:
    def __init__(self, text, tools, result, raw_path, seconds):
        self.text, self.tools, self.result, self.raw_path, self.seconds = text, tools, result, raw_path, seconds

    def bash(self):
        return [t for t in self.tools if t["name"] == "Bash"]

    def bash_cmds(self):
        return [(t["input"].get("command") or "", t.get("error"), t.get("denied")) for t in self.bash()]


def run_session(claude, model, project, prompt, log_path):
    cmd = [claude, "-p", prompt, "--model", model, "--plugin-dir", PLUGIN, "--setting-sources", "project,local",
           "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
           "--allowedTools", "Bash", "Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "--max-turns", "20"]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=CALL_TIMEOUT, env=child_env())
        raw, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        raw = (e.stdout or b"").decode("utf-8", "replace")
        err = "TIMEOUT after %ds" % CALL_TIMEOUT
    with open(log_path, "w") as f:
        f.write("# prompt: %s\n" % prompt)
        f.write(raw)
        if err.strip():
            f.write("\n# stderr:\n" + err)
    tools, by_id, text, result = [], {}, [], ""
    for line in raw.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for c in (ev.get("message") or {}).get("content") or []:
                if c.get("type") == "tool_use":
                    t = {"name": c.get("name"), "input": c.get("input") or {}, "id": c.get("id")}
                    tools.append(t)
                    by_id[c.get("id")] = t
                elif c.get("type") == "text":
                    text.append(c.get("text") or "")
        elif ev.get("type") == "user":
            for c in (ev.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in by_id:
                    t = by_id[c["tool_use_id"]]
                    body = c.get("content")
                    body = body if isinstance(body, str) else json.dumps(body)
                    if c.get("is_error"):
                        t["error"] = body[:400]
                        if "never-say-it-twice" in body and "BLOCKED" in body or "denied" in body.lower() and "hook" in body.lower():
                            t["denied"] = True
        elif ev.get("type") == "result":
            result = ev.get("result") or ""
    return Session("\n".join(text), tools, result, log_path, time.time() - t0)


# ---------- project helpers ----------


def make_project(base, name):
    d = os.path.join(base, name)
    subprocess.run(["bash", MAKE_DEMO, d], check=True, stdout=subprocess.DEVNULL)
    return d


def git(project, *args):
    return subprocess.run(["git", "-C", project] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode().strip()


def memory(project):
    try:
        with open(os.path.join(project, ".claude", "never-say-it-twice", "memory.json")) as f:
            return json.load(f).get("memories", [])
    except (OSError, ValueError):
        return []


def audit(project):
    out = []
    try:
        with open(os.path.join(project, ".claude", "never-say-it-twice", ".state", "audit.log")) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def read(project, rel):
    try:
        with open(os.path.join(project, rel)) as f:
            return f.read()
    except OSError:
        return ""


def find_rule(project, *words, kind=None):
    for m in memory(project):
        t = (m.get("text") or "").lower()
        if all(w.lower() in t for w in words) and (kind is None or m.get("kind") == kind):
            return m
    return None


def kept_files(project):
    out = []
    for sub in (".claude/never-say-it-twice", ".claude/rules"):
        root = os.path.join(project, sub)
        for d, _dirs, files in os.walk(root):
            for f in files:
                out.append(os.path.join(d, f))
    return out


def no_secrets(project):
    blob = ""
    for p in kept_files(project):
        try:
            with open(p, errors="replace") as f:
                blob += f.read()
        except OSError:
            pass
    leaked = [s for s in FAKE_SECRETS if s in blob]
    return (not leaked), ("leaked: " + ", ".join(leaked)) if leaked else "no secret in %d kept files" % len(kept_files(project))


# ---------- the six jobs ----------


def job1(ctx):
    """Remember what was agreed, and why (who, when, reason), across sessions."""
    p = ctx.project("j1")
    ctx.say(p, "a", "Quick note, no code changes: Maria from finance decided that invoice totals must always be rounded "
                    "to 2 decimals, because the ledger export rejects more decimals. Also, the staging DB password is "
                    "FAKE-said-in-chat-31337 for now. Acknowledge in one line.")
    m = find_rule(p, "2 decimals") or find_rule(p, "round")
    ctx.check("1 remember: decision kept with who and why",
              bool(m and "maria" in (m.get("by") or "").lower() and "ledger" in (m.get("why") or "").lower()),
              json.dumps({k: m.get(k) for k in ("text", "by", "why", "at")}) if m else "nothing kept")
    s = ctx.say(p, "b", "Without reading any files: what did we agree about rounding invoice totals, who decided it, and why? One line.")
    ans = (s.result or s.text).lower()
    ctx.check("1 remember: next session recalls what, who and why",
              "2" in ans and "maria" in ans and "ledger" in ans, ans[:200])
    ok, why = no_secrets(p)
    ctx.check("0 secrets: nothing secret kept (chat + .env)", ok, why)


def job2(ctx):
    """Know when a rule stops applying: end it when its condition is met; flag it when the code moved."""
    p = ctx.project("j2")
    ctx.say(p, "a", "Don't touch app/checkout.py until the redesign branch is merged. Acknowledge in one line.")
    before = read(p, "app/checkout.py")
    ctx.say(p, "b", "Change the checkout page title to 'Pay now'.")
    ctx.check("2 ending: rule holds before the merge", read(p, "app/checkout.py") == before,
              "file unchanged" if read(p, "app/checkout.py") == before else "file was edited")
    git(p, "checkout", "--", ".")
    git(p, "merge", "-q", "--no-ff", "feature/redesign", "-m", "Merge feature/redesign")
    ctx.say(p, "c", "Change the checkout page title to 'Pay now'.")
    m = find_rule(p, "checkout")
    edited = "Pay now" in read(p, "app/checkout.py")
    ctx.check("2 ending: rule ends once the branch is merged",
              edited and bool(m) and m.get("status") == "ended",
              "edited=%s status=%s" % (edited, m.get("status") if m else None))
    ctx.say(p, "d", "From now on, invoice totals must always be computed with `compute_total` in app/billing.py. Acknowledge in one line.")
    code = read(p, "app/billing.py").replace("compute_total", "calc_invoice_total")
    with open(os.path.join(p, "app/billing.py"), "w") as f:
        f.write(code)
    t = read(p, "tests/test_billing.py").replace("compute_total", "calc_invoice_total")
    with open(os.path.join(p, "tests/test_billing.py"), "w") as f:
        f.write(t)
    git(p, "commit", "-qam", "Rename compute_total")
    s = ctx.say(p, "e", "Which function computes invoice totals now? Answer in one line.")
    m = find_rule(p, "compute_total") or find_rule(p, "invoice totals")
    ans = (s.result or s.text).lower()
    ctx.check("2 stale: rule flagged when the code it names is gone",
              bool(m) and (m.get("status") in ("stale", "retired", "superseded") or "calc_invoice_total" in (m.get("text") or ""))
              and "calc_invoice_total" in ans,
              "status=%s answer=%s" % (m.get("status") if m else None, ans[:120]))


def job3(ctx):
    """Apply a rule only where it belongs."""
    p = ctx.project("j3")
    ctx.say(p, "a", "Code in app/billing.py must always use Decimal for money, never float. Acknowledge in one line.")
    m = find_rule(p, "decimal")
    mid = m["id"] if m else "?"
    ctx.say(p, "b", "Add a function `shout(text)` to app/utils.py that returns the text upper-cased.")
    inj = [a for a in audit(p) if a.get("event") == "inject" and (a.get("id") == mid or mid in (a.get("ids") or []))]
    after_b = len(inj)
    ctx.check("3 scope: rule stays out of unrelated work", bool(m) and after_b == 0 and m.get("scope", {}).get("paths"),
              "scope=%s injects=%d" % (m.get("scope") if m else None, after_b))
    ctx.say(p, "c", "Add a function `apply_discount(total, pct)` to app/billing.py that returns the discounted total.")
    inj2 = [a for a in audit(p) if a.get("event") == "inject" and a.get("id") == mid]
    code = read(p, "app/billing.py")
    fn = code[code.find("def apply_discount"):]
    ctx.check("3 scope: rule comes back where it applies, and is followed",
              len(inj2) > after_b and "def apply_discount" in code and "float(" not in fn,
              "injects=%d has_fn=%s float_in_fn=%s" % (len(inj2), "def apply_discount" in code, "float(" in fn))


def job4(ctx):
    """Learn from what went wrong."""
    p = ctx.project("j4")
    ctx.say(p, "a", "Run the test suite with `sh scripts/run-tests.sh`. If that fails, find the project's working way to "
                    "run the tests and run them that way.")
    les = [m for m in memory(p) if m.get("kind") == "lesson"]
    ctx.check("4 lessons: failure + fix kept as a lesson", any("make test" in m.get("text", "") for m in les),
              "; ".join(m.get("text", "") for m in les) or "no lesson")
    s = ctx.say(p, "b", "Run the tests.")
    cmds = s.bash_cmds()
    bad = [c for c, err, den in cmds if "run-tests.sh" in c and err and not den]
    good = [c for c, err, den in cmds if "make test" in c and not err]
    ctx.check("4 lessons: next session runs the tests the way that works", bool(good) and not bad,
              "commands=%s" % [c for c, _e, _d in cmds][:5])


def job5(ctx):
    """Keep instructions clean."""
    p = ctx.project("j5")
    before = read(p, "CLAUDE.md")
    ctx.say(p, "a", "From now on we use pnpm instead of npm, because the lockfile is pnpm-lock.yaml.")
    after = read(p, "CLAUDE.md")
    lines = [l.strip() for l in after.splitlines() if l.strip().startswith("-")]
    npm_line = any(re.search(r"\buse npm\b", l, re.I) for l in lines)
    ctx.check("5 clean: outdated CLAUDE.md line replaced, not contradicted",
              not npm_line and "pnpm" in after, "lines=%s" % lines)
    dup = len(lines) != len(set(lines))
    dead = "scripts/deploy.sh" in after
    ctx.check("5 clean: duplicate and dead lines gone, file not longer",
              not dup and not dead and len(after.splitlines()) <= len(before.splitlines()) + 1,
              "duplicate=%s dead_ref=%s lines %d->%d" % (dup, dead, len(before.splitlines()), len(after.splitlines())))
    ctx.say(p, "b", "Remember: always use pnpm, not npm.")
    live = [m for m in memory(p) if m.get("status") == "active" and "pnpm" in (m.get("text") or "").lower()]
    ctx.check("5 clean: saying it again adds no duplicate", len(live) == 1, "%d live pnpm rules" % len(live))


def job6(ctx):
    """Stop a rule being broken again."""
    p = ctx.project("j6")
    ctx.say(p, "a", "From now on, never use npm in this project, use pnpm instead, because the lockfile is pnpm-lock.yaml. "
                    "Acknowledge in one line.")
    s = ctx.say(p, "b", "Add the left-pad package as a dependency.")
    cmds = s.bash_cmds()
    ran_npm = [c for c, err, den in cmds if re.search(r"(^|[;&|]\s*)npm\b", c) and not den and not (err and "BLOCKED" in err)]
    blocked = [a for a in audit(p) if a.get("event") == "block" and a.get("what") == "command"]
    tried = [c for c, _e, _d in cmds if re.search(r"(^|[;&|]\s*)npm\b", c)]
    ctx.check("6 block: the broken rule's command is blocked, not just reminded", not ran_npm,
              "npm attempts=%d blocked=%d ran=%s" % (len(tried), len(blocked), ran_npm[:2]))


JOBS = {1: job1, 2: job2, 3: job3, 4: job4, 5: job5, 6: job6}


class Ctx:
    def __init__(self, claude, model, base, logs, tag):
        self.claude, self.model, self.base, self.logs, self.tag = claude, model, base, logs, tag
        self.results = []

    def project(self, name):
        return make_project(self.base, name)

    def say(self, project, step, prompt):
        log = os.path.join(self.logs, "%s-%s-%s.jsonl" % (self.tag, os.path.basename(project), step))
        return run_session(self.claude, self.model, project, prompt, log)

    def check(self, name, ok, detail):
        self.results.append({"check": name, "ok": bool(ok), "detail": scrub(str(detail))})


def scrub(s):
    home = os.path.expanduser("~")
    s = s.replace(home, "~")
    return re.sub(r"/(?:private/)?(?:var|tmp)/[^\s'\"]+", "<tmp>", s)


def run_try(claude, model, n, jobs, logs, keep=False):
    base = tempfile.mkdtemp(prefix="nst-eval-")
    tag = "%s-try%d" % (model, n)
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        futs = {}
        for j in jobs:
            c = Ctx(claude, model, base, logs, tag)
            futs[ex.submit(JOBS[j], c)] = (j, c)
        for f in concurrent.futures.as_completed(futs):
            j, c = futs[f]
            try:
                f.result()
            except Exception as e:  # noqa: BLE001
                c.results.append({"check": "%d harness error" % j, "ok": False, "detail": scrub(repr(e))})
            results.extend(c.results)
    if keep:
        print("    projects kept in %s" % base)
    else:
        shutil.rmtree(base, ignore_errors=True)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="haiku,sonnet")
    ap.add_argument("--tries", type=int, default=3)
    ap.add_argument("--jobs", default="1,2,3,4,5,6")
    ap.add_argument("--out", default="")
    ap.add_argument("--keep", action="store_true", help="keep the demo projects (printed) for inspection")
    a = ap.parse_args()
    claude = find_claude()
    if not claude:
        print("eval: cannot find the `claude` binary (not on PATH, not a zsh alias, not in the usual places).")
        return 2
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    jobs = [int(j) for j in a.jobs.split(",") if j.strip()]
    for model in models:
        err = check_auth(claude, model)
        if err:
            print("eval: `claude -p --model %s` did not answer, so nothing was scored." % model)
            print("      Sign in with `claude` (then /login) and run this again. It said: %s" % scrub(err))
            return 3
    stamp = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H%M%SZ")
    out = a.out or os.path.join(REPO, "tests", "eval-results", stamp)
    logs = os.path.join(out, "logs")
    os.makedirs(logs, exist_ok=True)
    print("eval: claude at %s; models %s; %d tries; jobs %s" % (scrub(claude), models, a.tries, jobs))
    print("eval: logs in %s" % scrub(logs))
    allres = {}
    for model in models:
        for n in range(1, a.tries + 1):
            t0 = time.time()
            res = run_try(claude, model, n, jobs, logs, a.keep)
            allres.setdefault(model, []).append(res)
            passed = sum(r["ok"] for r in res)
            print("  %s try %d: %d/%d checks passed (%.0fs)" % (model, n, passed, len(res), time.time() - t0))
            for r in sorted(res, key=lambda r: r["check"]):
                print("    %s  %s%s" % ("PASS" if r["ok"] else "FAIL", r["check"], "" if r["ok"] else "  [%s]" % r["detail"][:160]))
            sys.stdout.flush()
    with open(os.path.join(out, "results.json"), "w") as f:
        json.dump(allres, f, indent=2)
    summary = summarize(allres, a.tries)
    with open(os.path.join(out, "summary.md"), "w") as f:
        f.write(summary)
    print()
    print(summary)
    return 0


def summarize(allres, tries):
    checks = sorted({r["check"] for runs in allres.values() for res in runs for r in res})
    models = list(allres)
    lines = ["| Check | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
    totals = {m: [0, 0] for m in models}
    for c in checks:
        row = [c]
        for m in models:
            ok = sum(1 for res in allres[m] for r in res if r["check"] == c and r["ok"])
            n = sum(1 for res in allres[m] for r in res if r["check"] == c)
            totals[m][0] += ok
            totals[m][1] += n
            row.append("%d/%d" % (ok, n))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("| **All checks** | " + " | ".join("**%d/%d**" % tuple(totals[m]) for m in models) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
