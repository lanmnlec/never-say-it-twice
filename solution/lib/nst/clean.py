"""Clean instructions: no near-duplicates, replace instead of contradict, short and true CLAUDE.md files.

- similarity: token Jaccard over stemmed, stopword-free words
- contradiction: same subject with opposite polarity (use X / never X), a swapped "X instead of Y",
  or a positive use of what another line forbids
- supersede: a reversal or a changed value (2 -> 4 decimals) replaces the old rule
- lint: CLAUDE.md files (root, nested, .claude/rules, CLAUDE.local.md): duplicate lines, lines that contradict
  each other, backticked paths and npm/make scripts that no longer exist
"""
import os
import re

from . import paths
from .capture import FORBID_PATTERNS, SKIP_DIRS
from .stale import NOT_SCRIPTS, make_targets, npm_scripts
from .util import STOP, stem

NEAR_DUP = 0.7
RELATED = 0.3
NEG = re.compile(r"\b(?:never|don't|do not|dont|no|not|avoid|stop using|nunca|jamás|jamas|without|sin|ban|banned|forbidden|prohibited)\b", re.I)
POLARITY_WORDS = {"never", "don't", "dont", "do", "not", "no", "avoid", "stop", "always", "nunca", "siempre", "jamás",
                  "jamas", "must", "should", "use", "using", "uses", "usa", "usar", "please", "prefer", "without", "sin",
                  "ban", "banned", "forbidden", "prohibited"}
REPLACE_WORDS = re.compile(
    r"\b(?:no longer|not anymore|any ?more|instead of what|changed (?:our|my) mind|scratch that|actually|now we|"
    r"we now|from now on|going forward|ya no|en adelante|a partir de ahora|cambiamos|ahora)\b",
    re.I,
)


def words(text):
    return [w for w in re.findall(r"[a-z0-9áéíóúñ][a-z0-9áéíóúñ_.\-]*", (text or "").lower()) if w.strip(".-")]


def tokset(text, drop_polarity=False):
    out = set()
    for w in words(text):
        w = w.strip(".-")
        if w in STOP and w not in ("never", "always", "not", "no", "nunca", "siempre"):
            continue
        if drop_polarity and w in POLARITY_WORDS:
            continue
        if len(w) > 1 or w.isdigit():
            out.add(stem(w))
    return out


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def similarity(t1, t2):
    return jaccard(tokset(t1, True), tokset(t2, True))


def instead_pair(text):
    for rx in FORBID_PATTERNS:
        m = rx.search(text or "")
        if m:
            return m.group("x").lower().strip("`'\".,"), m.group("y").lower().split()[0].strip("`'\".,")
    return None


def negative(text):
    return bool(NEG.search(text or ""))


def contradiction(a, b):
    """How two instructions conflict: "swap" | "polarity" | "uses" (one uses what the other replaces) | None."""
    pa, pb = instead_pair(a), instead_pair(b)
    if pa and pb and pa[0] == pb[1] and pa[1] == pb[0]:
        return "swap"
    if negative(a) != negative(b):
        ra, rb = tokset(a, True), tokset(b, True)
        if ra and rb and jaccard(ra, rb) >= 0.6:
            return "polarity"
    for (pair, other) in ((pa, b), (pb, a)):
        if pair and not instead_pair(other):
            x, y = pair
            ow = [stem(w.strip(".-`")) for w in words(other)]
            if stem(y) in ow and stem(x) not in ow and not negative(other):
                # "Use pnpm instead of npm" vs "Use npm to install" / "Run `npm run build`"
                return "uses"
    return None


def contradicts(a, b):
    return contradiction(a, b) is not None


def value_change(old, new):
    """Same rule with only numbers/values changed: 'round to 2 decimals' -> 'round to 4 decimals'."""
    num = re.compile(r"^v?\d[\d.]*[a-z%]*$")
    a, b = tokset(old, True), tokset(new, True)
    diff = a ^ b
    if not diff or not all(num.match(d) for d in diff):
        return False
    rest_a = {t for t in a if not num.match(t)}
    rest_b = {t for t in b if not num.match(t)}
    return len(rest_a) >= 3 and rest_a == rest_b


def judge(data, text, allow_value_change=True):
    """How a new rule relates to live ones: ("dup", m) | ("supersede", m) | ("new", related_list).
    allow_value_change: the user restating a rule with a new value (prompt capture) replaces it."""
    live = [m for m in data["memories"] if m.get("status") in ("active", "stale")]
    best, best_sim = None, 0.0
    related = []
    for m in live:
        s = similarity(m.get("text"), text)
        if contradicts(m.get("text"), text) or (allow_value_change and value_change(m.get("text"), text)):
            return "supersede", m
        if s > best_sim:
            best, best_sim = m, s
        if s >= RELATED:
            related.append(m)
    if best is not None and best_sim >= NEAR_DUP:
        return "dup", best
    return "new", related


def supersede(old, new):
    from .store import note
    from .util import now_iso

    old["status"] = "superseded"
    old["ended_at"] = now_iso()
    old["end_reason"] = "replaced by %s" % new["id"]
    old["superseded_by"] = new["id"]
    note(old, "superseded", "by %s" % new["id"])
    note(new, "supersedes", "supersedes %s: %s" % (old["id"], old.get("text", "")))


# ---------- CLAUDE.md files ----------


def claude_files(root):
    out = []
    for name in ("CLAUDE.md", "CLAUDE.local.md", os.path.join(".claude", "CLAUDE.md")):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            out.append(p)
    rules = os.path.join(root, ".claude", "rules")
    if os.path.isdir(rules):
        for d, _dirs, files in os.walk(rules):
            for f in sorted(files):
                if f.endswith(".md") and not f.startswith("nst-"):
                    out.append(os.path.join(d, f))
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
        if os.path.abspath(d) == os.path.abspath(root):
            continue
        if d.count(os.sep) - root.count(os.sep) > 4:
            dirs[:] = []
        for f in ("CLAUDE.md", "CLAUDE.local.md"):
            if f in files:
                out.append(os.path.join(d, f))
    return out


def instruction_lines(path):
    """[(lineno, raw, text)] for lines that read as instructions (bullets / sentences, not headings or code)."""
    out = []
    try:
        with open(path, errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    fence = False
    for i, raw in enumerate(lines, 1):
        s = raw.strip()
        if s.startswith("```") or s.startswith("~~~"):
            fence = not fence
            continue
        if fence or not s or s.startswith(("#", "<!--", "|", ">", "---", "@")):
            continue
        text = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", s).strip()
        if len(tokset(text)) < 2:
            continue
        out.append((i, raw, text))
    return out


def rel(root, p):
    return paths.rel(root, p) or p


BACKTICK = re.compile(r"`([^`\n]{2,120})`")
SCRIPT = re.compile(r"\b(?:(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?|make\s+)([\w:.\-]+)")


def dead_refs(root, path, text):
    """Backticked paths and npm/make scripts in a line that no longer exist."""
    out = []
    base = os.path.dirname(path)
    scripts = npm_scripts(root) if os.path.isfile(os.path.join(root, "package.json")) else None
    targets = make_targets(root) if any(os.path.isfile(os.path.join(root, n)) for n in ("Makefile", "makefile", "GNUmakefile")) else None
    for tick in BACKTICK.findall(text):
        t = tick.strip()
        sm = re.match(r"^(npm|pnpm|yarn|bun)\s+(?:run\s+)?([\w:.\-]+)|^make\s+([\w:.\-]+)", t)
        if sm:
            name = sm.group(2) or sm.group(3)
            if sm.group(3) and targets is not None and name not in targets:
                out.append("`%s`, but there is no make target `%s`" % (t, name))
            elif sm.group(2) and scripts is not None and name not in NOT_SCRIPTS and name not in scripts \
                    and (" run " in " %s " % t or sm.group(1) != "npm"):
                out.append("`%s`, but there is no npm script `%s`" % (t, name))
            continue
        if " " in t or re.search(r"[<>{}$~*|=()]|://", t) or t.startswith("-"):
            continue
        if "/" not in t and not re.search(r"\.[A-Za-z0-9]{1,6}$", t):
            continue
        if re.match(r"^[\w.]+\.[a-z]+\(?\)?$", t) and "/" not in t and not os.path.exists(os.path.join(root, t)):
            # console.log, os.path.join: code, not a file
            if not re.search(r"\.(?:md|json|ya?ml|toml|txt|sh|py|js|ts|tsx|jsx|rb|go|rs|java|cfg|ini|lock|env|sql|css|html)$", t):
                continue
        p = t[2:] if t.startswith("./") else t
        if os.path.exists(os.path.join(root, p)) or os.path.exists(os.path.join(base, p)) or p.startswith("/"):
            continue
        out.append("`%s`, which does not exist" % t)
    return out


def lint(root, only=None, memories=None):
    """Findings: list of strings. `only` limits to findings touching that file."""
    files = claude_files(root)
    entries = []
    for p in files:
        for ln, raw, text in instruction_lines(p):
            entries.append((rel(root, p), ln, text, p))
    contra, dups, dead, uses = [], [], [], {}
    for i, (f1, l1, t1, _p1) in enumerate(entries):
        s1 = tokset(t1)
        for f2, l2, t2, _p2 in entries[i + 1:]:
            if only and only not in (f1, f2):
                continue
            if jaccard(s1, tokset(t2)) >= 0.85:
                dups.append("%s:%d and %s:%d say the same thing: keep one (\"%s\")" % (f1, l1, f2, l2, _short(t1)))
                continue
            kind = contradiction(t1, t2)
            if kind in ("swap", "polarity"):
                contra.append("%s:%d and %s:%d contradict each other: \"%s\" vs \"%s\"; keep the one that is true now"
                              % (f1, l1, f2, l2, _short(t1), _short(t2)))
            elif kind == "uses":
                # group: the line that replaces a tool vs every line still using it
                if instead_pair(t1):
                    uses.setdefault((f1, l1, t1), []).append("%s:%d" % (f2, l2))
                else:
                    uses.setdefault((f2, l2, t2), []).append("%s:%d" % (f1, l1))
    for f1, l1, t1, p1 in entries:
        if only and only != f1:
            continue
        for d in dead_refs(root, p1, t1):
            dead.append("%s:%d mentions %s: update or remove that line" % (f1, l1, d))
    used = []
    for (f, l, t), where in uses.items():
        pair = instead_pair(t)
        used.append("%s:%d says \"%s\", but %s still use%s `%s`: contradict each other; update them in place"
                    % (f, l, _short(t), ", ".join(where[:4]), "s" if len(where) == 1 else "", pair[1] if pair else "it"))
    findings = contra + dups + dead + used
    for p in files:
        r = rel(root, p)
        if only and only != r:
            continue
        try:
            n = sum(1 for _ in open(p, errors="replace"))
        except OSError:
            n = 0
        if n > 200:
            findings.append("%s is %d lines long: keep it short (under ~200), move details to scoped rules" % (r, n))
    return findings


def related_lines(root, text):
    """CLAUDE.md lines related to a new rule: [(file, line, raw, contradicts)]."""
    out = []
    t = tokset(text)
    for p in claude_files(root):
        for ln, raw, line in instruction_lines(p):
            c = contradicts(text, line)
            s = jaccard(t, tokset(line))
            if c or s >= 0.5:
                out.append((rel(root, p), ln, raw.strip(), c))
    out.sort(key=lambda x: (not x[3],))
    return out[:3]


def line_still_there(root, f, raw):
    try:
        with open(os.path.join(root, f), errors="replace") as fh:
            return any(l.strip() == raw.strip() for l in fh)
    except OSError:
        return False


def _short(t, n=70):
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1] + "…"


def is_claude_md(rel_path):
    if not rel_path:
        return False
    base = rel_path.rsplit("/", 1)[-1]
    if base in ("CLAUDE.md", "CLAUDE.local.md"):
        return True
    return rel_path.startswith(".claude/rules/") and rel_path.endswith(".md") and not base.startswith("nst-")
