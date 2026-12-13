"""Audit log: one JSON line per inject, keep, dedupe, remind, block, exception, violation, lesson,
end, stale, graduate (and error). Lives in .state/, gitignored, capped in size."""
import json
import os

from . import paths
from .redact import redact_obj
from .util import now_iso

MAX_BYTES = 256 * 1024
KEEP_BYTES = 128 * 1024


def log(root, event, **fields):
    fields = redact_obj(root, fields)
    rec = {"at": now_iso(), "event": event}
    rec.update(fields)
    path = os.path.join(paths.state_dir(root), "audit.log")
    with open(path, "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False, sort_keys=False) + "\n")
    _cap(path)


def _cap(path):
    try:
        if os.path.getsize(path) <= MAX_BYTES:
            return
        with open(path, "rb") as f:
            f.seek(-KEEP_BYTES, os.SEEK_END)
            tail = f.read()
        tail = tail[tail.find(b"\n") + 1:]
        with open(path, "wb") as f:
            f.write(tail)
    except OSError:
        pass


def read(root, limit=200):
    path = os.path.join(paths.state_dir(root, create=False), "audit.log")
    out = []
    try:
        with open(path) as f:
            for line in f.readlines()[-limit:]:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out
