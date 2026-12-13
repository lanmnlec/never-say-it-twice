"""Small helpers shared by every module."""
import datetime
import re


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def now_iso():
    return now().isoformat().replace("+00:00", "Z")


def parse_iso(s):
    if not s:
        return None
    try:
        s = s.strip().replace("Z", "+00:00")
        d = datetime.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=datetime.timezone.utc)
        return d
    except ValueError:
        return None


def day(iso):
    return (iso or "")[:10]


STOP = set(
    """a an the and or but if then else of to in on at for from by with without into onto over under
    is are was were be been being do does did done doing have has had this that these those it its
    we you i me my our your they them their he she him her us not no never always please just only
    can could should would will shall may might must also so as than too very use using used
    from now on when whenever any all every each there here what which who whom how why
    de la el los las un una y o en con sin para por que no nunca siempre se lo le del al es""".split()
)


def tokens(text):
    """Lowercased word tokens (letters, digits, _ - . /), without stopwords."""
    return [t for t in re.findall(r"[a-z0-9_][a-z0-9_.\-/]*", (text or "").lower()) if t not in STOP and len(t) > 1]


def stem(t):
    """A tiny English stemmer: logging/logged/logs -> log, pages -> page, fixes -> fix, migrations -> migration."""
    if len(t) <= 3:
        return t
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    for suf in ("ing", "ed"):
        if t.endswith(suf) and len(t) > len(suf) + 2:
            t = t[: -len(suf)]
            if len(t) > 2 and t[-1] == t[-2] and t[-1] not in "lsz":
                t = t[:-1]  # logg -> log, stopp -> stop
            elif len(t) > 2 and t[-1] == t[-2] == "g":
                t = t[:-1]
            return t
    if re.search(r"(?:ss|x|z|ch|sh)es$", t):
        return t[:-2]
    if t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def short(text, n=160):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"
