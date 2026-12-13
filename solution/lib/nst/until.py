"""End conditions: parse them from what the user said. (Evaluation is added in step 4.)

Forms (several may be joined with " or "):
  merged:<branch>          the branch is merged into the current branch (merges older than the rule ignored)
  tag:<glob>               a tag matching the glob exists (created after the rule)
  newtag:                  any tag created after the rule
  date:YYYY-MM-DD          the rule applies through that day
  commit:<regex>           a commit after the rule whose message matches
  exists:<path>            the path exists
  gone:<path>              the path no longer exists
  contains:<path>::<text>  the file contains the text
  version:>=x.y.z          the project's own version reached x.y.z
"""
import datetime
import fnmatch
import json
import os
import re

from . import paths
from .util import now, parse_iso

WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "lunes": 0, "martes": 1, "miercoles": 2, "miércoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "sábado": 5, "domingo": 6,
}
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10,
    "nov": 11, "dec": 12, "ene": 1, "abr": 4, "ago": 8, "dic": 12,
}

UNTIL = re.compile(
    r"\b(?:until|till|til|unless and until|hasta que|hasta)\b\s+(?P<p>.+?)(?=\s*(?:[,;]|\.(?:\s|$)|\bbecause\b|\bsince\b|\bporque\b|\bso that\b|$))",
    re.I,
)
PATHISH = r"[\w./\-*]+"


def find_clause(text):
    m = UNTIL.search(text or "")
    return (m.group(0), m.group("p").strip()) if m else (None, None)


def parse(root, text):
    """Return an end condition string for the sentence, or ''."""
    _clause, phrase = find_clause(text)
    if not phrase:
        return ""
    return parse_phrase(root, phrase)


def parse_phrase(root, phrase):
    p = phrase.strip().strip("`'\"")
    low = p.lower()
    if re.search(r"further notice|nuevo aviso|forever|siempre", low):
        return ""

    m = re.search(r"\bcommit\s+(?:mentioning|with|containing|that says|saying|que diga)\s+[`'\"]?(?P<t>[^`'\"]+)", p, re.I)
    if m:
        return "commit:" + re.escape(m.group("t").strip())

    m = re.search(r"(?P<p>" + PATHISH + r")\s+(?:contains|includes|mentions|has|contenga|incluya)\s+[`'\"]?(?P<t>[^`'\"]+?)[`'\"]?$", p, re.I)
    if m and _pathlike(m.group("p")):
        return "contains:%s::%s" % (_clean_path(m.group("p")), m.group("t").strip())

    m = re.search(r"(?:se\s+)?(?:mergee|fusione|mergeen|fusionen)\s+(?:la\s+rama\s+|el\s+|la\s+)?(?P<b>[\w./\-]+)", p, re.I) or re.search(
        r"(?:(?:the|el|la|our)\s+)?(?P<b>[\w./\-]+)(?:\s+(?:branch|pr|pull request|rama|feature))?\s+"
        r"(?:is\s+|gets\s+|has been\s+|was\s+|se\s+)?(?:merged|lands|landed|is in|mergee|fusione|mergeado|fusionada?)\b",
        p, re.I,
    ) or re.search(r"\b(?:merge|mergeemos|fusionemos)\s+(?:the\s+|la\s+|el\s+)?(?:branch\s+|rama\s+)?(?P<b>[\w./\-]+)", p, re.I) \
        or re.search(r"(?:se\s+)?(?:mergee|fusione)\s+(?:la\s+rama\s+|el\s+|la\s+)?(?P<b>[\w./\-]+)", p, re.I)
    if m and m.group("b").lower() not in ("it", "this", "that", "pr", "branch", "se", "que", "is", "the", "we", "rama"):
        return "merged:" + resolve_branch(root, m.group("b"))

    m = re.search(
        r"(?P<v>v?\d+(?:\.\d+){0,2})\s+(?:ships|is\s+(?:released|out|shipped|live|tagged)|launches|releases|goes\s+(?:out|live)|sale|salga|se\s+publique|se\s+lance)",
        p, re.I,
    ) or re.search(r"(?:release|launch|lanzamiento|salida)\s+(?:of\s+|de\s+(?:la\s+)?)?(?P<v>v?\d+(?:\.\d+){0,2})\b", p, re.I) \
        or re.search(r"(?:ship|release|we\s+ship|we\s+release|publiquemos|lancemos)\s+(?P<v>v?\d+(?:\.\d+){0,2})\b", p, re.I) \
        or re.search(r"\b(?P<v>v\d+(?:\.\d+){0,2})\b", p)
    if m:
        return version_condition(root, m.group("v"))

    m = re.search(r"\bversion\s+(?P<v>\d+\.\d+(?:\.\d+)?)", p, re.I)
    if m:
        return "version:>=" + _full(m.group("v"))

    d = parse_date(p)
    if d:
        return "date:" + d

    if re.search(r"\b(?:next\s+)?(?:release|tag|deploy to prod|próxima versión|proxima version|siguiente versión|release)\b", low):
        return "newtag:"

    m = re.search(r"(?P<p>" + PATHISH + r")\s+(?:is\s+|gets\s+|has been\s+)?(?:removed|deleted|gone|exista? no|se borre|se elimine)", p, re.I)
    if m and _pathlike(m.group("p")):
        return "gone:" + _clean_path(m.group("p"))
    m = re.search(r"(?P<p>" + PATHISH + r")\s+(?:exists|is\s+(?:added|created|there)|lands|exista)", p, re.I)
    if m and _pathlike(m.group("p")):
        return "exists:" + _clean_path(m.group("p"))
    return ""


def _pathlike(s):
    return "/" in s or re.search(r"\.[A-Za-z0-9]{1,8}$", s) is not None


def _clean_path(s):
    s = s.strip("`'\".,")
    return s[2:] if s.startswith("./") else s


def _full(v):
    parts = v.lstrip("vV").split(".")
    while len(parts) < 3:
        parts.append("0")
    return ".".join(parts[:3])


def version_condition(root, v):
    v = v if v.lower().startswith("v") else "v" + v
    cond = "tag:%s*" % v
    if root and project_version(root):
        cond += " or version:>=" + _full(v)
    return cond


def project_version(root):
    """The project's own version, from package.json, pyproject.toml, setup.cfg or VERSION."""
    try:
        with open(os.path.join(root, "package.json")) as f:
            v = json.load(f).get("version")
            if v:
                return str(v)
    except (OSError, ValueError, AttributeError):
        pass
    for name, rx in (("pyproject.toml", r'(?m)^version\s*=\s*["\']([^"\']+)'), ("setup.cfg", r"(?m)^version\s*=\s*(\S+)"),
                     ("VERSION", r"^\s*(\S+)")):
        try:
            with open(os.path.join(root, name)) as f:
                m = re.search(rx, f.read())
                if m:
                    return m.group(1)
        except OSError:
            pass
    return ""


def resolve_branch(root, name):
    """The existing branch a name refers to: exact, then */name, then containing it; else the name."""
    name = name.strip("`'\".,")
    if not root:
        return name
    out = paths.git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes") or ""
    branches = [b for b in out.splitlines() if b and not b.endswith("/HEAD")]
    local = [b for b in branches if "/" not in b or not b.split("/")[0] in ("origin", "upstream")]
    for pool in (local, branches):
        for b in pool:
            if b == name:
                return b
        for b in pool:
            if b.endswith("/" + name):
                return b
        hits = [b for b in pool if name.lower() in b.lower()]
        if len(hits) == 1:
            return hits[0]
    return name


def parse_date(p):
    low = p.lower()
    today = now().date()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if m:
        return m.group(0)
    if re.search(r"\b(?:tomorrow|mañana|manana)\b", low):
        return (today + datetime.timedelta(days=1)).isoformat()
    if re.search(r"\b(?:today|end of (?:the )?day|hoy)\b", low):
        return today.isoformat()
    if re.search(r"\b(?:end of (?:the |this )?week|fin de semana|this week|esta semana)\b", low):
        return (today + datetime.timedelta(days=6 - today.weekday())).isoformat()
    if re.search(r"\b(?:end of (?:the |this )?month|fin de mes|this month|este mes)\b", low):
        nxt = (today.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        return (nxt - datetime.timedelta(days=1)).isoformat()
    if re.search(r"\bnext week\b|\bla semana que viene\b|\bla próxima semana\b", low):
        return (today + datetime.timedelta(days=13 - today.weekday())).isoformat()
    for name, wd in WEEKDAYS.items():
        if re.search(r"\b" + name + r"\b", low):
            delta = (wd - today.weekday()) % 7
            if re.search(r"\bnext\s+" + name, low):
                delta = delta or 7
            return (today + datetime.timedelta(days=delta)).isoformat()
    m = re.search(r"\b(\d{1,2})\s+(?:de\s+)?([a-z]{3,})\b|\b([a-z]{3,})\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b", low)
    if m:
        day_s, mon_s = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        mon = MONTHS.get(mon_s[:4]) or MONTHS.get(mon_s[:3])
        if mon:
            day = int(day_s)
            try:
                d = datetime.date(today.year, mon, day)
                if d < today - datetime.timedelta(days=30):
                    d = datetime.date(today.year + 1, mon, day)
                return d.isoformat()
            except ValueError:
                return ""
    return ""


# ---------- evaluation ----------

PREFIXES = ("merged:", "tag:", "newtag:", "date:", "commit:", "exists:", "gone:", "contains:", "version:")


def normalize_cli(root, value):
    """`nst keep --until` accepts a condition ("merged:x") or plain words ("the redesign is merged")."""
    v = (value or "").strip()
    if not v:
        return ""
    if all(part.strip().startswith(PREFIXES) for part in v.split(" or ")):
        return v
    v = re.sub(r"^(?:until|till|hasta que|hasta)\s+", "", v, flags=re.I)
    return parse_phrase(root, v) or ""


def anchor(root):
    """What the repo looks like when a rule is kept, so later checks count only what happens after."""
    head = paths.git(root, "rev-parse", "HEAD") or ""
    tags = (paths.git(root, "tag", "--list") or "").splitlines()
    return {"head": head, "tags": [t for t in tags if t]}


def _tags_after(root, m):
    tags = [t for t in (paths.git(root, "tag", "--list") or "").splitlines() if t]
    anc = m.get("anchor") or {}
    if "tags" in anc:
        before = set(anc["tags"])
        return [t for t in tags if t not in before]
    # no anchor: fall back to tag dates
    since = parse_iso(m.get("at"))
    out = []
    listing = paths.git(root, "for-each-ref", "--format=%(refname:short) %(creatordate:unix)", "refs/tags") or ""
    for line in listing.splitlines():
        name, _, ts = line.rpartition(" ")
        try:
            if since and int(ts) > since.timestamp():
                out.append(name)
        except ValueError:
            pass
    return out


def _log_range(m):
    head = (m.get("anchor") or {}).get("head")
    if head:
        return [head + "..HEAD"]
    return ["--since=" + (m.get("at") or "1970-01-01"), "HEAD"]


def _vtuple(v):
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:3]) + (0,) * (3 - len(nums[:3]))


def evaluate_one(root, cond, m):
    """Return a reason string if the condition is met, else ''."""
    kind, _, arg = cond.strip().partition(":")
    kind = kind.lower()
    if kind == "date":
        if arg and now().date().isoformat() > arg.strip():
            return "the date %s has passed" % arg.strip()
        return ""
    if kind == "exists":
        return "%s exists now" % arg if arg and os.path.exists(os.path.join(root, arg)) else ""
    if kind == "gone":
        return "%s is gone" % arg if arg and not os.path.exists(os.path.join(root, arg)) else ""
    if kind == "contains":
        p, _, text = arg.partition("::")
        try:
            with open(os.path.join(root, p), errors="replace") as f:
                return "%s contains %s" % (p, text) if text and text in f.read() else ""
        except OSError:
            return ""
    if kind == "version":
        want = arg.lstrip(">= ")
        have = project_version(root)
        if have and _vtuple(have) >= _vtuple(want):
            return "the project version is %s (>= %s)" % (have, want)
        return ""
    if kind == "tag":
        for t in _tags_after(root, m):
            if fnmatch.fnmatch(t, arg) or fnmatch.fnmatch(t, "v" + arg.lstrip("v")):
                return "tag %s was created" % t
        return ""
    if kind == "newtag":
        new = _tags_after(root, m)
        return "a new tag %s was created" % new[0] if new else ""
    if kind == "commit":
        log = paths.git(root, "log", "--format=%s%n%b", *_log_range(m)) or ""
        try:
            rx = re.compile(arg, re.I)
        except re.error:
            rx = re.compile(re.escape(arg), re.I)
        for line in log.splitlines():
            if rx.search(line):
                return "a commit says: %s" % line.strip()[:80]
        return ""
    if kind == "merged":
        return _merged(root, arg.strip(), m)
    return ""


def _merged(root, branch, m):
    if not branch:
        return ""
    tip = paths.git(root, "rev-parse", "--verify", "--quiet", branch + "^{commit}")
    if tip:
        if paths.git(root, "merge-base", "--is-ancestor", tip, "HEAD") is None:
            return ""
        base = (m.get("anchor") or {}).get("head")
        if base and paths.git(root, "merge-base", "--is-ancestor", tip, base) is not None:
            return ""  # already merged (or not moved) when the rule was kept: an older merge
        if not base:
            since = parse_iso(m.get("at"))
            ct = paths.git(root, "log", "-1", "--format=%ct", tip)
            if since and ct and int(ct) < since.timestamp():
                return ""
        if tip == paths.git(root, "rev-parse", "HEAD") and paths.git(root, "rev-parse", "--abbrev-ref", "HEAD") == branch:
            return ""  # we are on the branch itself
        return "%s was merged" % branch
    # branch deleted after merging: look for its merge commit after the rule
    log = paths.git(root, "log", "--merges", "--format=%s", *_log_range(m)) or ""
    short = branch.split("/", 1)[-1] if branch.startswith(("origin/", "upstream/")) else branch
    for line in log.splitlines():
        if re.search(r"(?:^|[\s'\"/:])" + re.escape(short) + r"(?:$|[\s'\"])", line):
            return "%s was merged" % branch
    return ""


def evaluate(root, m):
    """The reason the memory's end condition is met, or ''."""
    for cond in (m.get("until") or "").split(" or "):
        if cond.strip():
            r = evaluate_one(root, cond, m)
            if r:
                return r
    return ""
