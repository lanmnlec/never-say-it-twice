"""A memory's life after it is kept: anchor + snapshot when kept, end and staleness checks later."""
from . import audit, stale, store, until
from .util import now_iso


def enrich(root, m):
    """Call right after a memory is created (or its until/text changes)."""
    if m.get("until") and not m.get("anchor"):
        m["anchor"] = until.anchor(root)
    stale.snapshot(root, m)
    return m


def check_all(root, data):
    """Run end and staleness checks on every live memory in data (caller saves).

    Returns (ended, newly_stale, reactivated): lists of memories."""
    ended, newly_stale, back = [], [], []
    for m in store.live(data):
        reason = until.evaluate(root, m) if m.get("until") else ""
        if reason:
            m["status"] = "ended"
            m["ended_at"] = now_iso()
            m["end_reason"] = reason
            m["announced"] = False
            store.note(m, "ended", reason)
            ended.append(m)
            continue
        gone = stale.missing(root, m)
        if gone:
            why = "; ".join(gone)
            if m.get("status") != "stale" or m.get("stale_reason") != why:
                if m.get("status") != "stale":
                    newly_stale.append(m)
                    store.note(m, "stale", why)
                m["status"] = "stale"
                m["stale_reason"] = why
        elif m.get("status") == "stale":
            m["status"] = "active"
            m.pop("stale_reason", None)
            store.note(m, "reactivated", "what it mentions is back")
            back.append(m)
    for m in ended:
        audit.log(root, "end", id=m["id"], reason=m["end_reason"])
    for m in newly_stale:
        audit.log(root, "stale", id=m["id"], reason=m.get("stale_reason", ""))
    for m in back:
        audit.log(root, "stale", id=m["id"], reactivated=True)
    return ended, newly_stale, back
