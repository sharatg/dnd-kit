"""Personal invites: who may come through the public gateway, and as what.

Tokens and sessions are stored only as SHA-256 hashes. Both the console and the gateway use
this file, so every change is made under a lock and written atomically.
"""
import contextlib, fcntl, hashlib, json, os, secrets, time

PATH = os.environ.get("DND_INVITES", os.path.expanduser("~/.config/claude-dnd/invites.json"))
ROLES = ("player", "tv")
SESSION_DAYS, MAX_SESSIONS = 30, 4


def photo_path(iid: str) -> str:
    return os.path.join(os.path.dirname(PATH), "photos", iid + ".jpg")


def clean_jpeg(b: bytes):
    """The same picture without hidden data (location, camera, comments), or None if it isn't a JPEG."""
    if b[:3] != b"\xff\xd8\xff":
        return None
    out, i = bytearray(b[:2]), 2
    while i + 4 <= len(b):
        if b[i] != 0xFF:
            return None
        m, n = b[i + 1], int.from_bytes(b[i + 2:i + 4], "big")
        if m == 0xDA:                                  # picture data: keep up to the end marker
            end = b.rfind(b"\xff\xd9")
            return bytes(out + b[i:end + 2]) if end > i else None
        if n < 2 or i + 2 + n > len(b):
            return None
        if not (0xE1 <= m <= 0xEF or m == 0xFE):
            out += b[i:i + 2 + n]
        i += 2 + n
    return None


def save_photo(iid: str, data: bytes) -> None:
    p = photo_path(iid)
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)
    os.replace(p + ".tmp", p)


def drop_photo(iid: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(photo_path(iid))


def photos(campaign: str) -> dict:
    """{hero or person name, lower case: photo file} for people who gave a photo in this campaign."""
    out = {}
    for k, i in load()["invites"].items():
        if campaign and i.get("campaign") == campaign and i["role"] == "player" and not i["revoked"] and os.path.exists(photo_path(k)):
            for n in (i.get("heroes") or []) + [i["name"]]:
                out[n.lower()] = photo_path(k)
    return out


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


def add(name: str, role: str = "player", campaign: str = "") -> tuple:
    name = " ".join("".join(c for c in str(name) if c.isalnum() or c in " '-").split())[:40]
    if not name or role not in ROLES:
        raise ValueError("a name and a role (player or tv) are needed")
    if not campaign:
        raise ValueError("Start or choose a game first.")
    iid, token = secrets.token_hex(6), secrets.token_urlsafe(32)
    with edit() as d:
        if any(not i["revoked"] and i["role"] == role and i.get("campaign") == campaign and i["name"].lower() == name.lower()
                                    for i in d["invites"].values()):
            raise ValueError(f"{name} is already in this game. Use New link, or pick another name.")
        d["invites"][iid] = {"campaign": campaign, "heroes": [], "name": name, "role": role, "hash": _h(token), "created": time.time(),
                             "revoked": False, "last": 0}
    return iid, token


def revoke(iid: str) -> bool:
    with edit() as d:
        if iid not in d["invites"]:
            return False
        d["invites"][iid]["revoked"] = True
        drop_photo(iid)
        d["sessions"] = {k: s for k, s in d["sessions"].items() if s["invite"] != iid}
    return True


def delete(iid: str) -> bool:
    """Forget an invite completely; its link and devices stop working."""
    with edit() as d:
        gone = d["invites"].pop(iid, None) is not None
        if gone:
            drop_photo(iid)
        d["sessions"] = {k: s for k, s in d["sessions"].items() if s["invite"] != iid}
    return gone


def delete_campaign(campaign: str) -> None:
    with edit() as d:
        gone = {k for k, i in d["invites"].items() if i.get("campaign") == campaign}
        d["invites"] = {k: i for k, i in d["invites"].items() if k not in gone}
        d["sessions"] = {k: s for k, s in d["sessions"].items() if s["invite"] not in gone}
        for k in gone:
            drop_photo(k)


def set_heroes(iid: str, heroes: list) -> None:
    """Remember which hero this person plays, so their link goes straight to it."""
    with edit() as d:
        if iid in d["invites"]:
            d["invites"][iid]["heroes"] = heroes


def players(campaign: str, d: dict = None) -> list:
    """The people playing this campaign, in the order they were invited."""
    d = d or load()
    return [i["name"] for i in sorted(d["invites"].values(), key=lambda i: i["created"])
            if campaign and i.get("campaign") == campaign and i["role"] == "player" and not i["revoked"]]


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


def listing(campaign: str) -> list:
    d, now = load(), time.time()
    return [{"id": k, "name": i["name"], "role": i["role"], "revoked": i["revoked"], "last": i["last"],
             "devices": sum(s["invite"] == k and s["expires"] > now for s in d["sessions"].values())}
            for k, i in sorted(d["invites"].items(), key=lambda x: x[1]["created"]) if campaign and i.get("campaign") == campaign and not i["revoked"]]
