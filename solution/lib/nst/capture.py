"""Capture: find decisions in what the user types and turn each into a memory, in code.

For each sentence it decides: a rule to keep, a one-off or question (only suggest `nst keep`),
or nothing (plain requests). For a rule it extracts:
  text   the rule, without filler ("From now on", "We decided that", "Maria from finance said")
  why    "because/since/porque ...", a trailing ", it breaks ..." clause, or the next short sentence
  by     "Maria (finance)" when someone else decided it; relayed_by = git user.name
  scope  paths that EXIST after in/under/for, or protected paths ("don't touch X"); never a path named as the tool
  until  end condition (see until.py)
  enforce  forbidden commands, paths and written code
"""
import fnmatch
import json
import os
import re
import shutil

from . import until as until_mod
from .util import STOP, tokens

# ---------- detection ----------

LEAD_FILLERS = [
    r"(?:ok(?:ay)?|so|also|and|btw|fyi|note|nota|importante?|important|ah|oh|hey|one more thing|otra cosa)\b[,:!]?\s*",
    r"(?:please|por favor)\b[,:]?\s*",
    r"(?:from now on|going forward|moving forward|from here on(?: out)?|henceforth|in the future|for the future|"
    r"a partir de ahora|de ahora en adelante|desde ahora|en adelante)\b[,:]?\s*",
    r"(?:remember|keep in mind|don't forget|do not forget|never forget|recuerda|recuerden|recordad|no olvides|ten en cuenta)\b(?:\s+that|\s+que)?[,:]?\s*",
    r"(?:the rule is|our rule is|the convention is|our convention is|policy is|policy|rule|la regla es|regla)\b(?:\s+that|\s+que)?[,:]?\s*",
    r"(?:we|the team|our team|everyone|we've|we have|we all|nosotros|el equipo|hemos|we just)?\s*(?:have\s+|has\s+|'ve\s+)?"
    r"(?:decided|agreed|settled on|decidimos|acordamos|decidido|acordado|quedamos en)\b(?:\s+that|\s+que|\s+on)?[,:]?\s*",
]
LEAD_RX = [re.compile(r"^\s*" + f, re.I) for f in LEAD_FILLERS]

PERSISTENT = re.compile(
    r"\b(?:from now on|going forward|moving forward|from here on|henceforth|in the future|a partir de ahora|"
    r"de ahora en adelante|desde ahora|en adelante|decided|agreed|decidimos|acordamos|hemos decidido|"
    r"remember|keep in mind|don't forget|do not forget|recuerda|recuerden|no olvides|ten en cuenta|"
    r"the rule is|our convention|la regla es)\b",
    re.I,
)
NEVER_ALWAYS = re.compile(r"\b(?:never|always|nunca|siempre|don't ever|do not ever|must not|must never|jamás|jamas)\b", re.I)
PROTECT = re.compile(
    r"\b(?:don't|do not|never|no|nunca|please don't|stop)\s+(?:ever\s+)?(?:touch|edit|modify|change|rename|delete|refactor|"
    r"toques|modifiques|edites|cambies|borres|toquen|modifiquen)\b|\bleave\s+\S+(?:\s+\S+)?\s+alone\b|\bhands off\b",
    re.I,
)
INSTEAD = re.compile(
    r"^(?:always\s+|siempre\s+)?(?:use|prefer|usa|usar|utiliza|utilizar|usen|go with|switch to|run|corre|ejecuta)\b.*?"
    r"\b(?:instead of|rather than|over|en vez de|en lugar de|y no|not)\b",
    re.I,
)
STOP_USING = re.compile(r"^(?:stop using|no more|deja de usar|dejen de usar)\b", re.I)
QUESTION_START = re.compile(
    r"^(?:should|shall|can|could|would|do|does|did|is|are|was|were|what|why|how|which|who|when|where|"
    r"debemos|deberíamos|deberiamos|podemos|puedo|qué|que|por qué|cómo|como|cuál|cual)\b",
    re.I,
)
ONE_OFF = re.compile(
    r"\b(?:for now|this time|just this once|this once|for today|right now|for this (?:task|pr|session|one|commit|change|branch)|"
    r"temporarily|for the moment|just for this|por ahora|esta vez|solo esta vez|sólo esta vez|por hoy|de momento|por el momento|"
    r"temporalmente)\b",
    re.I,
)
ONE_OFF_LEAD = re.compile(
    r"^(?:ok(?:ay)?,?\s+|and\s+|also\s+)?(?:for now|this time|just this once|for today|for the moment|temporarily|"
    r"por ahora|esta vez|solo esta vez|sólo esta vez|por hoy|de momento|por el momento|temporalmente)\b[,:]?\s+\w",
    re.I,
)
NOT_A_RULE = re.compile(
    r"\b(?:never mind|nevermind|i (?:always|never|usually|often|sometimes)|i'(?:ve|ll|m)\b.*\b(?:always|never)|"
    r"as always|like always|almost always|not always|nunca mais|da igual|como siempre|"
    r"(?:it|this|that) (?:always|never) (?:works|worked|happens|fails))\b",
    re.I,
)
REQUEST_START = re.compile(
    r"^(?:make sure (?:it|this|that|the)|ensure (?:it|this|that|the)|please|can you|could you|would you|fix|add|create|make|implement|write|update|change|refactor|run|show|"
    r"explain|tell|check|look|find|help|let's|lets|now|then|next|ok|okay|thanks|thank you|great|cool|"
    r"acknowledge|reply|answer|respond|confirm|say|summari[sz]e|list|just|also|"
    r"arregla|añade|crea|haz|implementa|escribe|actualiza|cambia|muestra|explica|revisa|busca|ayuda|gracias)\b",
    re.I,
)

NAME = r"(?P<name>[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)?)"
TEAM = (r"(?:\s+del\s+equipo\s+de\s+(?P<team3>[\wáéíóúñ\-]+)|\s+(?:from|of|in|on|at|de|del)\s+(?:the\s+|la\s+|el\s+)?(?P<team>[A-Za-záéíóúñ][\w\-]*(?:\s+[\w\-]+)?)"
        r"(?:\s+team|\s+equipo)?|\s*\((?P<team2>[^)]{1,30})\))?")
VERB = (r"\s+(?:has\s+|had\s+|have\s+|just\s+)?(?:decided|agreed|said|says|wants|asked|asks|insisted|insists|confirmed|"
        r"told us|ruled|requires|decidió|decidio|dijo|pidió|pidio|quiere|acordó|acordo|insiste|confirmó)"
        r"(?:\s+(?:that|que|us to))?[,:]?\s+")
WHO = re.compile(r"^" + NAME + TEAM + VERB)
NOT_NAMES = {"we", "the", "our", "team", "everyone", "i", "you", "they", "it", "he", "she", "nosotros", "this", "that",
             "someone", "somebody", "management", "nobody", "ellos", "ellas", "alguien", "he", "she", "legal"}
TEAM_WHO = re.compile(r"^(?:the\s+|el\s+equipo\s+de\s+)?(?P<team>[\w\-]+)\s+(?:team\s+)?(?:has\s+)?(?:decided|agreed|decidió|acordó)(?:\s+that|\s+que)?[,:]?\s+", re.I)

REASON_SPLIT = re.compile(
    r"\s*[,;]?\s*\b(?:because|cause|'cause|as otherwise|since(?=\s+(?:it|the|we|they|our|this|that|there|those|these|a|an|you)\b)|"
    r"so that|porque|ya que|dado que|puesto que|pues)\b\s*",
    re.I,
)
REASON_TRAIL = re.compile(
    r"\s*(?:,|—|–| - )\s*(?=(?:it|that|this|which|otherwise|else|or else|they|esto|eso|si no|sino|de lo contrario)\s+"
    r"(?:\w+\s+)?(?:breaks?|broke|causes?|caused|fails?|failed|crash(?:es)?|crashed|corrupts?|leaks?|costs?|is|was|will|would|"
    r"makes?|brings?|ruins?|kills?|slows?|took|takes|blocks?|loses?|rompe|causa|falla|pierde|bloquea|rompió|borró|"
    r"[a-z]+ed|[a-z]{3,}s))",
    re.I,
)
THE_REASON = re.compile(r"\b(?:the reason is|reason:|la razón es|el motivo es)\s*(?:that\s+|que\s+)?(?P<r>.+)$", re.I)

SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z¿¡\"'`(])|\n+")

KNOWN_CLI = {
    "npm", "npx", "yarn", "pnpm", "bun", "pip", "pip3", "pipenv", "poetry", "uv", "conda", "python", "python3", "node",
    "deno", "docker", "docker-compose", "podman", "kubectl", "helm", "terraform", "make", "cargo", "go", "gradle",
    "mvn", "bundle", "rake", "rails", "composer", "php", "brew", "apt", "apt-get", "curl", "wget", "git", "jest",
    "vitest", "mocha", "pytest", "tox", "eslint", "prettier", "black", "ruff", "flake8", "mypy", "tsc", "webpack",
    "vite", "rm", "sudo", "ssh", "scp", "rsync", "psql", "mysql", "redis-cli", "heroku", "vercel", "netlify", "aws",
    "gcloud", "az", "flyctl", "sh", "bash", "zsh",
}
CALLY = {"print", "console.log", "console.debug", "console.error", "console.warn", "eval", "exec", "alert", "debugger",
         "var", "setTimeout", "pdb.set_trace", "breakpoint", "fmt.Println", "System.out.println", "dd", "dump",
         "var_dump", "puts", "pp", "any", "fetch", "XMLHttpRequest", "require"}


def sentences(text):
    text = (text or "").strip()
    parts = [p.strip() for p in SENT_SPLIT.split(text) if p and p.strip()]
    return parts


LEAD_LABEL = re.compile(r"^\s*([^:—–]{1,45})\s*(?::|—|–| - )\s+(?=\S)")
LABEL_VERBS = re.compile(r"\b(?:decided|agreed|use|never|always|don't|do not|must|should|run|touch|keep|nunca|siempre|usa)\b", re.I)


def strip_lead(s):
    """Strip filler at the start; return (stripped, by) where by may be a person/team found."""
    by = ""
    m = LEAD_LABEL.match(s)
    if m and len(m.group(1).split()) <= 6 and not LABEL_VERBS.search(m.group(1)) and "/" not in m.group(1) \
            and "`" not in m.group(1):
        s = s[m.end():]  # "Quick note, no code changes: ..." / "Heads up — ..." / "FYI: ..."
    changed = True
    while changed:
        changed = False
        for rx in LEAD_RX:
            m = rx.match(s)
            if m and m.end() > 0:
                s = s[m.end():]
                changed = True
        m = WHO.match(s)
        if m and m.group("name").split()[0].lower() not in NOT_NAMES:
            team = (m.group("team3") or m.group("team") or m.group("team2") or "").strip()
            by = m.group("name") + (" (%s)" % team if team else "")
            s = s[m.end():]
            changed = True
        m = TEAM_WHO.match(s)
        if m and m.group("team").lower() not in NOT_NAMES and m.group("team").lower() not in ("we", "i"):
            by = by or ("%s team" % m.group("team"))
            s = s[m.end():]
            changed = True
    return s.strip(), by


def classify(sentence):
    """'rule' | 'oneoff' | 'question' | None."""
    s = sentence.strip()
    if not s:
        return None
    body, _by = strip_lead(s)
    if NOT_A_RULE.search(s):
        if not (PERSISTENT.search(s) or PROTECT.search(s)):
            return None
    trig = bool(
        PERSISTENT.search(s)
        or NEVER_ALWAYS.search(body)
        or PROTECT.search(s)
        or INSTEAD.search(body)
        or STOP_USING.search(body)
        or _by
    )
    if not trig and until_mod.parse_phrase(None, until_mod.find_clause(body)[1] or "") and not s.rstrip().endswith("?") \
            and not QUESTION_START.match(s):
        return "rule"  # "Freeze the API until 2.4 is released": a rule that ends by itself
    if not trig:
        # "For now, skip X" / "Esta vez, usa Y": a temporary instruction, so only suggest keeping it
        if ONE_OFF_LEAD.match(s) and not until_mod.find_clause(s)[0]:
            return "oneoff"
        return None
    aux_q = re.match(r"^(?:should|shall|must|do|can|could|would)\s+(?:we|i|you)\b|^(?:debemos|deberíamos|deberiamos|podemos)\b", s, re.I)
    if s.rstrip().endswith("?") or s.lstrip().startswith("¿") or (aux_q and not PERSISTENT.search(s)):
        q = s.lstrip("¿ ")
        if re.match(r"^(?:should|shall|must|do|can|could|would)\s+(?:we|i|you)\b|^(?:debemos|deberíamos|deberiamos|podemos|hay que)\b", q, re.I):
            return "question"
        return None
    if ONE_OFF.search(s) and not until_mod.find_clause(s)[0] and not PERSISTENT.search(s):
        return "oneoff"
    if _by or PERSISTENT.search(s) or PROTECT.search(s) or INSTEAD.search(body) or STOP_USING.search(body):
        return "rule"
    if re.match(r"^(?:make sure|be sure|ensure|asegúrate de|asegurate de)\s+(?:to\s+|you\s+|that you\s+|we\s+)?(?:always|never|siempre|nunca)\b", body, re.I):
        return "rule"
    # never/always: imperative, not narrative
    if re.match(r"^(?:you|we|i)\s+(?:always|never)\s+(?:forget|break|miss|do this|mess)", body, re.I):
        return None
    if re.match(r"^(?:never|always|nunca|siempre|don't ever|do not ever|jamás|jamas)\b", body, re.I):
        return "rule"
    if re.search(r"\b(?:we|you|claude|everyone|code|tests?|they|all\s+\w+)\s+(?:should|must|shall|has to|have to|need to|needs to|will|debe|deben|tiene que|tienen que)?\s*(?:always|never|nunca|siempre|not ever)\b", body, re.I):
        return "rule"
    if re.search(r"\b(?:must|should|shall|debe|deben)\s+(?:always|never|siempre|nunca)\b", body, re.I):
        return "rule"
    if re.search(r"^\S+(?:\s+\S+){0,4},\s*(?:never|nunca|not)\b", body, re.I):
        return "rule"  # "Use pnpm, never npm"
    if re.search(r"^[A-Z]?\w+(?:\s+\S+){0,8}\s+(?:always|never|siempre|nunca)\b", body) and not REQUEST_START.match(body):
        return "rule"  # "Invoices must always round ..." / "Migrations always need ..."
    return None


# ---------- extraction ----------


def clean_rule(body):
    s = body.strip()
    s = re.sub(r"^(?:make sure|be sure|ensure|asegúrate de|asegurate de)\s+(?:to\s+|you\s+|that you\s+|we\s+)?(?=always|never|siempre|nunca)", "", s, flags=re.I)
    s = re.sub(r"^to\s+", "", s, flags=re.I)  # "remember to run X" -> "run X"
    s = re.sub(r"^(?:that|que)\s+", "", s, flags=re.I)
    s = re.sub(r"^(?:we|you|everyone|claude)\s+(?:should|must|shall|will|need to|have to|are going to|'ll|are to)\s+", "", s, flags=re.I)
    s = re.sub(r"^(?:we|you)\s+(?:must|should|shall|will)?\s*(never|always|don't|do not)\b", r"\1", s, flags=re.I)
    s = re.sub(r"^(?:must|should|shall)\s+(never|always|not)\b", r"\1", s, flags=re.I)
    s = re.sub(r"^we\s+(use|run|deploy|keep|write|put|prefer|ship|test|call|name|store)\b", r"\1", s, flags=re.I)
    s = re.sub(r"^(?:should we|can we|do we|shall we|debemos|deberíamos|deberiamos|podemos)\s+", "", s, flags=re.I)
    s = s.strip().strip("¿?¡!").strip()
    s = re.sub(r"[\s.,;:!]+$", "", s)
    if s:
        s = s[0].upper() + s[1:]
    return s


def split_reason(s):
    """Return (rule_part, why) from one sentence."""
    m = THE_REASON.search(s)
    if m:
        return s[: m.start()].strip(" ,;:-—"), _clean_why(m.group("r"))
    m = REASON_SPLIT.search(s)
    if m and m.start() > 0:
        return s[: m.start()], _clean_why(s[m.end():])
    m = REASON_TRAIL.search(s)
    if m and m.start() > 0:
        return s[: m.start()], _clean_why(s[m.end():])
    return s, ""


def _clean_why(w):
    w = (w or "").strip().strip("\"'`")
    w = re.sub(r"^(?:because|porque|since|as)\s+", "", w, flags=re.I)
    w = re.sub(r"[\s.,;:!]+$", "", w)
    return w


def next_sentence_reason(nxt):
    if not nxt or len(nxt) > 200:
        return ""
    if classify(nxt) or nxt.rstrip().endswith("?"):
        return ""
    if REQUEST_START.match(nxt) and not re.match(r"^(?:because|porque)\b", nxt, re.I):
        return ""
    return _clean_why(nxt)


# ---------- paths ----------

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "vendor", "target", ".claude"}
PATH_TOKEN = re.compile(r"(?<![\w@:/.])(?:\.{1,2}/)?[\w\-*][\w\-.*]*(?:/[\w\-.*]+)*/?(?![\w])")
SCOPE_WORDS = r"(?:in|under|inside|within|for|across|throughout|en|dentro de|bajo|para)"
TOOL_WORDS = r"(?:with|run|running|use|using|via|call|calling|execute|invoke|through|usa|usando|con|ejecuta|corre|mediante)"
PROTECT_WORDS = (r"(?:touch|edit|modify|change|rename|delete|refactor|toques|modifiques|edites|cambies|borres|"
                 r"toquen|modifiquen|leave|alone)")


def file_index(root, limit=8000):
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
        rel = os.path.relpath(d, root)
        for name in dirs + files:
            out.append(name if rel == "." else os.path.join(rel, name).replace(os.sep, "/"))
            if len(out) >= limit:
                return out
    return out


def resolve_path(root, tok, index=None):
    """An existing project-relative path (or glob with matches) for a token, else None."""
    t = tok.strip("`'\"()[]{}<>,;:").rstrip(".")
    if not t or "://" in t or len(t) < 2:
        return None
    if t.startswith("./"):
        t = t[2:]
    t = t.rstrip("/")
    if not t or t in (".", ".."):
        return None
    if "*" in t:
        idx = index if index is not None else file_index(root)
        return t if any(fnmatch.fnmatch(p, t) for p in idx) else None
    full = os.path.join(root, t)
    if os.path.exists(full):
        return t
    if "/" not in t and ("." in t[1:] or len(t) >= 4):
        idx = index if index is not None else file_index(root)
        hits = [p for p in idx if p.rsplit("/", 1)[-1] == t]
        if len(hits) == 1:
            return hits[0]
    return None


def as_scope(root, rel):
    if "*" in rel:
        return rel
    return rel + "/**" if os.path.isdir(os.path.join(root, rel)) else rel


def find_paths(root, s):
    """Return (scope_paths, protected_paths, ref_files) for existing paths named in a sentence."""
    scope, protected, refs = [], [], []
    index = None
    seen = set()
    for m in PATH_TOKEN.finditer(s):
        tok = m.group(0)
        bare = "/" not in tok and "." not in tok.strip(".") and "*" not in tok
        before = s[max(0, m.start() - 40): m.start()].lower()
        after = s[m.end(): m.end() + 12].lower()
        protect = re.search(PROTECT_WORDS + r"\s+(?:the\s+|any\s+|anything in\s+|files? in\s+|el\s+|la\s+|los\s+|las\s+)?[`'\"]?$", before) \
            or re.match(r"\s*(?:alone|untouched|as is|tal cual)", after)
        scoped = re.search(r"\b" + SCOPE_WORDS + r"\s+(?:the\s+|el\s+|la\s+|los\s+|las\s+)?[`'\"]?$", before)
        tool = re.search(r"\b" + TOOL_WORDS + r"\s+(?:the\s+)?[`'\"]?$", before)
        if bare and not (protect or scoped):
            continue  # a bare word only counts as a path where a path is expected
        if bare and len(tok) < 3:
            continue
        if index is None:
            index = file_index(root)
        rel = resolve_path(root, tok, index)
        if not rel or rel in seen:
            continue
        seen.add(rel)
        refs.append(rel)
        if tool and not protect:
            continue
        if protect:
            protected.append(as_scope(root, rel))
            scope.append(as_scope(root, rel))
        elif scoped:
            scope.append(as_scope(root, rel))
    return scope, protected, refs


# ---------- forbidden actions ----------


def dependencies(root):
    deps = set()
    try:
        with open(os.path.join(root, "package.json")) as f:
            pj = json.load(f)
        for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            deps.update((pj.get(k) or {}).keys())
    except (OSError, ValueError, AttributeError):
        pass
    for name in os.listdir(root) if os.path.isdir(root) else []:
        if re.match(r"requirements.*\.txt$", name):
            try:
                with open(os.path.join(root, name)) as f:
                    for line in f:
                        m = re.match(r"\s*([A-Za-z0-9_.\-]+)", line)
                        if m and not line.strip().startswith(("#", "-")):
                            deps.add(m.group(1).lower())
            except OSError:
                pass
    for name, rx in (("pyproject.toml", r"(?m)^\s*[\"']?([A-Za-z0-9_.\-]+)\s*(?:[<>=~!\[;\"']|$)"),
                     ("go.mod", r"(?m)^\s*(?:require\s+)?([\w.\-]+/[\w.\-/]+)\s+v")):
        try:
            with open(os.path.join(root, name)) as f:
                txt = f.read()
            if name == "pyproject.toml":
                m = re.search(r"(?s)dependencies\s*=\s*\[(.*?)\]", txt)
                if m:
                    for d in re.findall(r"[\"']([A-Za-z0-9_.\-]+)", m.group(1)):
                        deps.add(d.lower())
                for sect in re.findall(r"(?ms)^\[tool\.poetry\.(?:dev-)?dependencies\]\s*(.*?)(?=^\[|\Z)", txt):
                    for d in re.findall(r"(?m)^([A-Za-z0-9_.\-]+)\s*=", sect):
                        if d.lower() != "python":
                            deps.add(d.lower())
            else:
                for d in re.findall(rx, txt):
                    deps.add(d)
                    deps.add(d.rsplit("/", 1)[-1])
        except OSError:
            pass
    return deps


def import_regex(dep):
    e = re.escape(dep)
    return (r"(?:\bimport\s+(?:[\w*{}\s,]+\s+from\s+)?['\"]" + e + r"(?:/[^'\"]*)?['\"]|\brequire\(\s*['\"]" + e +
            r"(?:/[^'\"]*)?['\"]\s*\)|^\s*(?:from|import)\s+" + e + r"\b|\bimport\s*\(\s*['\"]" + e + r"['\"])")


def command_regex(cmd):
    words = cmd.split()
    body = r"\s+".join(re.escape(w) for w in words)
    return r"(?:^|[;&|(]\s*|\b(?:sudo|npx|exec|env|time)\s+)" + body + r"(?=\s|$|;|&|\|)"


def code_regex(y):
    y = y.rstrip("(").strip()
    if y in ("debugger", "var", "any"):
        return r"\b" + re.escape(y) + r"\b"
    return r"\b" + re.escape(y) + r"\s*\("


FORBID_PATTERNS = [
    # use X instead of Y / prefer X over Y / usa X en vez de Y
    re.compile(r"\b(?:use|prefer|usa|usar|utiliza|utilizar|usen|go with|switch to|run|corre|ejecuta)\s+[`'\"]?(?P<x>[\w@./\-]+(?:\s+[\w\-]+)?)[`'\"]?\s+"
               r"(?:instead of|rather than|over|en vez de|en lugar de|y no|not)\s+[`'\"]?(?P<y>[\w@./\-]+(?:\s+(?!for\b|para\b|in\b|en\b|when\b)[\w\-]+)?)[`'\"]?", re.I),
    # use X, never Y
    re.compile(r"\b(?:use|usa|run|corre)\s+[`'\"]?(?P<x>[\w@./\-]+)[`'\"]?\s*,\s*(?:never|not|nunca|no)\s+[`'\"]?(?P<y>[\w@./\-]+)", re.I),
]
NEVER_VERB = re.compile(
    r"\b(?:never|don't ever|do not ever|don't|do not|must not|mustn't|stop|nunca|no|jamás|jamas|deja de|dejen de)\s+"
    r"(?:ever\s+)?(?P<verb>use|uses|using|run|runs|running|call|import|imports|install|add|ejecutes|ejecutar|corras|uses|usar|"
    r"importes|instales|añadas|llames|leave|commit|push|deploy)\s+(?:the\s+|a\s+|any\s+)?[`'\"]?(?P<y>[^\s`'\",;]+(?:\s+(?:install|add|run|i|ci|up|build|-\S+))?)",
    re.I,
)


def forbidden(root, s, protected_paths):
    """Return {"commands": [...], "paths": [...], "content": [...]} the sentence forbids."""
    en = {"commands": [], "paths": list(protected_paths), "content": []}
    deps = dependencies(root)
    deps_l = {d.lower() for d in deps}

    def add_thing(y, verb="", x=""):
        y = (y or "").strip("`'\".,;:()").strip()
        if not y or y.lower() in STOP:
            return
        first = y.split()[0]
        if re.search(r"(?:force[- ]push|push\s+(?:-f|--force))", s, re.I) and first.lower() in ("push", "force"):
            return
        low = first.lower()
        if low in deps_l or (verb.lower().startswith(("import", "importes")) and re.match(r"^[\w@./\-]+$", first)):
            en["content"].append(import_regex(first))
            return
        if first in CALLY or re.match(r"^[\w.]+\($", y) or (re.match(r"^[A-Za-z_]\w*\.[A-Za-z_]\w*$", first) and not resolve_path(root, first)):
            en["content"].append(code_regex(first))
            return
        if low in KNOWN_CLI or shutil.which(first):
            en["commands"].append(command_regex(y if verb.lower().startswith(("run", "ejecut", "corr")) else first))
            return
        if x and x.split()[0].lower() in deps_l:
            en["content"].append(import_regex(first))

    for rx in FORBID_PATTERNS:
        for m in rx.finditer(s):
            add_thing(m.group("y"), "", m.group("x"))
    for m in NEVER_VERB.finditer(s):
        verb = m.group("verb")
        if verb.lower() in ("commit", "push", "deploy", "leave"):
            continue
        add_thing(m.group("y"), verb)
    if re.search(r"\b(?:never|don't|do not|nunca|no)\s+(?:ever\s+)?(?:force[- ]push|push\s+(?:-f|--force)|hagas force push)", s, re.I):
        en["commands"].append(r"\bgit\s+push\b.*(?:--force\b|-f\b|--force-with-lease\b)")
    m = re.search(r"\b(?:never|don't|do not|nunca|no)\s+(?:ever\s+)?(?:push|commit)\s+(?:directly\s+)?(?:to|into|on|a|en)\s+[`'\"]?(?P<b>[\w./\-]+)", s, re.I)
    if m:
        en["commands"].append(r"\bgit\s+push\b[^;&|]*\b" + re.escape(m.group("b")) + r"\b")
    for k in en:
        en[k] = list(dict.fromkeys(en[k]))
    return en


# ---------- command and task scope ----------

CMD_SCOPE = re.compile(
    r"\b(?:when|whenever|every time|each time|before|after|cuando|antes de|después de|despues de|cada vez que)\s+"
    r"(?:you\s+|we\s+)?(?:run|running|use|using|call|calling|ejecutes|ejecutas|uses|corras|lances)\s+[`'\"]?(?P<c>[\w./\-]+(?:\s+[\w:\-]+)?)",
    re.I,
)
TASK_SCOPE = re.compile(
    r"\b(?:when|whenever|while|cuando)\s+(?:you(?:'re| are)?\s+|we(?:'re| are)?\s+)?"
    r"(?:work(?:ing)? on|touch(?:ing)?|chang(?:e|ing)|writ(?:e|ing)|add(?:ing)?|edit(?:ing)?|deal(?:ing)? with|creat(?:e|ing)|"
    r"trabajes en|toques|escribas|añadas|cambies)\s+(?:the\s+|a\s+|an\s+|new\s+|any\s+|el\s+|la\s+|los\s+|las\s+|un\s+|una\s+)?"
    r"(?P<k>[\w\- ]{3,40}?)(?=\s*(?:[,.;:]|$|\b(?:always|never|siempre|nunca|make sure|use|run)\b))",
    re.I,
)


def command_scope(s):
    out = []
    for m in CMD_SCOPE.finditer(s):
        c = m.group("c").strip()
        if c.split()[0].lower() in STOP:
            continue
        out.append(command_regex(c))
    return out


def task_scope(root, s):
    """'when writing migrations' -> keywords ['migrations'], plus the folder if one exists by that name."""
    kws, found = [], []
    for m in TASK_SCOPE.finditer(s):
        k = m.group("k").strip()
        kws.extend(t for t in tokens(k) if len(t) > 2)
        rel = resolve_path(root, k) if " " not in k else None
        if rel:
            found.append(as_scope(root, rel))
    return list(dict.fromkeys(kws))[:5], found


# ---------- the whole message ----------


def extract(root, prompt):
    """Return (rules, suggestions). Each rule is a dict ready for store.add; each suggestion has text/kind/why."""
    sents = sentences(prompt)
    rules, suggestions = [], []
    used = set()
    for i, s in enumerate(sents):
        if i in used:
            continue
        kind = classify(s)
        if not kind:
            continue
        body, by = strip_lead(s)
        rule_part, why = split_reason(body)
        if not why and i + 1 < len(sents):
            why = next_sentence_reason(sents[i + 1])
            if why:
                used.add(i + 1)
        text = clean_rule(rule_part)
        if len(text) < 4:
            continue
        if kind in ("oneoff", "question"):
            t = ONE_OFF.sub("", text).strip(" ,;:")
            t = clean_rule(t) if t else text
            suggestions.append({"kind": kind, "text": t, "why": why, "quote": s})
            continue
        scope_paths, protected, refs = find_paths(root, rule_part)
        kws, task_paths = task_scope(root, rule_part)
        for p in task_paths:
            if p not in scope_paths:
                scope_paths.append(p)
        rules.append({
            "text": text,
            "why": why,
            "by": by,
            "quote": s if len(s) <= 300 else s[:297] + "...",
            "scope": {"paths": scope_paths, "commands": command_scope(rule_part), "keywords": kws},
            "until": until_mod.parse(root, rule_part),
            "refs": {"files": refs},
            "enforce": forbidden(root, rule_part, protected),
        })
    return rules, suggestions


def norm(text):
    return " ".join(re.findall(r"[a-z0-9áéíóúñ]+", (text or "").lower()))
