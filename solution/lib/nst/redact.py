"""Redaction: every string passes through here before the plugin writes it anywhere.

Two layers:
  1. The exact values found in the project's .env files (any shape), so a secret that looks like an
     ordinary word is still caught. Only obviously harmless values (true/false, development, ...) and
     values shorter than 3 characters are skipped.
  2. Patterns: API keys and tokens with known prefixes, JWTs, private key blocks, passwords in URLs,
     Bearer tokens, KEY=value / key: value where the key names a secret, and long random blobs.
"""
import math
import os
import re

MASK = "[redacted]"

HARMLESS = {
    "true", "false", "yes", "no", "on", "off", "null", "none", "nil", "undefined",
    "development", "production", "staging", "test", "testing", "local", "dev", "prod",
    "debug", "info", "warn", "warning", "error", "localhost", "127.0.0.1", "0.0.0.0",
}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "vendor", "target"}
ENV_NAME = re.compile(r"^\.env(\..+)?$")
ENV_SAFE_SUFFIX = (".example", ".sample", ".template", ".dist")

SECRET_KEY = r"[A-Za-z0-9_.\-]*(?:SECRET|TOKEN|PASSWORD|PASSWD|PWD|API_?KEY|APIKEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIALS?|AUTHORIZATION|SESSION_?KEY|CLIENT_?SECRET|SIGNING_?KEY|DSN)[A-Za-z0-9_.\-]*"

PATTERNS = [
    # private key blocks, whole
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)", re.S), MASK),
    # known token shapes
    (re.compile(r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{16,}"), MASK),
    (re.compile(r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}"), MASK),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), MASK),
    (re.compile(r"\bnpm_[A-Za-z0-9]{20,}"), MASK),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MASK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), MASK),
    (re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}"), MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), MASK),
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}"), MASK),
    # JWT
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), MASK),
    # password inside a URL: keeps scheme, user and host, masks only the password
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^/\s:@]+:)[^/\s@]+(@)"), r"\1" + MASK + r"\2"),
    # Bearer / Basic tokens
    (re.compile(r"\b(Bearer|Basic|Token)\s+[A-Za-z0-9._~+/=\-]{12,}"), r"\1 " + MASK),
    # KEY=value where the key names a secret: any value
    (re.compile(r"\b(" + SECRET_KEY + r")(\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s,;'\"]+)", re.I), r"\1\2" + MASK),
    # key: value where the key names a secret: only values that don't read as prose (a digit or symbol, 6+ chars)
    (re.compile(r"\b(" + SECRET_KEY + r")(\s*:\s*)(\"[^\"]*\"|'[^']*'|(?=[^\s,;'\"]*[0-9!@#$%^&*+/=_\-])[^\s,;'\"]{6,})", re.I), r"\1\2" + MASK),
    # "the password is X" / "la contraseña es X": a secret said in plain words
    (re.compile(r"\b((?:password|passwd|passphrase|pwd|secret|token|api[ _-]?key|access key|private key|pin|"
                r"contraseña|clave|secreto)\s+(?:is|was|=|:|es|era|sería)\s+)[`'\"]?([^\s`'\",;]+)", re.I), r"\1" + MASK),
    # --password value / -p value style flags
    (re.compile(r"(--(?:password|passwd|token|secret|api-key|apikey)[= ])(\S+)", re.I), r"\1" + MASK),
]

BLOB = re.compile(r"[A-Za-z0-9+/_=\-]{24,}")
HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")

_env_cache = {}


def _entropy(s):
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum(c / n * math.log(c / n, 2) for c in counts.values())


def _looks_random(tok):
    if "/" in tok and re.search(r"/[a-z_]{3,}", tok):
        return False  # a path
    letters = sum(c.isalpha() for c in tok)
    digits = sum(c.isdigit() for c in tok)
    upper = sum(c.isupper() for c in tok)
    lower = sum(c.islower() for c in tok)
    if letters == 0 or digits < 3:
        return False
    if not (upper and lower) and (len(tok) < 32 or re.search(r"[a-z]{3,}[_\-][a-z]{3,}", tok)):
        return False  # short single-case, or snake/kebab words: an identifier, not a secret
    return _entropy(tok) >= 3.7


def _parse_env(path):
    vals = set()
    try:
        with open(path, errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                _key, _, v = line.partition("=")
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                    v = v[1:-1]
                elif " #" in v:
                    v = v.split(" #", 1)[0].strip()
                if len(v) < 3 or v.lower() in HARMLESS:
                    continue
                vals.add(v)
                # a quoted value may also appear in its quotes-stripped, space-split pieces
                for piece in re.split(r"\s+", v):
                    # only pieces that look like secrets, never a plain word ("password", "staging")
                    if len(piece) >= 6 and piece.lower() not in HARMLESS and re.search(r"[^A-Za-z]", piece):
                        vals.add(piece)
    except OSError:
        pass
    return vals


def env_files(root, max_depth=3):
    out = []
    root = os.path.abspath(root)
    base_depth = root.rstrip(os.sep).count(os.sep)
    for d, dirs, files in os.walk(root):
        if d.count(os.sep) - base_depth >= max_depth:
            dirs[:] = []
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".claude")]
        for name in files:
            if ENV_NAME.match(name) and not name.endswith(ENV_SAFE_SUFFIX):
                out.append(os.path.join(d, name))
    return out


def env_values(root):
    if not root:
        return []
    files = env_files(root)
    key = tuple(sorted((p, _mtime(p)) for p in files))
    hit = _env_cache.get(root)
    if hit and hit[0] == key:
        return hit[1]
    vals = set()
    for p in files:
        vals |= _parse_env(p)
    ordered = sorted(vals, key=len, reverse=True)  # longest first, so a value inside another goes too
    _env_cache[root] = (key, ordered)
    return ordered


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0


def redact(root, text):
    if not isinstance(text, str) or not text:
        return text
    def patterns(t):
        for rx, repl in PATTERNS:
            t = rx.sub(repl, t)
        return t

    text = patterns(text)  # first: masking a .env value must not hide the words that point at a secret
    for v in env_values(root):
        if v in text:
            text = text.replace(v, MASK)
    text = patterns(text)
    text = HEX.sub(MASK, text)
    text = BLOB.sub(lambda m: MASK if _looks_random(m.group(0)) else m.group(0), text)
    return text


SHA = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")


def redact_obj(root, obj):
    if isinstance(obj, str):
        return redact(root, obj)
    if isinstance(obj, list):
        return [redact_obj(root, x) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "anchor" and isinstance(v, dict):
                # a rule's anchor: the commit SHA from `git rev-parse HEAD` is not a secret, but it is
                # 40 hex chars, which the hex rule would mask. Keep exactly that; redact the rest.
                head = v.get("head")
                out[k] = redact_obj(root, {kk: vv for kk, vv in v.items() if kk != "head"})
                if isinstance(head, str):
                    out[k]["head"] = head if SHA.match(head) else redact(root, head)
                continue
            out[k] = redact_obj(root, v)
        return out
    return obj
