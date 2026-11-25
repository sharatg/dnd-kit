"""What the DM's Claude turns cost. Claude Code reports a running total per conversation, so keep the differences."""
import json, os, time


def record(runtime: str, session: str, total: float) -> float:
    p, last = os.path.join(runtime, "claude_spend.jsonl"), 0.0
    for r in _rows(p):
        if r.get("session") == session:
            last = r.get("total", 0.0)
    usd = total - last if total >= last else total       # the count restarted
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": int(time.time()), "session": session, "total": round(total, 5), "usd": round(usd, 5)}) + "\n")
    return usd


def _rows(p):
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    pass
    except OSError:
        return


def since(runtime: str, t: float) -> dict:
    rows = [r for r in _rows(os.path.join(runtime, "claude_spend.jsonl")) if r.get("at", 0) >= t]
    return {"usd": round(sum(r["usd"] for r in rows), 3), "turns": len(rows)}
