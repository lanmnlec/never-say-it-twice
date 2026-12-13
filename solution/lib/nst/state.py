"""Per-session scratch in .state/sessions/<id>.json (gitignored, redacted, capped)."""
import json
import os
import re

from . import paths
from .redact import redact_obj

MAX_SESSIONS = 40


def _file(root, sid):
    sid = re.sub(r"[^A-Za-z0-9_\-]", "_", str(sid or "default"))[:80] or "default"
    d = os.path.join(paths.state_dir(root), "sessions")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, sid + ".json")


def load(root, sid):
    try:
        with open(_file(root, sid)) as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def save(root, sid, data):
    path = _file(root, sid)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(redact_obj(root, data), f, ensure_ascii=False)
    os.replace(tmp, path)
    _cap(os.path.dirname(path))


def _cap(d):
    try:
        files = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json")]
        if len(files) <= MAX_SESSIONS:
            return
        files.sort(key=os.path.getmtime)
        for f in files[: len(files) - MAX_SESSIONS]:
            os.unlink(f)
    except OSError:
        pass
