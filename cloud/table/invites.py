"""Personal invites: who may come through the public gateway, and as what.

Tokens and sessions are stored only as SHA-256 hashes. Both the console and the gateway use
this file, so every change is made under a lock and written atomically.
"""
import contextlib, fcntl, hashlib, json, os, secrets, time

PATH = os.environ.get("DND_INVITES", os.path.expanduser("~/.config/claude-dnd/invites.json"))
ROLES = ("player", "tv")
SESSION_DAYS, MAX_SESSIONS = 30, 4


def _h(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def load() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {"invites": {}, "sessions": {}}
    d.setdefault("invites", {}); d.setdefault("sessions", {})
    return d                              # a damaged file raises: the gateway then lets nobody in


@contextlib.contextmanager
def edit():
    os.makedirs(os.path.dirname(PATH), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(PATH + ".lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = load()
        yield d
        tmp = PATH + ".tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(d, f)
        os.replace(tmp, PATH)


def add(name: str, role: str = "player") -> tuple:
    name = " ".join("".join(c for c in str(name) if c.isalnum() or c in " '-").split())[:40]
    if not name or role not in ROLES:
        raise ValueError("a name and a role (player or tv) are needed")
    iid, token = secrets.token_hex(6), secrets.token_urlsafe(32)
    with edit() as d:
        d["invites"][iid] = {"name": name, "role": role, "hash": _h(token), "created": time.time(),
                             "revoked": False, "last": 0}
    return iid, token


def revoke(iid: str) -> bool:
    with edit() as d:
        if iid not in d["invites"]:
            return False
        d["invites"][iid]["revoked"] = True
        d["sessions"] = {k: s for k, s in d["sessions"].items() if s["invite"] != iid}
    return True


def relink(iid: str):
    """A new link for the same person; the old link and their devices stop working."""
    token = secrets.token_urlsafe(32)
    with edit() as d:
        i = d["invites"].get(iid)
        if not i:
            return None
        i["hash"], i["revoked"] = _h(token), False
        d["sessions"] = {k: s for k, s in d["sessions"].items() if s["invite"] != iid}
    return token


def redeem(token: str):
    """Invite token -> new session id, or None."""
    h, now = _h(token), time.time()
    with edit() as d:
        iid = next((k for k, i in d["invites"].items() if secrets.compare_digest(i["hash"], h) and not i["revoked"]), None)
        if not iid:
            return None
        sid = secrets.token_urlsafe(32)
        d["sessions"] = {k: s for k, s in d["sessions"].items() if s["expires"] > now}
        mine = sorted((s["created"], k) for k, s in d["sessions"].items() if s["invite"] == iid)
        for _, k in mine[:max(0, len(mine) - MAX_SESSIONS + 1)]:     # oldest device drops off
            d["sessions"].pop(k)
        d["sessions"][_h(sid)] = {"invite": iid, "created": now, "expires": now + SESSION_DAYS * 86400}
        d["invites"][iid]["last"] = now
    return sid


def logout(sid: str) -> None:
    with edit() as d:
        d["sessions"].pop(_h(sid), None)


def who(d: dict, sid: str):
    """(invite id, invite, session hash) for a live session, else None. `d` comes from load()."""
    s = d["sessions"].get(_h(sid)) if sid else None
    if not s or s["expires"] < time.time():
        return None
    i = d["invites"].get(s["invite"])
    return (s["invite"], i, _h(sid)) if i and not i["revoked"] else None


def listing() -> list:
    d, now = load(), time.time()
    return [{"id": k, "name": i["name"], "role": i["role"], "revoked": i["revoked"], "last": i["last"],
             "devices": sum(s["invite"] == k and s["expires"] > now for s in d["sessions"].values())}
            for k, i in sorted(d["invites"].items(), key=lambda x: x[1]["created"])]
