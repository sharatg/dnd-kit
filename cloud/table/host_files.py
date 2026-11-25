#!/usr/bin/env python3
"""File writes for the unattended table DM.

Claude Code will not let an unattended session write under ~/.claude with its
own file tools, so the hosted DM saves campaign files through this helper.
It only ever writes inside the D&D data folder (~/.claude/dnd, or
$DND_CAMPAIGN_ROOT) and refuses every other path.

    python3 host_files.py write   <path>  <<'EOF'      (whole file from stdin)
    python3 host_files.py append  <path>  <<'EOF'      (add stdin to the end)
    python3 host_files.py replace <path>  <<'EOF'      (stdin: the exact old text,
        then a line that says only ---- replace with ----, then the new text)
    python3 host_files.py replace-all <path> <<'EOF'   (same, every match)
    python3 host_files.py mkdir   <path>
"""
import os
import sys

ROOT = os.path.realpath(os.environ.get("DND_CAMPAIGN_ROOT", os.path.expanduser("~/.claude/dnd")))


def safe(path: str) -> str:
    p = os.path.realpath(os.path.expanduser(path))
    if p != ROOT and not p.startswith(ROOT + os.sep):
        sys.exit(f"refused: {path} is outside {ROOT}")
    rel = os.path.relpath(p, ROOT).split(os.sep)
    if any(x.startswith(".") and x not in (".", "..") for x in rel) or "transcript" in rel or rel[0] == "modules":
        sys.exit(f"refused: {path} is not yours to change")
    return p


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("write", "append", "replace", "replace-all", "mkdir"):
        print(__doc__)
        return 2
    cmd, path = sys.argv[1], safe(sys.argv[2])
    if cmd == "mkdir":
        os.makedirs(path, exist_ok=True)
        print(f"ok: {path}")
        return 0
    data = sys.stdin.read()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if cmd == "write":
        tmp = path + ".tmp-host"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, path)
        print(f"ok: wrote {len(data)} chars to {path}")
    elif cmd == "append":
        with open(path, "a", encoding="utf-8") as f:
            f.write(data)
        print(f"ok: appended {len(data)} chars to {path}")
    else:
        sep = "\n---- replace with ----\n"
        if sep not in "\n" + data:
            sys.exit("replace needs: old text, then a line '---- replace with ----', then new text")
        old, new = ("\n" + data).split(sep, 1)
        old = old[1:]
        if new.endswith("\n") and not old.endswith("\n"):
            new = new[:-1]
        every = cmd == "replace-all"
        text = open(path, encoding="utf-8").read()
        n = text.count(old)
        if n == 0:
            sys.exit("refused: the old text was not found (read the file again and copy it exactly)")
        if n > 1 and not every:
            sys.exit(f"refused: the old text appears {n} times; add more context or use replace-all")
        text = text.replace(old, new) if every else text.replace(old, new, 1)
        tmp = path + ".tmp-host"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        print(f"ok: replaced {n if every else 1} in {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
