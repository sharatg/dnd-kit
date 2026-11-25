"""What a joined device may have read aloud: the DM's own recent lines, split the way the TV splits them.

A Python copy of T.split / paraSplit in table_common.html (keep the two in step).
"""
import re

FIXED = {"The TV is ready for adventure.", "This is my storytelling voice."}
JS_WS = "\t\n\x0b\x0c\r \xa0  -     　﻿"
_SENT = re.compile("[^.!?…]+(?:[.!?…]+[\"'”’)\\]]*|\\Z)[" + JS_WS + "]*")
_BITS = re.compile("[^,;:—]+(?:[,;:—]+[" + JS_WS + "]*|\\Z)")
_WS = "[" + JS_WS + "]"
_STRIP = "\t\n\x0b\x0c\r \xa0                　﻿"


def _len(s: str) -> int:                 # JavaScript counts UTF-16 units
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def split(text: str) -> list:
    units = []
    for s in (_SENT.findall(text) or [text]):
        if _len(s) <= 160:
            units.append(s)
            continue
        cur = ""
        for b in (_BITS.findall(s) or [s]):
            if cur and _len(cur + b) > 120:
                units.append(cur)
                cur = ""
            cur += b
        if cur:
            units.append(cur)
    parts, cur = [], ""
    for u in units:
        if cur and _len(cur + u) > (90 if not parts else 180):
            parts.append(cur.strip(_STRIP))
            cur = ""
        cur += u
        if not parts and _len(cur) >= 40:
            parts.append(cur.strip(_STRIP))
            cur = ""
    if cur.strip(_STRIP):
        parts.append(cur.strip(_STRIP))
    return [p for p in parts if p]


def parts(text: str) -> list:
    out = []
    for para in re.split("\n" + _WS + "*\n", text):
        para = para.strip(_STRIP)
        if para:
            out += split(re.sub(_WS + "*\n" + _WS + "*", " ", para))
    return out


def allowed(entries: list, last: int = 40) -> set:
    """Every piece the TV may ask for. Never anything a player typed."""
    dm = [e for e in entries if e.get("text") and not any(
        e.get(k) for k in ("player", "action", "dice", "tutor", "inspiration_award", "xp_award",
                           "milestone_award", "milestone_spend"))][-last:]
    out = set(FIXED)
    for e in dm:
        out.update(parts(str(e["text"])))
    return out
