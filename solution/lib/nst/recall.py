"""Recall: bring back the right rule at the moment it matters, and nowhere else.

- Global rules at session start, ranked by violations then use, within a character budget.
- Scoped rules once per session: when a file in their scope is read or edited, when their command
  runs, or when the prompt is about them (keywords, paths, or BM25 over text + reason with >= 2 shared terms).
- A shown-ledger per session (reset on startup / clear / compact) keeps each rule to one showing.
"""
import fnmatch
import math
import re

from . import paths, store
from .util import STOP, now_iso, stem

GLOBAL_BUDGET = 1400
MAX_PER_TRIGGER = 4


def _rank_key(m):
    return (
        -int(m.get("violations") or 0),
        0 if m.get("mode") == "block" else 1,
        -int(m.get("hits") or 0),
        1 if m.get("auto") else 0,
        m.get("at") or "",
    )


def global_rules(data, budget=GLOBAL_BUDGET):
    """Return (shown, left_out) for the session-start block."""
    rules = sorted((m for m in data["memories"] if m.get("status") == "active" and store.is_global(m)), key=_rank_key)
    shown, used = [], 0
    for m in rules:
        n = len(store.line(m)) + 1
        if used + n > budget and shown:
            break
        shown.append(m)
        used += n
    return shown, rules[len(shown):]


def top_lessons(data, n=5, budget=600):
    les = sorted((m for m in data["memories"] if m.get("status") == "active" and m.get("kind") == "lesson"),
                 key=lambda m: (-int(m.get("violations") or 0), -int(m.get("hits") or 0), m.get("at") or ""), reverse=False)
    out, used = [], 0
    for m in les[:n]:
        k = len(store.line(m)) + 1
        if used + k > budget and out:
            break
        out.append(m)
        used += k
    return out


# ---------- matching ----------


def path_matches(rel, pattern):
    if not rel or not pattern:
        return False
    if fnmatch.fnmatch(rel, pattern):
        return True
    if pattern.endswith("/**"):
        base = pattern[:-3]
        return rel == base or rel.startswith(base + "/")
    return rel == pattern or rel.startswith(pattern.rstrip("/") + "/")


def _scoped(data):
    return [m for m in data["memories"] if m.get("status") == "active" and not store.is_global(m)]


def for_path(data, rel):
    out = []
    for m in _scoped(data):
        pats = (m.get("scope") or {}).get("paths", [])
        if any(path_matches(rel, p) for p in pats):
            out.append(m)
    return out


def for_command(data, command):
    out = []
    for m in _scoped(data):
        for rx in (m.get("scope") or {}).get("commands", []):
            try:
                if re.search(rx, command or ""):
                    out.append(m)
                    break
            except re.error:
                continue
    return out


def _terms(text):
    return [stem(t) for t in re.findall(r"[a-z0-9áéíóúñ]+", (text or "").lower()) if t not in STOP and len(t) > 1]


def bm25(docs, query, k1=1.2, b=0.75):
    """docs: {id: [terms]}; query: [terms]. Returns {id: (score, shared_terms)}."""
    n = len(docs) or 1
    avg = sum(len(t) for t in docs.values()) / float(n) or 1.0
    df = {}
    for terms in docs.values():
        for t in set(terms):
            df[t] = df.get(t, 0) + 1
    q = set(query)
    out = {}
    for did, terms in docs.items():
        tf = {}
        for t in terms:
            tf[t] = tf.get(t, 0) + 1
        shared = q & set(tf)
        if not shared:
            continue
        score = 0.0
        for t in shared:
            idf = math.log((n - df[t] + 0.5) / (df[t] + 0.5) + 1.0)
            f = tf[t]
            score += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(terms) / avg))
        out[did] = (score, shared)
    return out


PATHY = re.compile(r"(?:\./)?[\w\-.]+(?:/[\w\-.]+)+|[\w\-]+\.[A-Za-z0-9]{1,6}\b")


def for_prompt(data, prompt, root=None):
    """Rules the prompt is about. Returns [(memory, trigger)]."""
    live = [m for m in data["memories"] if m.get("status") == "active"]
    if not live or not prompt:
        return []
    q_terms = _terms(prompt)
    q_set = set(q_terms)
    hits = {}
    # paths named in the prompt, and folder names of scoped rules
    named = [p[2:] if p.startswith("./") else p for p in PATHY.findall(prompt)]
    if root:
        named = [paths.rel(root, p) or p for p in named]
    for m in live:
        sc = m.get("scope") or {}
        for pat in sc.get("paths", []):
            if any(path_matches(n, pat) for n in named):
                hits[m["id"]] = "prompt-path"
            else:
                base = pat[:-3] if pat.endswith("/**") else pat
                last = base.rstrip("/").rsplit("/", 1)[-1]
                if "*" not in last and len(last) > 3 and stem(last.lower()) in q_set and m["id"] not in hits:
                    hits[m["id"]] = "prompt-folder"
        kws = [stem(k.lower()) for k in sc.get("keywords", [])]
        if kws and any(k in q_set for k in kws) and m["id"] not in hits:
            hits[m["id"]] = "prompt-keyword"
    # BM25 over text + reason, at least two shared terms
    docs = {m["id"]: _terms((m.get("text") or "") + " " + (m.get("why") or "")) for m in live}
    scores = bm25(docs, q_terms)
    ranked = sorted(((s, sh, mid) for mid, (s, sh) in scores.items() if len(sh) >= 2), reverse=True)
    if ranked:
        top = ranked[0][0]
        for s, _sh, mid in ranked[:MAX_PER_TRIGGER]:
            if s >= 0.6 * top and s >= 1.0 and mid not in hits:
                hits[mid] = "prompt-bm25"
    by_id = {m["id"]: m for m in live}
    return [(by_id[i], t) for i, t in hits.items()]


NEVER_FIRED_SESSIONS = 10


def tick_quiet(data):
    """One more session started: count it for every scoped rule (reset to 0 whenever the rule fires)."""
    for m in data["memories"]:
        if m.get("status") == "active" and not store.is_global(m) and not m.get("dismissed"):
            m["quiet_sessions"] = int(m.get("quiet_sessions") or 0) + 1


def never_fired(data):
    return [m for m in data["memories"] if m.get("status") == "active" and not store.is_global(m)
            and not m.get("dismissed") and int(m.get("quiet_sessions") or 0) >= NEVER_FIRED_SESSIONS]


# ---------- the ledger ----------


def reset_ledger(st, shown_ids):
    st["shown"] = list(shown_ids)


def take_unshown(st, mems):
    shown = set(st.setdefault("shown", []))
    out = [m for m in mems if m["id"] not in shown]
    out = sorted(out, key=_rank_key)[:MAX_PER_TRIGGER]
    st["shown"].extend(m["id"] for m in out)
    return out


def count_hits(data, ids):
    for m in data["memories"]:
        if m["id"] in ids:
            m["hits"] = int(m.get("hits") or 0) + 1
            m["last_hit"] = now_iso()
            m["quiet_sessions"] = 0
