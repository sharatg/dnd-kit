"""Libraries: reusable reference material (a setting, lore, house rules) a game can draw on.

A library is uploaded once and used by any number of games. The table (never the DM) turns every
file into plain text and cuts it into short entries with an index, so nothing gets skimmed:

  <data_dir>/libraries/<slug>/library.json     name, files, counts
  <data_dir>/libraries/<slug>/text/<file>.md   each file as plain text
  <data_dir>/libraries/<slug>/entries/eNNNN.md one entry per heading (long ones in parts)
  <data_dir>/libraries/<slug>/index.md         what the DM reads first

Files marked secret are lore the DM knows and the players don't; their entries say so.
"""
import html
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile

TYPES = {".pdf", ".md", ".markdown", ".txt", ".docx"}
MAX_FILE = 200 * 1024 * 1024
MAX_FILES = 60
PART_WORDS = 1200          # longer sections are cut into parts at paragraph breaks
MIN_WORDS = 25             # shorter sections are folded into the next one


def slug(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")[:48]


def docx_to_markdown(data: bytes) -> str:
    """Word -> Markdown with no extra libraries."""
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8", "replace")
    out = []
    for para in re.findall(r"<w:p[ >].*?</w:p>|<w:p/>", xml, flags=re.S):
        text = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>|<w:tab/>", para, flags=re.S))
        text = html.unescape(text).strip()
        if not text:
            continue
        m = re.search(r'<w:pStyle w:val="(?:Heading|heading)\s*(\d)"', para)
        if m:
            text = "#" * min(6, int(m.group(1))) + " " + text
        elif re.search(r'<w:pStyle w:val="Title"', para):
            text = "# " + text
        elif "<w:numPr>" in para:
            text = "- " + text
        out.append(text)
    return "\n\n".join(out) + "\n"


def _looks_like_heading(line: str, prev_blank: bool, next_blank: bool) -> bool:
    w = line.split()
    if not (1 <= len(w) <= 9) or len(line) > 70 or not prev_blank:
        return False
    if line[-1] in ".,;:!?\"'”’)" or re.fullmatch(r"[\d\W]+", line):
        return False
    caps = sum(1 for x in w if x[:1].isupper() or not x[:1].isalpha())
    return (line.isupper() and len(line) > 3) or (caps >= max(1, len(w) - 1) and next_blank)


def pdf_to_markdown(data: bytes) -> str:
    """PDF -> text in reading order, with heading-like lines marked so entries can be cut at them."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in.pdf")
        open(src, "wb").write(data)
        try:
            r = subprocess.run(["pdftotext", "-enc", "UTF-8", src, "-"], capture_output=True, timeout=300)
        except FileNotFoundError:
            raise ValueError("This server can't read PDFs yet (pdftotext is missing). Upload Word or Markdown instead.")
        if r.returncode != 0:
            raise ValueError("Couldn't read that PDF.")
        text = r.stdout.decode("utf-8", "replace")
    out, page = [], 1
    for chunk in text.split("\f"):
        lines = [ln.strip() for ln in chunk.splitlines()]
        if any(lines):
            out.append(f"<!-- page {page} -->")
        for i, ln in enumerate(lines):
            if not ln:
                out.append("")
                continue
            if re.fullmatch(r"\d{1,4}", ln):           # page numbers
                continue
            prev_blank = i == 0 or not lines[i - 1]
            next_blank = i + 1 >= len(lines) or not lines[i + 1]
            out.append("## " + ln if _looks_like_heading(ln, prev_blank, next_blank) else ln)
        page += 1
    # join lines broken inside a paragraph
    md, para = [], []
    for ln in out + [""]:
        if not ln or ln.startswith(("## ", "<!--")):
            if para:
                md.append(re.sub(r"-\s+(?=[a-z])", "", " ".join(para)))
                para = []
            if ln:
                md.append(ln)
        else:
            para.append(ln)
    return "\n\n".join(md) + "\n"


def to_markdown(name: str, data: bytes) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext not in TYPES:
        raise ValueError(f"{name}: use PDF, Word (.docx), Markdown or text.")
    if ext == ".pdf":
        if not data.startswith(b"%PDF"):
            raise ValueError(f"{name} doesn't look like a real PDF.")
        return pdf_to_markdown(data)
    if ext == ".docx":
        if not data.startswith(b"PK"):
            raise ValueError(f"{name} doesn't look like a real Word file.")
        try:
            return docx_to_markdown(data)
        except Exception:
            raise ValueError(f"Couldn't read {name}. Try saving it as PDF.")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    raise ValueError(f"Couldn't read {name}.")


def words(s: str) -> int:
    return len(s.split())


def sections(md: str):
    """(breadcrumb, page, body) for each heading; long bodies come back in parts."""
    trail, page, cur, body = [], None, None, []
    found = []

    def flush():
        if body and words("\n".join(body)):
            found.append((" › ".join(trail) or "Opening", cur, "\n\n".join(body).strip()))

    for block in re.split(r"\n\s*\n", md):
        b = block.strip()
        m = re.match(r"(#{1,6})\s+(.+)", b) if "\n" not in b else None
        pm = re.fullmatch(r"<!-- page (\d+) -->", b)
        if pm:
            page = int(pm.group(1))
            continue
        if m:
            flush()
            body, cur = [], page
            lvl = min(len(m.group(1)), 3)
            trail = trail[:lvl - 1] + [m.group(2).strip().strip("#").strip()[:80]]
            continue
        if b:
            if cur is None:
                cur = page
            body.append(b)
    flush()
    # fold tiny sections forward, split huge ones
    merged = []
    for t, p, b in found:
        if merged and words(merged[-1][2]) < MIN_WORDS:
            pt, pp, pb = merged.pop()
            t, p, b = pt + " / " + t.split(" › ")[-1], pp, pb + "\n\n" + b
        merged.append((t, p, b))
    out = []
    for t, p, b in merged:
        parts, part = [], []
        paras = []
        for para in b.split("\n\n"):          # a paragraph longer than a part is cut at sentences
            while words(para) > PART_WORDS:
                w = para.split(" ")
                cut = " ".join(w[:PART_WORDS])
                k = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
                k = k + 1 if k > len(cut) // 2 else len(cut)
                paras.append(para[:k].strip())
                para = para[k:].strip()
            paras.append(para)
        for para in paras:
            if part and words("\n\n".join(part)) + words(para) > PART_WORDS:
                parts.append("\n\n".join(part))
                part = []
            part.append(para)
        if part:
            if parts and words("\n\n".join(part)) < MIN_WORDS * 4:
                parts[-1] += "\n\n" + "\n\n".join(part)
            else:
                parts.append("\n\n".join(part))
        for i, x in enumerate(parts, 1):
            out.append((t + (f" (part {i})" if len(parts) > 1 else ""), p, x))
    return out


def first_words(s: str, n: int = 28) -> str:
    s = re.sub(r"[#*_>`|]", "", s)
    w = s.split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


class Libraries:
    def __init__(self, root: str):
        self.root = root

    def path(self, sl: str) -> str:
        if not sl or slug(sl) != sl:
            raise ValueError("No such library.")
        return os.path.join(self.root, sl)

    def meta(self, sl: str) -> dict:
        try:
            return json.load(open(os.path.join(self.path(sl), "library.json"), encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def exists(self, sl: str) -> bool:
        try:
            return bool(self.meta(sl))
        except ValueError:
            return False

    def listing(self) -> list:
        out = []
        if os.path.isdir(self.root):
            for sl in sorted(os.listdir(self.root)):
                m = self.meta(sl) if slug(sl) == sl else {}
                if m:
                    out.append({"id": sl, "name": m["name"], "entries": m.get("entries", 0), "words": m.get("words", 0),
                                "files": [{"name": f["name"], "words": f["words"], "secret": f.get("secret", False)} for f in m.get("files", [])]})
        return out

    def add(self, name: str, files: list, secret: bool = False) -> dict:
        """files: [(filename, bytes)]. Adds to the library called name, creating it if needed."""
        name = " ".join(str(name).split())[:60]
        sl = slug(name)
        if not sl:
            raise ValueError("Give the library a name.")
        if not files:
            raise ValueError("No files were sent.")
        d = self.path(sl)
        m = self.meta(sl) or {"name": name, "files": [], "created": time.time()}
        texts = []
        for fname, data in files:
            fname = os.path.basename(str(fname).replace("\\", "/"))[:120]
            if not data:
                raise ValueError(f"{fname} is empty.")
            if len(data) > MAX_FILE:
                raise ValueError(f"{fname} is over 200 MB.")
            md = to_markdown(fname, data)
            if words(md) < 20:
                raise ValueError(f"{fname} has no text in it that this can read (a scanned PDF needs OCR first).")
            texts.append((fname, md))
        if len(m["files"]) + len(texts) > MAX_FILES:
            raise ValueError(f"A library holds at most {MAX_FILES} files.")
        os.makedirs(os.path.join(d, "text"), exist_ok=True)
        for fname, md in texts:
            tid = slug(os.path.splitext(fname)[0]) or "file"
            m["files"] = [f for f in m["files"] if f["name"] != fname]    # uploading again replaces it
            have = {f["text"] for f in m["files"]}
            t, k = tid, 2
            while t in have:
                t, k = f"{tid}-{k}", k + 1
            open(os.path.join(d, "text", t + ".md"), "w", encoding="utf-8").write(md)
            m["files"].append({"name": fname, "text": t, "words": words(md), "secret": bool(secret), "added": time.time()})
        self._build(sl, m)
        return self.meta(sl)

    def remove_file(self, sl: str, fname: str) -> None:
        m = self.meta(sl)
        if not m:
            raise ValueError("No such library.")
        keep = [f for f in m["files"] if f["name"] != fname]
        for f in m["files"]:
            if f["name"] == fname:
                try:
                    os.remove(os.path.join(self.path(sl), "text", f["text"] + ".md"))
                except OSError:
                    pass
        m["files"] = keep
        if not keep:
            self.delete(sl)
        else:
            self._build(sl, m)

    def delete(self, sl: str) -> None:
        d = self.path(sl)
        if os.path.isdir(d):
            shutil.rmtree(d)

    def _build(self, sl: str, m: dict) -> None:
        d = self.path(sl)
        tmp = os.path.join(d, "entries.new")
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        lines, n, total = [], 0, 0
        for f in m["files"]:
            md = open(os.path.join(d, "text", f["text"] + ".md"), encoding="utf-8").read()
            lines.append(f"\n## {f['name']}" + ("  — SECRET: the DM knows this, the players do not" if f.get("secret") else ""))
            for title, page, body in sections(md):
                n += 1
                eid = f"e{n:04d}"
                where = f"{f['name']}" + (f", page {page}" if page else "")
                head = f"# {title}\n\n_From {where}._" + (" **SECRET:** never tell the players this outright; let them discover it in play." if f.get("secret") else "")
                open(os.path.join(tmp, eid + ".md"), "w", encoding="utf-8").write(head + "\n\n" + body + "\n")
                total += words(body)
                lines.append(f"- {eid} · {title}" + (f" (p.{page})" if page else "") + f" · {words(body)} words: {first_words(body)}")
        old = os.path.join(d, "entries")
        shutil.rmtree(old, ignore_errors=True)
        os.rename(tmp, old)
        hdr = (f"# Library: {m['name']}\n\n"
               f"{n} entries, {total} words. Each entry is entries/<id>.md in this folder. "
               "Read an entry before you use its details; search the entries folder with Grep for a name or place. "
               "This is reference material for the world, not a script: the players' choices still drive the story.\n")
        open(os.path.join(d, "index.md"), "w", encoding="utf-8").write(hdr + "\n".join(lines) + "\n")
        m["entries"], m["words"], m["updated"] = n, total, time.time()
        open(os.path.join(d, "library.json"), "w", encoding="utf-8").write(json.dumps(m, indent=2))
